"""WhatsApp-only local simulator (free, no Meta account needed).

This simulates a WhatsApp chat in your terminal using the same KisanVaani
claim engine (extraction, missing-field follow-up, photo evidence, PDF).

Run:
  python -m scripts.whatsapp_sim
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from db.init_db import init_db  # noqa: E402
from services.web_api import get_claim_detail, process_web_photo, process_web_text  # noqa: E402

logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s [%(name)s] %(message)s")


def main() -> None:
    init_db()
    print("=== KisanVaani WhatsApp Bot (local simulator) ===")
    print("Type messages like WhatsApp.")
    print("Commands: /photo <path>  |  /lang hi|en|te|ta|bn|mr  |  /status  |  /exit")
    phone = input("Farmer phone (default +919999001111): ").strip() or "+919999001111"
    lang = "hi"
    claim_id = None

    while True:
        try:
            msg = input("\nYou (WhatsApp): ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nBye")
            return
        if not msg:
            continue
        if msg.lower() in {"/exit", "exit", "quit"}:
            print("Bye")
            return
        if msg.lower().startswith("/lang"):
            parts = msg.split()
            if len(parts) > 1:
                lang = parts[1].strip().lower()
                print(f"Bot: Language set to {lang}")
            else:
                print("Bot: Usage /lang hi|en|te|ta|bn|mr")
            continue
        if msg.lower().startswith("/status"):
            if claim_id:
                claim = get_claim_detail(claim_id)
                print(f"Bot: claim={claim}")
            else:
                print("Bot: no active claim yet.")
            continue
        if msg.lower().startswith("/photo"):
            parts = msg.split(maxsplit=1)
            if len(parts) < 2:
                print("Bot: Usage /photo C:\\path\\to\\image.jpg")
                continue
            path = Path(parts[1].strip().strip('"'))
            if not path.exists():
                print(f"Bot: file not found: {path}")
                continue
            from werkzeug.datastructures import FileStorage
            with path.open("rb") as f:
                fs = FileStorage(stream=f, filename=path.name, content_type="image/jpeg")
                try:
                    result = process_web_photo(phone=phone, photo=fs, claim_id=claim_id, language=lang)
                except Exception as e:
                    print(f"Bot: photo error: {e}")
                    continue
            claim_id = result["claim"]["id"]
            for r in result.get("replies", []):
                print(f"Bot: {r}")
            print(f"(claim_id={claim_id}, status={result['claim']['status']}, photos={result['claim']['photo_count']})")
            continue

        # normal text
        try:
            result = process_web_text(phone=phone, text=msg, claim_id=claim_id, language=lang)
        except Exception as e:
            print(f"Bot: error: {e}")
            continue
        claim_id = result["claim"]["id"]
        for r in result.get("replies", []):
            print(f"Bot: {r}")
        print(f"(claim_id={claim_id}, status={result['claim']['status']}, missing={result['claim']['missing_fields']})")


if __name__ == "__main__":
    main()
