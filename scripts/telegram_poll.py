"""Run KisanVaani as a free Telegram bot using long polling.

No public server or ngrok needed.

Setup:
1. Create a free bot with @BotFather on Telegram and copy token.
2. In .env set TELEGRAM_BOT_TOKEN=...
3. Run: python -m scripts.telegram_poll
"""

from __future__ import annotations

import logging
import sys
import time
from pathlib import Path

import requests

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config import TELEGRAM_API_BASE_URL, TELEGRAM_BOT_TOKEN  # noqa: E402
from db.init_db import init_db  # noqa: E402
from services.telegram_bot import process_update  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s [%(name)s] %(message)s")
logger = logging.getLogger(__name__)


def main() -> None:
    if not TELEGRAM_BOT_TOKEN:
        raise SystemExit("TELEGRAM_BOT_TOKEN is missing. Set it in .env")
    init_db()
    offset = None
    logger.info("KisanVaani Telegram bot started (long polling).")
    while True:
        try:
            params = {"timeout": 30}
            if offset is not None:
                params["offset"] = offset
            resp = requests.get(
                f"{TELEGRAM_API_BASE_URL.rstrip('/')}/bot{TELEGRAM_BOT_TOKEN}/getUpdates",
                params=params,
                timeout=40,
            )
            data = resp.json()
            if not data.get("ok"):
                logger.error("getUpdates failed: %s", data)
                time.sleep(2)
                continue
            for update in data.get("result", []):
                offset = update["update_id"] + 1
                try:
                    process_update(update)
                except Exception:
                    logger.exception("Failed to process update_id=%s", update.get("update_id"))
        except KeyboardInterrupt:
            logger.info("Telegram bot stopped")
            return
        except Exception:
            logger.exception("Polling loop error")
            time.sleep(2)


if __name__ == "__main__":
    main()
