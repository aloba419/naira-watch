"""Parallel-market proxies.

There is no official parallel-market feed. We use:
  * Binance P2P and Bybit P2P USDT/NGN ads (the de-facto street dollar price; ad liquidity = volume proxy)
  * Quidax USDT/NGN ticker (Nigerian exchange; 24h traded volume)
  * Quotes pulled out of news headlines that mention the parallel/black market
Some Nigerian ISPs block the exchanges' DNS, so those two may fail locally but work
on GitHub's runners. Each source fails independently.
"""
import re
import statistics

from .. import http

BINANCE = "https://p2p.binance.com/bapi/c2c/v2/friendly/c2c/adv/search"
BYBIT = "https://api2.bybit.com/fiat/otc/item/online"
QUIDAX_TICKER = "https://www.quidax.com/api/v1/markets/tickers/usdtngn"
QUIDAX_K = "https://www.quidax.com/api/v1/markets/usdtngn/k?period=1440&limit={limit}"

# Plausible USD/NGN band; anything outside is a parsing accident.
LO, HI = 700.0, 4000.0


def _ok(v):
    return LO <= v <= HI


def _binance_side(trade_type):
    d = http.get_json(BINANCE, data={"asset": "USDT", "fiat": "NGN", "tradeType": trade_type,
                                     "page": 1, "rows": 20, "payTypes": [],
                                     "publisherType": None},
                      headers={"Origin": "https://p2p.binance.com"})
    ads = [a["adv"] for a in d.get("data") or []]
    prices = [float(a["price"]) for a in ads][:10]
    liq = sum(float(a.get("surplusAmount") or 0) for a in ads)
    if not prices:
        raise RuntimeError("binance p2p returned no ads")
    return statistics.median(prices), liq


def binance(day):
    # tradeType BUY = ads where the user buys USDT (what you pay = dealer's selling price).
    sell, liq_s = _binance_side("BUY")
    buy, liq_b = _binance_side("SELL")
    mid = (buy + sell) / 2
    if not _ok(mid):
        raise RuntimeError(f"binance mid out of range: {mid}")
    return {"date": day, "market": "parallel", "source": "binance_p2p", "rate": round(mid, 2),
            "buy": round(buy, 2), "sell": round(sell, 2), "volume": round(liq_s + liq_b, 0)}


def parse_bybit(d):
    """Bybit P2P response -> (median of top-10 prices, USDT on offer)."""
    if str(d.get("ret_code", 0)) != "0":
        raise RuntimeError(f"bybit p2p error: {d.get('ret_msg')}")
    items = ((d.get("result") or {}).get("items")) or []
    prices = [float(i["price"]) for i in items if i.get("price")][:10]
    liq = sum(float(i.get("lastQuantity") or 0) for i in items)
    if not prices:
        raise RuntimeError("bybit p2p returned no ads")
    return statistics.median(prices), liq


def _bybit_side(side):
    # side "1" = ads where the user buys USDT (the dealer's selling price); "0" = user sells.
    return parse_bybit(http.get_json(BYBIT, data={
        "userId": "", "tokenId": "USDT", "currencyId": "NGN", "payment": [], "side": side,
        "size": "20", "page": "1", "amount": "", "authMaker": False, "canTrade": False},
        headers={"Origin": "https://www.bybit.com", "Referer": "https://www.bybit.com/"}))


def bybit(day):
    sell, liq_s = _bybit_side("1")
    buy, liq_b = _bybit_side("0")
    mid = (buy + sell) / 2
    if not _ok(mid):
        raise RuntimeError(f"bybit mid out of range: {mid}")
    return {"date": day, "market": "parallel", "source": "bybit_p2p", "rate": round(mid, 2),
            "buy": round(buy, 2), "sell": round(sell, 2), "volume": round(liq_s + liq_b, 0)}


def quidax(day):
    d = http.get_json(QUIDAX_TICKER)
    t = (d.get("data") or {}).get("ticker") or d.get("ticker") or {}
    last = float(t.get("last") or 0)
    if not _ok(last):
        raise RuntimeError(f"quidax last out of range: {last}")
    return {"date": day, "market": "parallel", "source": "quidax", "rate": last,
            "buy": float(t["buy"]) if t.get("buy") else None,
            "sell": float(t["sell"]) if t.get("sell") else None,
            "volume": float(t["vol"]) if t.get("vol") else None}


def quidax_history(limit=400):
    """Daily closes, for backfilling parallel history. Shape: [[ts, o, h, l, c, v], ...]."""
    import datetime as dt
    d = http.get_json(QUIDAX_K.format(limit=limit))
    rows = d.get("data", d) if isinstance(d, dict) else d
    out = []
    for k in rows or []:
        try:
            day = dt.datetime.fromtimestamp(int(k[0]), dt.timezone.utc).date().isoformat()
            close, vol = float(k[4]), float(k[5])
        except (TypeError, ValueError, IndexError):
            continue
        if _ok(close):
            out.append({"date": day, "market": "parallel", "source": "quidax", "rate": close,
                        "buy": None, "sell": None, "volume": vol})
    return out


PARALLEL_WORDS = re.compile(r"parallel|black market|street|bdc|bureau|p2p", re.I)
# ₦1,455 / N1,455 / N1455 / ₦1,455.50 / N1,455/$
NAIRA_NUM = re.compile(r"(?:₦|\bN)\s?(\d{1,2},?\d{3}(?:\.\d+)?)")


# Headlines often carry both rates ("N1,393 at NAFEM, N1,446 in parallel market"), so a
# number only counts when it sits in the same clause as a parallel-market word.
CLAUSE_SPLIT = re.compile(r"(?<!\d),|,(?!\d{3})|[;:|]|\s+(?:as|while|but|amid|and|after|vs\.?)\s+|\s[-–—]\s", re.I)
OFFICIAL_WORDS = re.compile(r"official|nafem|nfem|i&e|cbn rate|window", re.I)
FORECAST_WORDS = re.compile(r"\bseen\b|could|may\b|might|expect|forecast|project|predict|target|likely|to hit", re.I)


def quotes_from_headlines(items):
    """items: news dicts (date, title). Returns {date: [rates]} for parallel-market quotes."""
    out = {}
    for it in items:
        for clause in CLAUSE_SPLIT.split(it["title"]):
            if (not clause or not PARALLEL_WORDS.search(clause) or OFFICIAL_WORDS.search(clause)
                    or FORECAST_WORDS.search(clause)):
                continue
            for m in NAIRA_NUM.finditer(clause):
                v = float(m.group(1).replace(",", ""))
                if _ok(v):
                    out.setdefault(it["date"], []).append(v)
    return out


def news_rows(items):
    return [{"date": d, "market": "parallel", "source": "news",
             "rate": statistics.median(v), "buy": None, "sell": None, "volume": float(len(v))}
            for d, v in sorted(quotes_from_headlines(items).items())]
