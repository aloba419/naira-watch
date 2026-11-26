"""SQLite storage. One file (data/naira.db) committed back by the daily job."""
import json
import sqlite3
from pathlib import Path

DEFAULT_PATH = Path(__file__).resolve().parent.parent / "data" / "naira.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS rates (
  date TEXT, market TEXT, source TEXT,
  rate REAL, buy REAL, sell REAL, volume REAL,
  PRIMARY KEY (date, market, source));
CREATE TABLE IF NOT EXISTS macro (
  date TEXT, series TEXT, value REAL,
  PRIMARY KEY (date, series));
CREATE TABLE IF NOT EXISTS news (
  link TEXT PRIMARY KEY, date TEXT, published TEXT, title TEXT,
  source TEXT, feed TEXT, category TEXT, score REAL);
CREATE TABLE IF NOT EXISTS predictions (
  target_date TEXT, market TEXT, made_on TEXT, base_date TEXT,
  base_rate REAL, p_weaker REAL, low REAL, mid REAL, high REAL,
  drivers TEXT, actual REAL, hit INTEGER, in_range INTEGER,
  PRIMARY KEY (target_date, market));
CREATE TABLE IF NOT EXISTS source_runs (
  run_at TEXT, source TEXT, ok INTEGER, rows INTEGER, detail TEXT,
  PRIMARY KEY (run_at, source));
"""


def connect(path=None):
    path = Path(path or DEFAULT_PATH)
    if str(path) != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(path))
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    return con


def upsert_rates(con, rows):
    """rows: dicts with date, market, source, rate, and optional buy/sell/volume."""
    con.executemany(
        "INSERT OR REPLACE INTO rates VALUES (:date,:market,:source,:rate,:buy,:sell,:volume)",
        [{"buy": None, "sell": None, "volume": None, **r} for r in rows])
    con.commit()


def upsert_macro(con, series, points):
    con.executemany("INSERT OR REPLACE INTO macro VALUES (?,?,?)",
                    [(d, series, v) for d, v in points])
    con.commit()


def upsert_news(con, items):
    con.executemany(
        "INSERT OR IGNORE INTO news VALUES (:link,:date,:published,:title,:source,:feed,:category,:score)",
        items)
    con.commit()


def log_source(con, run_at, source, ok, rows=0, detail=""):
    con.execute("INSERT OR REPLACE INTO source_runs VALUES (?,?,?,?,?)",
                (run_at, source, int(ok), rows, str(detail)[:300]))
    con.commit()


# Exchange quotes are preferred over headline-extracted quotes for the parallel market.
PARALLEL_PRIORITY = ("binance_p2p", "bybit_p2p", "quidax", "news")


def series(con, market):
    """Daily (date, rate) list for a market, oldest first.

    Official: the CBN central rate. Parallel: median of exchange quotes that day;
    headline-extracted quotes only fill days with no exchange quote."""
    rows = con.execute("SELECT date, source, rate FROM rates WHERE market=? ORDER BY date",
                       (market,)).fetchall()
    by_date = {}
    for r in rows:
        by_date.setdefault(r["date"], {})[r["source"]] = r["rate"]
    out = []
    for d in sorted(by_date):
        srcs = by_date[d]
        if market == "parallel":
            exch = [v for s, v in srcs.items() if s != "news"]
            vals = exch or [v for s, v in srcs.items() if s == "news"]
        else:
            vals = list(srcs.values())
        vals = sorted(vals)
        n = len(vals)
        out.append((d, vals[n // 2] if n % 2 else (vals[n // 2 - 1] + vals[n // 2]) / 2))
    return out


def macro_series(con, name):
    return [(r["date"], r["value"]) for r in con.execute(
        "SELECT date, value FROM macro WHERE series=? ORDER BY date", (name,))]


def save_prediction(con, p):
    con.execute(
        "INSERT OR REPLACE INTO predictions (target_date, market, made_on, base_date, base_rate,"
        " p_weaker, low, mid, high, drivers) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (p["target_date"], p["market"], p["made_on"], p["base_date"], p["base_rate"],
         p["p_weaker"], p["low"], p["mid"], p["high"], json.dumps(p["drivers"])))
    con.commit()


def settle(con):
    """Fill in actual outcome for predictions whose target date now has a rate."""
    n = 0
    for market in ("official", "parallel"):
        actual = dict(series(con, market))
        for p in con.execute("SELECT * FROM predictions WHERE market=? AND actual IS NULL",
                             (market,)).fetchall():
            a = actual.get(p["target_date"])
            if a is None:
                continue
            weaker = a > p["base_rate"]
            hit = int(weaker == (p["p_weaker"] >= 0.5))
            in_range = int(p["low"] <= a <= p["high"])
            con.execute("UPDATE predictions SET actual=?, hit=?, in_range=? "
                        "WHERE target_date=? AND market=?",
                        (a, hit, in_range, p["target_date"], market))
            n += 1
    con.commit()
    return n
