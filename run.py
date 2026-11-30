#!/usr/bin/env python3
"""naira-watch: daily dollar/naira tracker and next-day forecast.

  python run.py                 # full daily run: collect, predict, dashboard, Telegram
  python run.py --no-telegram   # same, but print the digest instead of sending
  python run.py --digest-once   # hourly mode: Telegram only on the first run after 09:00 Lagos
  python run.py --dashboard     # rebuild docs/index.html from stored data only
  python run.py --test-telegram # send a test message
"""
import argparse
import datetime as dt
import sys

from pathlib import Path

from naira import db, pipeline, telegram

LAST_DIGEST = Path(__file__).resolve().parent / "data" / "last_digest"
DIGEST_HOUR = 9  # Lagos time; CBN has published the previous day's rate by then


def digest_due(now):
    """Hourly runs send the Telegram digest once a day: the first run at/after 09:00."""
    sent = LAST_DIGEST.read_text().strip() if LAST_DIGEST.exists() else ""
    return now.hour >= DIGEST_HOUR and sent != now.date().isoformat()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-telegram", action="store_true")
    ap.add_argument("--dashboard", action="store_true")
    ap.add_argument("--test-telegram", action="store_true")
    ap.add_argument("--digest-once", action="store_true")
    ap.add_argument("--db")
    a = ap.parse_args()
    if a.test_telegram:
        ok = telegram.send("naira-watch: Telegram delivery works ✅")
        return 0 if ok else 1
    con = db.connect(a.db)
    if a.dashboard:
        from naira import dashboard
        today = dt.datetime.now(pipeline.LAGOS).date()
        fc = pipeline.forecast(con, today)
        print(dashboard.write(pipeline.dashboard_data(con, today, fc)))
        return 0
    now = dt.datetime.now(pipeline.LAGOS)
    send = digest_due(now) if a.digest_once else not a.no_telegram
    data = pipeline.run(con, send=send)
    if a.digest_once and data.get("telegram_sent"):
        LAST_DIGEST.write_text(now.date().isoformat() + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
