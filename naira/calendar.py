"""Holidays and scheduled events that change FX liquidity or sentiment.

Nigerian Islamic holidays depend on moon sighting; dates marked "(approx.)" can move a
day and are announced by the FG shortly before. Edit data/events.json to add CBN MPC
dates, data releases or anything else you want flagged - it is merged with this list.
"""
import datetime as dt
import json
from pathlib import Path

EVENTS_FILE = Path(__file__).resolve().parent.parent / "data" / "events.json"

NG_HOLIDAYS = {
    "2026-01-01": "New Year's Day", "2026-03-20": "Eid al-Fitr (approx.)",
    "2026-04-03": "Good Friday", "2026-04-06": "Easter Monday", "2026-05-01": "Workers' Day",
    "2026-05-27": "Eid al-Adha (approx.)", "2026-06-12": "Democracy Day",
    "2026-08-26": "Mawlid (approx.)", "2026-10-01": "Independence Day",
    "2026-12-25": "Christmas Day", "2026-12-28": "Boxing Day (observed)",
    "2027-01-01": "New Year's Day", "2027-03-10": "Eid al-Fitr (approx.)",
    "2027-03-26": "Good Friday", "2027-03-29": "Easter Monday",
    "2027-05-03": "Workers' Day (observed)", "2027-05-17": "Eid al-Adha (approx.)",
    "2027-06-14": "Democracy Day (observed)", "2027-08-16": "Mawlid (approx., observed)",
    "2027-10-01": "Independence Day", "2027-12-27": "Christmas Day (observed)",
    "2027-12-28": "Boxing Day (observed)",
}

US_HOLIDAYS = {
    "2026-01-01": "New Year's Day", "2026-01-19": "MLK Day", "2026-02-16": "Presidents' Day",
    "2026-05-25": "Memorial Day", "2026-06-19": "Juneteenth", "2026-07-03": "Independence Day (obs.)",
    "2026-09-07": "Labor Day", "2026-10-12": "Columbus Day", "2026-11-11": "Veterans Day",
    "2026-11-26": "Thanksgiving", "2026-12-25": "Christmas Day",
    "2027-01-01": "New Year's Day", "2027-01-18": "MLK Day", "2027-02-15": "Presidents' Day",
    "2027-05-31": "Memorial Day", "2027-06-18": "Juneteenth (obs.)",
    "2027-07-05": "Independence Day (obs.)", "2027-09-06": "Labor Day",
    "2027-10-11": "Columbus Day", "2027-11-11": "Veterans Day", "2027-11-25": "Thanksgiving",
    "2027-12-24": "Christmas Day (obs.)",
}

# FOMC rate decisions (second day of each meeting). 2027 dates are tentative: verify on
# federalreserve.gov and correct in data/events.json if they differ.
FOMC = ["2026-12-09", "2027-01-27", "2027-03-17", "2027-04-28", "2027-06-16",
        "2027-07-28", "2027-09-22", "2027-10-27", "2027-12-08"]


def _d(s):
    return dt.date.fromisoformat(s)


def first_friday(year, month):
    d = dt.date(year, month, 1)
    return d + dt.timedelta(days=(4 - d.weekday()) % 7)


def user_events():
    if not EVENTS_FILE.exists():
        return []
    try:
        return json.loads(EVENTS_FILE.read_text())
    except ValueError:
        return []


def events_between(start, end):
    """List of {date, kind, title, region, impact} between two dates inclusive."""
    out = []
    for d, t in NG_HOLIDAYS.items():
        out.append({"date": d, "kind": "holiday", "region": "NG", "title": t, "impact": "thin liquidity"})
    for d, t in US_HOLIDAYS.items():
        out.append({"date": d, "kind": "holiday", "region": "US", "title": t, "impact": "thin USD liquidity"})
    for d in FOMC:
        out.append({"date": d, "kind": "event", "region": "US", "title": "FOMC rate decision",
                    "impact": "high"})
    y, m = start.year, start.month
    while dt.date(y, m, 1) <= end:
        out.append({"date": first_friday(y, m).isoformat(), "kind": "event", "region": "US",
                    "title": "US jobs report (NFP, usual date)", "impact": "high"})
        nxt = dt.date(y, m, 28) + dt.timedelta(days=4)
        last = nxt - dt.timedelta(days=nxt.day)
        while last.weekday() >= 5:
            last -= dt.timedelta(days=1)
        out.append({"date": last.isoformat(), "kind": "seasonal", "region": "NG",
                    "title": "Month-end FX demand", "impact": "medium"})
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    for e in user_events():
        out.append({"kind": "event", "region": "NG", "impact": "high", **e})
    s, e_ = start.isoformat(), end.isoformat()
    seen, uniq = set(), []
    for ev in sorted(out, key=lambda x: (x["date"], x["title"])):
        key = (ev["date"], ev["title"])
        if s <= ev["date"] <= e_ and key not in seen:
            seen.add(key)
            uniq.append(ev)
    return uniq


def is_business_day(d):
    return d.weekday() < 5 and d.isoformat() not in NG_HOLIDAYS


def next_business_day(d):
    d += dt.timedelta(days=1)
    while not is_business_day(d):
        d += dt.timedelta(days=1)
    return d


def flags_for(target, base):
    """Calendar features for predicting `target` from `base` (both dates)."""
    gap = (target - base).days
    window = events_between(base + dt.timedelta(days=1), target + dt.timedelta(days=1))
    high = [e for e in window if e.get("impact") == "high"]
    hol = [e for e in events_between(target - dt.timedelta(days=1), target + dt.timedelta(days=1))
           if e["kind"] == "holiday"]
    nxt = dt.date(target.year, target.month, 28) + dt.timedelta(days=4)
    month_end = (nxt - dt.timedelta(days=nxt.day) - target).days <= 2
    return {"gap_days": gap, "event_near": 1.0 if high else 0.0,
            "holiday_near": 1.0 if hol else 0.0, "month_end": 1.0 if month_end else 0.0,
            "december": 1.0 if target.month == 12 else 0.0,
            "notes": [e["title"] for e in high + hol]}
