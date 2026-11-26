"""Official rate: CBN's public exchange-rate API (full history since 2001)."""
from .. import http

URL = "https://www.cbn.gov.ng/api/GetAllExchangeRates"


def parse_usd(rows):
    out = {}
    for r in rows:
        if str(r.get("currency", "")).strip().upper() != "US DOLLAR":
            continue
        try:
            out[r["ratedate"][:10]] = {
                "date": r["ratedate"][:10], "market": "official", "source": "cbn",
                "rate": float(r["centralrate"]), "buy": float(r["buyingrate"]),
                "sell": float(r["sellingrate"]), "volume": None}
        except (KeyError, TypeError, ValueError):
            continue
    return [out[d] for d in sorted(out)]


def fetch(since=None):
    rows = parse_usd(http.get_json(URL, timeout=90))
    return [r for r in rows if since is None or r["date"] >= since]
