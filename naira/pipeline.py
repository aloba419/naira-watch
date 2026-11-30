"""Daily run: collect -> settle yesterday's calls -> predict -> dashboard -> Telegram."""
import datetime as dt
import json
import math

from . import calendar as cal
from . import db, model
from .sources import cbn, fred, news, parallel

LAGOS = dt.timezone(dt.timedelta(hours=1))
HISTORY_START = "2023-06-01"


def _try(con, run_at, name, fn):
    try:
        rows = fn()
        db.log_source(con, run_at, name, True, rows if isinstance(rows, int) else len(rows or []))
        return rows
    except Exception as e:  # each source fails on its own
        db.log_source(con, run_at, name, False, 0, e)
        print(f"[warn] {name}: {e}")
        return None


def collect(con, today, run_at):
    def official():
        rows = cbn.fetch(since=HISTORY_START)
        db.upsert_rates(con, rows)
        return rows
    _try(con, run_at, "CBN official rate", official)

    for key, (code, label) in fred.SERIES.items():
        def one(key=key):
            pts = fred.fetch(key, since=HISTORY_START)
            db.upsert_macro(con, key, pts)
            return pts
        _try(con, run_at, f"FRED {label}", one)

    items, status = news.fetch_all()
    db.upsert_news(con, items)
    for feed, (ok, n, err) in status.items():
        db.log_source(con, run_at, f"News: {feed}", ok, n, err)

    day = today.isoformat()
    for name, fn in (("Binance P2P USDT/NGN", lambda: [parallel.binance(day)]),
                     ("Bybit P2P USDT/NGN", lambda: [parallel.bybit(day)]),
                     ("Quidax USDT/NGN", lambda: [parallel.quidax(day)])):
        rows = _try(con, run_at, name, fn)
        if rows:
            db.upsert_rates(con, rows)

    if len(db.series(con, "parallel")) < model.MIN_PARALLEL_HISTORY:
        rows = _try(con, run_at, "Quidax history (backfill)", parallel.quidax_history)
        if rows:
            db.upsert_rates(con, rows)

    def headline_quotes():
        all_news = [dict(r) for r in con.execute("SELECT date, title FROM news")]
        rows = parallel.news_rows(all_news)
        con.execute("DELETE FROM rates WHERE market='parallel' AND source='news'")
        db.upsert_rates(con, rows)
        return rows
    _try(con, run_at, "Parallel quotes from headlines", headline_quotes)


def macro_aligned(con):
    return {k: model.Aligned(db.macro_series(con, k)) for k in fred.SERIES}


def sentiment(con, today, days=2):
    since = (today - dt.timedelta(days=days - 1)).isoformat()
    rows = [dict(r) for r in con.execute("SELECT * FROM news WHERE date >= ?", (since,))]
    agg = news.daily_sentiment(rows)
    tot = sum(v[0] * v[1] for v in agg.values())
    n = sum(v[1] for v in agg.values())
    return (tot / n if n else 0.0, n)


def forecast(con, today):
    off = db.series(con, "official")
    if len(off) < 150:
        raise RuntimeError(f"only {len(off)} official observations - is the CBN source down?")
    dates, rates = [d for d, _ in off], [r for _, r in off]
    macro = macro_aligned(con)
    X, y, _ = model.build_dataset(dates, rates, macro)
    m = model.Logistic().fit(X, y)
    bt = model.backtest(X, y)

    sent = sentiment(con, today)
    par = db.series(con, "parallel")
    premium = None
    if par and (dt.date.fromisoformat(dates[-1]) - dt.date.fromisoformat(par[-1][0])).days <= 3:
        premium = par[-1][1] / rates[-1] - 1

    target = cal.next_business_day(dt.date.fromisoformat(dates[-1]))
    p_off = model.predict(dates, rates, macro, target, sent, premium, m,
                          method=bt["best"], method_acc=bt["best_acc"])
    p_off.update(market="official", made_on=today.isoformat(),
                 method=f"{bt['best_label'].split(':')[0].split(' (')[0]} · best of 3 over {bt['days']} days")
    db.save_prediction(con, p_off)

    p_par = None
    if par:
        pd_, pr = [d for d, _ in par], [r for _, r in par]
        last = dt.date.fromisoformat(pd_[-1])
        ptarget = max(today, last) + dt.timedelta(days=1)
        p_par = model.predict_parallel(pd_, pr, p_off, ptarget, sent, macro)
        p_par.update(market="parallel", made_on=today.isoformat())
        db.save_prediction(con, p_par)
    # Multi-day outlook. Official fixes on business days; P2P trades every day.
    def logrets(r):
        return [math.log(r[k] / r[k - 1]) for k in range(max(1, len(r) - 20), len(r))]
    off_days, d = [], dt.date.fromisoformat(p_off["target_date"])
    while len(off_days) < 6:
        off_days.append(d.isoformat())
        d = cal.next_business_day(d)
    p_off["outlook"] = model.outlook(p_off, logrets(rates), off_days)
    p_off["trend"] = model.trend_summary(dates, rates)
    if p_par:
        t0 = dt.date.fromisoformat(p_par["target_date"])
        par_days = [(t0 + dt.timedelta(days=k)).isoformat() for k in range(6)]
        p_par["outlook"] = model.outlook(p_par, logrets(pr) if len(pr) > 10 else logrets(rates), par_days)
        p_par["trend"] = model.trend_summary(pd_, pr)

    tomorrow = (today + dt.timedelta(days=1)).isoformat()

    def pick(p):
        if not p:
            return None
        return next((o for o in p["outlook"] if o["date"] >= tomorrow), p["outlook"][-1])
    return {"official": p_off, "parallel": p_par, "backtest": bt, "premium": premium,
            "sentiment": sent,
            "tomorrow": {"date": tomorrow, "official": pick(p_off), "parallel": pick(p_par)}}


def track_record(con, limit=60):
    rows = [dict(r) for r in con.execute(
        "SELECT target_date, market, base_rate, p_weaker, low, high, actual, hit, in_range "
        "FROM predictions WHERE actual IS NOT NULL ORDER BY target_date DESC LIMIT ?", (limit,))]
    stats = {}
    for mkt in ("official", "parallel"):
        r = [x for x in rows if x["market"] == mkt]
        stats[mkt] = {"n": len(r),
                      "hit": sum(x["hit"] for x in r) / len(r) if r else None,
                      "in_range": sum(x["in_range"] for x in r) / len(r) if r else None}
    return rows, stats


def sources_status(con):
    out = []
    for r in con.execute(
            "SELECT source, MAX(run_at) AS last_run FROM source_runs GROUP BY source ORDER BY source"):
        last = con.execute("SELECT ok, rows, detail FROM source_runs WHERE source=? AND run_at=?",
                           (r["source"], r["last_run"])).fetchone()
        ok_at = con.execute("SELECT MAX(run_at) FROM source_runs WHERE source=? AND ok=1",
                            (r["source"],)).fetchone()[0]
        out.append({"source": r["source"], "ok": bool(last["ok"]), "rows": last["rows"],
                    "detail": last["detail"], "last_run": r["last_run"], "last_ok": ok_at})
    return out


def dashboard_data(con, today, fc):
    since = "2024-01-01"
    track, stats = track_record(con)
    par_rows = [dict(r) for r in con.execute(
        "SELECT date, source, rate, buy, sell, volume FROM rates WHERE market='parallel' ORDER BY date")]
    week_ago = (today - dt.timedelta(days=7)).isoformat()
    news_rows = [dict(r) for r in con.execute(
        "SELECT date, published, title, link, source, category, score FROM news "
        "WHERE date >= ? ORDER BY published DESC LIMIT 200", (week_ago,))]
    sent_days = news.daily_sentiment([dict(r) for r in con.execute(
        "SELECT date, category, score FROM news WHERE date >= ?", ((today - dt.timedelta(days=60)).isoformat(),))])
    return {
        "generated": dt.datetime.now(LAGOS).strftime("%Y-%m-%d %H:%M WAT"),
        "official": [[d, r] for d, r in db.series(con, "official") if d >= since],
        "parallel": [[d, r] for d, r in db.series(con, "parallel") if d >= since],
        "parallel_quotes": par_rows[-120:],
        "macro": {k: [[d, v] for d, v in db.macro_series(con, k) if d >= since]
                  for k in fred.SERIES},
        "macro_labels": {k: v[1] for k, v in fred.SERIES.items()},
        "forecast": fc,
        "track": track, "track_stats": stats,
        "news": news_rows,
        "news_daily": [[d, round(s, 3), n] for d, (s, n) in sorted(sent_days.items())],
        "calendar": cal.events_between(today, today + dt.timedelta(days=45)),
        "sources": sources_status(con),
    }


def run(con, today=None, send=True, out_html=None):
    from . import dashboard, telegram
    today = today or dt.datetime.now(LAGOS).date()
    run_at = dt.datetime.now(LAGOS).strftime("%Y-%m-%dT%H:%M")
    collect(con, today, run_at)
    settled = db.settle(con)
    fc = forecast(con, today)
    data = dashboard_data(con, today, fc)
    path = dashboard.write(data, out_html)
    print(f"settled {settled} predictions; dashboard -> {path}")
    print(json.dumps({k: fc[k] and {x: fc[k][x] for x in ("target_date", "p_weaker", "low", "mid", "high")}
                      for k in ("official", "parallel")}, indent=1))
    data["telegram_sent"] = bool(send and telegram.send(telegram.digest(data)))
    return data
