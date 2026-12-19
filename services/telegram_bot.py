"""Telegram bot adapter for KisanVaani (free channel).

Uses the same claim extraction/state logic as the web/WhatsApp flows.
Run locally with polling (no public server needed):
  python -m scripts.telegram_poll
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import requests

from config import MEDIA_DIR, TELEGRAM_API_BASE_URL, TELEGRAM_BOT_TOKEN
from services.stt import STTError, transcribe_audio
from services.web_api import process_web_photo, process_web_text
from werkzeug.datastructures import FileStorage
from io import BytesIO

logger = logging.getLogger(__name__)
TIMEOUT = 30


class TelegramAPIError(RuntimeError):
    pass


def _api(method: str, payload: dict[str, Any] | None = None, files: dict | None = None) -> dict[str, Any]:
    if not TELEGRAM_BOT_TOKEN:
        raise TelegramAPIError("TELEGRAM_BOT_TOKEN is not configured")
    url = f"{TELEGRAM_API_BASE_URL.rstrip('/')}/bot{TELEGRAM_BOT_TOKEN}/{method}"
    resp = requests.post(url, json=payload if not files else None, data=payload if files else None, files=files, timeout=TIMEOUT)
    data = resp.json() if resp.content else {}
    if not resp.ok or not data.get("ok"):
        logger.error("Telegram API failed method=%s status=%s body=%s", method, resp.status_code, data)
        raise TelegramAPIError(f"Telegram {method} failed: {resp.status_code}")
    return data


def send_message(chat_id: int | str, text: str) -> None:
    _api("sendMessage", {"chat_id": chat_id, "text": text})


def send_chat_action(chat_id: int | str, action: str = "typing") -> None:
    try:
        _api("sendChatAction", {"chat_id": chat_id, "action": action})
    except Exception:
        pass


def get_file_path(file_id: str) -> str:
    data = _api("getFile", {"file_id": file_id})
    file_path = ((data.get("result") or {}).get("file_path"))
    if not file_path:
        raise TelegramAPIError("Telegram file_path missing")
    return file_path


def download_file(file_path: str) -> bytes:
    url = f"{TELEGRAM_API_BASE_URL.rstrip('/')}/file/bot{TELEGRAM_BOT_TOKEN}/{file_path}"
    resp = requests.get(url, timeout=60)
    resp.raise_for_status()
    return resp.content


def process_update(update: dict[str, Any]) -> None:
    msg = update.get("message") or update.get("edited_message") or {}
    chat = msg.get("chat") or {}
    chat_id = chat.get("id")
    if not chat_id:
        return
    phone = f"tg:{chat_id}"
    language = "hi"  # default; user can type /lang en etc.
    text = (msg.get("text") or "").strip()

    try:
        if text.startswith("/start"):
            send_message(chat_id,
                "Namaste! Main KisanVaani hoon. Apni fasal nuksan ki jankari bhejein (text/voice/photo).\n"
                "Example: Meri gehun ki fasal barish se kharab ho gayi, gaon Rampur, 12/11/2026, 2 acre\n"
                "Commands: /lang hi|en|te|ta|bn|mr")
            return
        if text.startswith("/lang"):
            # simple per-message hint; full per-user state can be added later
            lang = text.split()[-1].lower() if len(text.split()) > 1 else "hi"
            send_message(chat_id, f"Language set for this message: {lang}. Send /lang <code> with your next message if needed.")
            return

        # voice
        voice = msg.get("voice") or msg.get("audio")
        if voice:
            send_chat_action(chat_id, "typing")
            file_path = get_file_path(voice["file_id"])
            data = download_file(file_path)
            MEDIA_DIR.mkdir(parents=True, exist_ok=True)
            local = MEDIA_DIR / f"tg_{voice['file_id']}.ogg"
            local.write_bytes(data)
            try:
                transcript = transcribe_audio(str(local))
            except STTError:
                transcript = ""
            if not transcript:
                send_message(chat_id, "Mujhe aapka voice note samajh nahi aaya. Kripya dobara clearly boliye: fasal, nuksan, gaon, tareekh, area.")
                return
            result = process_web_text(phone=phone, text=transcript, language=language)
            for reply in result.get("replies", []):
                send_message(chat_id, reply)
            return

        # photo
        photos = msg.get("photo") or []
        if photos:
            send_chat_action(chat_id, "upload_photo")
            # largest photo
            photo = photos[-1]
            file_path = get_file_path(photo["file_id"])
            data = download_file(file_path)
            fs = FileStorage(stream=BytesIO(data), filename="telegram_photo.jpg", content_type="image/jpeg")
            caption = (msg.get("caption") or "").strip()
            # if caption contains details, process text first
            if caption:
                process_web_text(phone=phone, text=caption, language=language)
            try:
                result = process_web_photo(phone=phone, photo=fs, language=language)
            except Exception as e:
                send_message(chat_id, f"Photo error: {e}")
                return
            for reply in result.get("replies", []):
                send_message(chat_id, reply)
            return

        # text
        if text:
            result = process_web_text(phone=phone, text=text, language=language)
            for reply in result.get("replies", []):
                send_message(chat_id, reply)
            return

        send_message(chat_id, "Kripya text, voice note, ya photo bhejein.")
    except Exception:
        logger.exception("Telegram update handling failed")
        try:
            send_message(chat_id, "Maaf kijiye, abhi message process nahi ho saka. Kripya dobara bhejein.")
        except Exception:
            pass
