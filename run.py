#!/usr/bin/env python3
"""naira-watch: daily dollar/naira tracker and next-day forecast.

  python run.py                 # full daily run: collect, predict, dashboard, Telegram
  python run.py --no-telegram   # same, but print the digest instead of sending
  python run.py --dashboard     # rebuild docs/index.html from stored data only
  python run.py --test-telegram # send a test message
"""
import argparse
import datetime as dt
import sys

from naira import db, pipeline, telegram


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-telegram", action="store_true")
    ap.add_argument("--dashboard", action="store_true")
    ap.add_argument("--test-telegram", action="store_true")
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
    pipeline.run(con, send=not a.no_telegram)
    return 0


if __name__ == "__main__":
    sys.exit(main())
