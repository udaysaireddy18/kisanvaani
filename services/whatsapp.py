"""WhatsApp Cloud API service helpers.

Provides utilities for sending text messages and downloading media from
the WhatsApp Cloud API. All credentials are read from config.py / .env.
"""

from __future__ import annotations

import logging
import mimetypes
from pathlib import Path
from typing import Any

import requests

from config import (
    MEDIA_DIR,
    OPENAI_API_KEY,
    WHATSAPP_ACCESS_TOKEN,
    WHATSAPP_API_BASE_URL,
    WHATSAPP_API_VERSION,
    WHATSAPP_PHONE_NUMBER_ID,
)

logger = logging.getLogger(__name__)
REQUEST_TIMEOUT = 20


class WhatsAppAPIError(RuntimeError):
    """Raised when the WhatsApp Cloud API returns an error."""


def _headers() -> dict[str, str]:
    """Build authorization headers for WhatsApp Cloud API requests."""
    return {
        "Authorization": f"Bearer {WHATSAPP_ACCESS_TOKEN}",
        "Content-Type": "application/json",
    }


def _messages_url() -> str:
    """Return the messages endpoint for the configured phone number."""
    base = WHATSAPP_API_BASE_URL.rstrip("/")
    return f"{base}/{WHATSAPP_API_VERSION}/{WHATSAPP_PHONE_NUMBER_ID}/messages"


def send_text(to: str, body: str) -> dict[str, Any]:
    """Send a WhatsApp text message. Returns API response JSON."""
    payload = {
        "messaging_product": "whatsapp",
        "to": to,
        "type": "text",
        "text": {"body": body},
    }
    try:
        resp = requests.post(_messages_url(), headers=_headers(), json=payload, timeout=REQUEST_TIMEOUT)
        data = resp.json() if resp.content else {}
        if not resp.ok:
            logger.error("WhatsApp send_text failed: status=%s body=%s", resp.status_code, data)
            raise WhatsAppAPIError(f"send_text failed: {resp.status_code}")
        logger.info("WhatsApp text sent to=%s message_id=%s", to, _extract_sent_id(data))
        return data
    except requests.RequestException as exc:
        logger.exception("WhatsApp send_text request error for to=%s", to)
        raise WhatsAppAPIError("send_text request failed") from exc


def _extract_sent_id(data: dict[str, Any]) -> str | None:
    """Extract outbound WhatsApp message ID from API response."""
    messages = data.get("messages") or []
    if messages and isinstance(messages[0], dict):
        return messages[0].get("id")
    return None


def get_media_url(media_id: str) -> str:
    """Resolve a WhatsApp media ID to a temporary download URL."""
    base = WHATSAPP_API_BASE_URL.rstrip("/")
    url = f"{base}/{WHATSAPP_API_VERSION}/{media_id}"
    try:
        resp = requests.get(url, headers={"Authorization": f"Bearer {WHATSAPP_ACCESS_TOKEN}"}, timeout=REQUEST_TIMEOUT)
        data = resp.json() if resp.content else {}
        if not resp.ok or "url" not in data:
            logger.error("WhatsApp get_media_url failed: status=%s body=%s", resp.status_code, data)
            raise WhatsAppAPIError(f"get_media_url failed: {resp.status_code}")
        return data["url"]
    except requests.RequestException as exc:
        logger.exception("WhatsApp get_media_url request error for media_id=%s", media_id)
        raise WhatsAppAPIError("get_media_url request failed") from exc


def download_media(media_id: str, media_type: str = "file") -> dict[str, Any]:
    """Download WhatsApp media to MEDIA_DIR. Returns metadata dict."""
    MEDIA_DIR.mkdir(parents=True, exist_ok=True)
    media_url = get_media_url(media_id)
    try:
        resp = requests.get(
            media_url,
            headers={"Authorization": f"Bearer {WHATSAPP_ACCESS_TOKEN}"},
            timeout=REQUEST_TIMEOUT,
        )
        if not resp.ok:
            logger.error("WhatsApp media download failed: status=%s media_id=%s", resp.status_code, media_id)
            raise WhatsAppAPIError(f"download_media failed: {resp.status_code}")
        mime_type = resp.headers.get("Content-Type", "application/octet-stream").split(";")[0].strip()
        ext = _extension_for(media_type, mime_type)
        filename = f"{media_id}{ext}".replace("/", "_").replace("\\", "_")
        file_path = MEDIA_DIR / filename
        file_path.write_bytes(resp.content)
        logger.info("Downloaded media media_id=%s path=%s", media_id, file_path)
        return {
            "media_id": media_id,
            "file_path": str(file_path),
            "mime_type": mime_type,
            "size": len(resp.content),
        }
    except requests.RequestException as exc:
        logger.exception("WhatsApp download_media request error for media_id=%s", media_id)
        raise WhatsAppAPIError("download_media request failed") from exc


def upload_media(file_path: str, mime_type: str = "audio/mpeg") -> str:
    """Upload media to WhatsApp and return media ID."""
    base = WHATSAPP_API_BASE_URL.rstrip("/")
    url = f"{base}/{WHATSAPP_API_VERSION}/{WHATSAPP_PHONE_NUMBER_ID}/media"
    try:
        with open(file_path, "rb") as f:
            resp = requests.post(
                url,
                headers={"Authorization": f"Bearer {WHATSAPP_ACCESS_TOKEN}"},
                data={"messaging_product": "whatsapp", "type": mime_type},
                files={"file": (Path(file_path).name, f, mime_type)},
                timeout=REQUEST_TIMEOUT,
            )
        data = resp.json() if resp.content else {}
        if not resp.ok or not data.get("id"):
            logger.error("WhatsApp media upload failed: status=%s body=%s", resp.status_code, data)
            raise WhatsAppAPIError(f"upload_media failed: {resp.status_code}")
        return data["id"]
    except requests.RequestException as exc:
        logger.exception("WhatsApp upload_media failed for %s", file_path)
        raise WhatsAppAPIError("upload_media request failed") from exc


def synthesize_tts_audio(text: str, language: str = "hi") -> str | None:
    """Generate a TTS mp3 file for a reply (best-effort). Returns file path or None."""
    if not OPENAI_API_KEY or not text.strip() or OPENAI_API_KEY.startswith("replace"):
        return None
    # Map app language to a voice instruction hint; OpenAI TTS auto-detects language well.
    voice = "alloy"
    try:
        resp = requests.post(
            "https://api.openai.com/v1/audio/speech",
            headers={"Authorization": f"Bearer {OPENAI_API_KEY}", "Content-Type": "application/json"},
            json={"model": "gpt-4o-mini-tts", "voice": voice, "input": text[:1000], "format": "mp3"},
            timeout=30,
        )
        if not resp.ok:
            logger.warning("TTS failed status=%s body=%s", resp.status_code, resp.text[:200])
            return None
        MEDIA_DIR.mkdir(parents=True, exist_ok=True)
        out = MEDIA_DIR / f"tts_{abs(hash(text)) & 0xffffffff:x}.mp3"
        out.write_bytes(resp.content)
        return str(out)
    except Exception:
        logger.exception("TTS synthesis failed")
        return None


def send_voice_reply(to: str, text: str, language: str = "hi") -> bool:
    """Best-effort: synthesize and send voice reply on WhatsApp. Returns True if sent."""
    try:
        path = synthesize_tts_audio(text, language=language)
        if not path:
            return False
        media_id = upload_media(path, mime_type="audio/mpeg")
        send_audio(to, media_id)
        return True
    except Exception:
        logger.exception("Voice reply failed to=%s", to)
        return False


def send_audio(to: str, media_id: str) -> dict[str, Any]:
    """Send a WhatsApp audio message by media ID."""
    payload = {"messaging_product": "whatsapp", "to": to, "type": "audio", "audio": {"id": media_id}}
    try:
        resp = requests.post(_messages_url(), headers=_headers(), json=payload, timeout=REQUEST_TIMEOUT)
        data = resp.json() if resp.content else {}
        if not resp.ok:
            logger.error("WhatsApp send_audio failed: status=%s body=%s", resp.status_code, data)
            raise WhatsAppAPIError(f"send_audio failed: {resp.status_code}")
        logger.info("WhatsApp audio sent to=%s", to)
        return data
    except requests.RequestException as exc:
        logger.exception("WhatsApp send_audio request error for to=%s", to)
        raise WhatsAppAPIError("send_audio request failed") from exc


def _extension_for(media_type: str, mime_type: str) -> str:
    """Pick a file extension from mime type or WhatsApp media type."""
    ext = mimetypes.guess_extension(mime_type) or ""
    if ext == ".jpe":
        ext = ".jpg"
    if ext:
        return ext
    defaults = {"image": ".jpg", "audio": ".ogg", "video": ".mp4", "document": ".bin"}
    return defaults.get(media_type, ".bin")
