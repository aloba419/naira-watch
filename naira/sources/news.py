"""News that moves the dollar/naira: RSS feeds, tagged by driver and scored.

score > 0 means the headline points to a STRONGER naira (fewer naira per dollar);
score < 0 points to a WEAKER naira. Scoring is a transparent keyword lexicon so every
score on the dashboard can be explained by the words in the headline.
"""
import datetime as dt
import email.utils
import re
import urllib.parse
import xml.etree.ElementTree as ET

from .. import http

GOOGLE = "https://news.google.com/rss/search?q={q}&hl=en-NG&gl=NG&ceid=NG:en"

FEEDS = {
    # name: (url, keep-only-if-relevant)
    "naira-fx": (GOOGLE.format(q=urllib.parse.quote("naira dollar when:2d")), False),
    "parallel": (GOOGLE.format(q=urllib.parse.quote("naira parallel market when:2d")), False),
    "cbn": (GOOGLE.format(q=urllib.parse.quote('"Central Bank of Nigeria" OR CBN forex when:2d')), False),
    "reserves": (GOOGLE.format(q=urllib.parse.quote("Nigeria external reserves when:3d")), False),
    "oil": (GOOGLE.format(q=urllib.parse.quote("Brent crude oil price when:1d")), False),
    "fed": (GOOGLE.format(q=urllib.parse.quote("Federal Reserve interest rate dollar when:1d")), False),
    "inflation": (GOOGLE.format(q=urllib.parse.quote("Nigeria inflation rate when:3d")), False),
    "nairametrics": ("https://nairametrics.com/feed/", True),
}

CATEGORIES = [
    ("CBN policy", r"\bcbn\b|central bank of nigeria|\bmpc\b|monetary policy|cardoso|\bomo\b|cash reserve"),
    ("Reserves", r"reserves?\b"),
    ("Oil", r"\boil\b|crude|brent|opec|dangote refinery|barrels?|pipeline"),
    ("US Fed & dollar", r"\bfed\b|federal reserve|powell|treasur|dollar index|\bdxy\b|us inflation|non-?farm|payroll|fomc"),
    ("Inflation", r"inflation|\bcpi\b|nbs"),
    ("Politics & security", r"election|tinubu|insecurity|attack|kidnap|strike|protest|\bnlc\b|bandit"),
    ("FX market", r"naira|forex|\bfx\b|exchange rate|nfem|parallel|black market|\bbdc\b"),
]

NAIRA = r"naira"
POS = [  # stronger naira
    NAIRA + r"\W+(?:\w+\W+){0,3}(gains?|appreciat|strengthen|rebound|firm|rall|recover|stabili)",
    r"reserves?\W+(?:\w+\W+){0,3}(ris|increas|grow|climb|hit|rebound|jump|surg)",
    r"(oil|crude|brent)\W+(?:\w+\W+){0,3}(ris|jump|surg|climb|gain|rall|up\b)",
    r"(fed|federal reserve)\W+(?:\w+\W+){0,3}(cut|ease|dovish)",
    r"dollar\W+(?:\w+\W+){0,3}(weak|fall|slip|drop|declin|slid|tumbl)",
    r"inflows?|eurobond|fx supply|injects?|intervene|liquidity boost|foreign investors? (return|buy)",
    r"inflation\W+(?:\w+\W+){0,3}(eas|declin|slow|drop|fall|moderat)",
]
NEG = [  # weaker naira
    NAIRA + r"\W+(?:\w+\W+){0,3}(fall|weak|depreciat|slump|plung|drop|los|crash|slide|dip|tumbl)",
    r"reserves?\W+(?:\w+\W+){0,3}(fall|drop|declin|los|dip|shrink|slid)",
    r"(oil|crude|brent)\W+(?:\w+\W+){0,3}(fall|drop|slump|plung|declin|slid|tumbl|down\b)",
    r"(fed|federal reserve)\W+(?:\w+\W+){0,3}(hike|hawkish|hold|keeps? rates)",
    r"dollar\W+(?:\w+\W+){0,3}(strength|rall|gain|jump|surg|climb|firm)",
    r"outflows?|scarcity|fx backlog|dollar demand|vandal|shut-?in|force majeure|downgrade",
    r"inflation\W+(?:\w+\W+){0,3}(ris|climb|jump|surg|accelerat|hit)",
]
_POS = [re.compile(p, re.I) for p in POS]
_NEG = [re.compile(p, re.I) for p in NEG]
_CAT = [(c, re.compile(p, re.I)) for c, p in CATEGORIES]


def classify(title):
    for name, rx in _CAT:
        if rx.search(title):
            return name
    return None


def score(title):
    p = sum(1 for rx in _POS if rx.search(title))
    n = sum(1 for rx in _NEG if rx.search(title))
    return max(-1.0, min(1.0, float(p - n)))


def parse_rss(xml_text, feed, keep_relevant_only=False):
    root = ET.fromstring(xml_text)
    out = []
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        link = (it.findtext("link") or "").strip()
        src_el = it.find("source")
        source = src_el.text.strip() if src_el is not None and src_el.text else feed
        if src_el is not None and title.endswith(" - " + source):
            title = title[: -len(" - " + source)]
        pub = it.findtext("pubDate") or ""
        try:
            ts = email.utils.parsedate_to_datetime(pub).astimezone(dt.timezone(dt.timedelta(hours=1)))
        except (TypeError, ValueError):
            continue
        cat = classify(title)
        if not title or not link or (keep_relevant_only and cat is None):
            continue
        out.append({"link": link, "date": ts.date().isoformat(), "published": ts.isoformat(),
                    "title": title, "source": source, "feed": feed,
                    "category": cat or "Other", "score": score(title)})
    return out


def fetch_all():
    """Returns (items, {feed: error-or-None})."""
    items, status = [], {}
    seen = set()
    for name, (url, relevant_only) in FEEDS.items():
        try:
            got = parse_rss(http.fetch(url), name, relevant_only)
            status[name] = (True, len(got), "")
        except Exception as e:  # one dead feed must not stop the rest
            status[name] = (False, 0, str(e))
            continue
        for g in got:
            key = g["title"].lower()[:80]
            if key not in seen:
                seen.add(key)
                items.append(g)
    return items, status


def daily_sentiment(rows):
    """rows: news rows -> {date: (mean score of scored items, count of relevant items)}."""
    agg = {}
    for r in rows:
        if r["category"] == "Other":
            continue
        s = agg.setdefault(r["date"], [0.0, 0])
        s[0] += r["score"]
        s[1] += 1
    return {d: (v[0] / v[1], v[1]) for d, v in agg.items()}
