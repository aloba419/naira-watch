"""Global dollar drivers from FRED (no API key needed for the CSV endpoint)."""
from .. import http

SERIES = {
    "dxy": ("DTWEXBGS", "Broad US dollar index"),
    "brent": ("DCOILBRENTEU", "Brent crude, $/bbl"),
    "us10y": ("DGS10", "US 10-year Treasury yield, %"),
}


def parse_csv(text):
    out = []
    for line in text.strip().splitlines()[1:]:
        parts = line.split(",")
        if len(parts) != 2 or parts[1].strip() in ("", "."):
            continue
        try:
            out.append((parts[0].strip(), float(parts[1])))
        except ValueError:
            continue
    return out


def fetch(name, since="2023-01-01"):
    code = SERIES[name][0]
    # FRED stalls browser and unknown user agents but serves urllib's default at once.
    return parse_csv(http.fetch(f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={code}&cosd={since}",
                                ua=None, timeout=40))
