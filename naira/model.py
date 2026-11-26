"""Next-day direction + range model for USD/NGN.

Core: a small L2 logistic regression on price momentum, volatility, global dollar
drivers (FRED) and calendar flags, trained on the official CBN series since TRAIN_START
(after the 2023-24 devaluation shock). Every prediction also carries a per-feature
breakdown so the dashboard can say *why*.

Two transparent overlays sit on top, because their history is too short to train on yet:
  * news tilt  - today's headline sentiment (keyword-scored)
  * premium    - a wide parallel-vs-official gap tends to pull the official rate weaker
"""
import bisect
import datetime as dt
import math
import statistics

from . import calendar as cal

TRAIN_START = "2024-03-01"
MIN_PARALLEL_HISTORY = 60

FEATURES = [
    ("r1", "Last day's move"),
    ("r5", "5-day trend"),
    ("r20", "20-day trend"),
    ("ma_gap", "Distance from 20-day average"),
    ("vol20", "Recent volatility"),
    ("dxy5", "US dollar index, 5-day change"),
    ("brent5", "Brent oil, 5-day change"),
    ("us10_5", "US 10y yield, 5-day change"),
    ("gap_days", "Days until next fixing"),
    ("event_near", "Big event (Fed/US jobs/MPC) near"),
    ("holiday_near", "Holiday near (thin volume)"),
    ("month_end", "Month-end demand"),
    ("december", "December import/travel demand"),
]
LABELS = dict(FEATURES)
NAMES = [f for f, _ in FEATURES]


def _logit(p):
    p = min(max(p, 1e-6), 1 - 1e-6)
    return math.log(p / (1 - p))


def _sig(z):
    return 1 / (1 + math.exp(-max(-30, min(30, z))))


class Aligned:
    """Value of a (date, value) series on or before a given date."""

    def __init__(self, pts):
        self.d = [p[0] for p in pts]
        self.v = [p[1] for p in pts]

    def at(self, date, back=0):
        i = bisect.bisect_right(self.d, date) - 1 - back
        return self.v[i] if i >= 0 and self.d else None

    def chg(self, date, n, pct=True):
        a, b = self.at(date), self.at(date, n)
        if a is None or b is None:
            return 0.0
        return (a / b - 1) if pct else (a - b)


def features_at(dates, rates, i, macro, target):
    """Feature dict for predicting the move after index i (to date `target`)."""
    lr = [math.log(rates[k] / rates[k - 1]) for k in range(max(1, i - 19), i + 1)]
    d = dates[i]
    ma20 = statistics.fmean(rates[max(0, i - 19): i + 1])
    f = {
        "r1": math.log(rates[i] / rates[i - 1]) if i >= 1 else 0.0,
        "r5": math.log(rates[i] / rates[max(0, i - 5)]),
        "r20": math.log(rates[i] / rates[max(0, i - 20)]),
        "ma_gap": rates[i] / ma20 - 1,
        "vol20": statistics.pstdev(lr) if len(lr) > 1 else 0.0,
        "dxy5": macro["dxy"].chg(d, 5),
        "brent5": macro["brent"].chg(d, 5),
        "us10_5": macro["us10y"].chg(d, 5, pct=False),
    }
    flags = cal.flags_for(target, dt.date.fromisoformat(d))
    f.update({k: flags[k] for k in ("gap_days", "event_near", "holiday_near", "month_end", "december")})
    return f, flags["notes"]


def build_dataset(dates, rates, macro, start=TRAIN_START):
    X, y, idx = [], [], []
    for i in range(21, len(dates) - 1):
        if dates[i] < start:
            continue
        f, _ = features_at(dates, rates, i, macro, dt.date.fromisoformat(dates[i + 1]))
        X.append([f[n] for n in NAMES])
        y.append(1 if rates[i + 1] > rates[i] else 0)
        idx.append(i)
    return X, y, idx


class Logistic:
    def fit(self, X, y, l2=0.5, iters=500, lr=0.2):
        n, k = len(X), len(X[0])
        self.mu = [statistics.fmean(c) for c in zip(*X)]
        self.sd = [statistics.pstdev(c) or 1.0 for c in zip(*X)]
        Z = [[(r[j] - self.mu[j]) / self.sd[j] for j in range(k)] for r in X]
        w, b = [0.0] * k, _logit(min(max(statistics.fmean(y), 0.05), 0.95))
        for _ in range(iters):
            gw, gb = [0.0] * k, 0.0
            for zr, t in zip(Z, y):
                e = _sig(b + sum(wj * zj for wj, zj in zip(w, zr))) - t
                gb += e
                for j in range(k):
                    gw[j] += e * zr[j]
            b -= lr * gb / n
            w = [wj - lr * (g / n + l2 * wj / n) for wj, g in zip(w, gw)]
        self.w, self.b = w, b
        return self

    def contributions(self, x):
        return [wj * (xj - m) / s for wj, xj, m, s in zip(self.w, x, self.mu, self.sd)]

    def prob(self, x):
        return _sig(self.b + sum(self.contributions(x)))


METHODS = {
    "logistic": "Logistic model (momentum, dollar index, oil, yields, calendar)",
    "momentum": "Trend-following: repeat the last move",
    "reversal": "Mean-reversion: reverse the last move",
}


def backtest(X, y, test=120, refit_every=20):
    """Walk-forward over the last `test` days: every method only sees the past.

    USD/NGN switches regimes (2023-24 the CBN rate mostly reversed its last move; since
    2025 it mostly continues it), so the daily call uses whichever method has been most
    accurate over this window."""
    n = len(X)
    if n < test + 100:
        test = max(0, n - 100)
    hits = {k: 0 for k in METHODS}
    always = 0
    for start in range(n - test, n, refit_every):
        m = Logistic().fit(X[:start], y[:start], iters=300)
        for i in range(start, min(start + refit_every, n)):
            t = bool(y[i])
            hits["logistic"] += int((m.prob(X[i]) >= 0.5) == t)
            hits["momentum"] += int((X[i][0] > 0) == t)
            hits["reversal"] += int((X[i][0] < 0) == t)
            always += y[i]
    acc = {k: (v / test if test else None) for k, v in hits.items()}
    best = max(acc, key=lambda k: acc[k] or 0) if test else "logistic"
    return {"days": test, **acc, "model": acc["logistic"],
            "always_weaker": always / test if test else None, "best": best,
            "best_label": METHODS[best], "best_acc": acc[best]}


def _range(rate, p, rets, widen):
    vol = statistics.pstdev(rets) if len(rets) > 1 else 0.004
    vol = max(vol, 0.0005)
    drift = (2 * p - 1) * statistics.fmean([abs(r) for r in rets]) if rets else 0.0
    sigma = vol * widen
    return (round(rate * math.exp(drift - 1.645 * sigma), 2),
            round(rate * math.exp(drift), 2),
            round(rate * math.exp(drift + 1.645 * sigma), 2))


def news_overlay(sent):
    """sent: (mean score, count) for the last day or two. Positive score = stronger naira."""
    mean, count = sent
    w = 0.8 * mean * min(1.0, count / 5)
    return -w  # stronger-naira news lowers P(weaker)


def predict(dates, rates, macro, target, sent=(0.0, 0), premium=None, model=None,
            method="logistic", method_acc=None):
    """Prediction for the move from dates[-1] to `target`.

    method: which base call to use (see METHODS); method_acc is its recent hit rate,
    used as the confidence of the trend/reversal rules."""
    i = len(dates) - 1
    f, notes = features_at(dates, rates, i, macro, target)
    if method == "logistic":
        x = [f[n] for n in NAMES]
        contrib = model.contributions(x)
        z = model.b + sum(contrib)
        drivers = [{"name": LABELS[n], "value": round(f[n], 5), "push": round(c, 3)}
                   for n, c in zip(NAMES, contrib)]
    else:
        acc = min(max(method_acc or 0.55, 0.5), 0.75)
        up = f["r1"] > 0 if method == "momentum" else f["r1"] < 0
        z = _logit(acc) if up else -_logit(acc)
        if f["r1"] == 0:
            z = 0.0
        last = "weakened" if f["r1"] > 0 else "strengthened" if f["r1"] < 0 else "was flat"
        drivers = [{"name": f"{METHODS[method].split(':')[0]}: naira {last} last fixing "
                            f"(right {acc:.0%} of recent days)",
                    "value": round(f["r1"], 5), "push": round(z, 3)}]
    nz = news_overlay(sent)
    if sent[1]:
        drivers.append({"name": f"News sentiment ({sent[1]} headlines)", "value": round(sent[0], 3),
                        "push": round(nz, 3)})
    z += nz
    if premium is not None:
        pz = max(-0.5, min(0.8, (premium - 0.03) * 8))
        drivers.append({"name": "Parallel premium over official", "value": round(premium, 4),
                        "push": round(pz, 3)})
        z += pz
    p = _sig(z)
    rets = [math.log(rates[k] / rates[k - 1]) for k in range(max(1, i - 19), i + 1)]
    widen = 1.3 if (f["event_near"] or f["holiday_near"]) else 1.0
    low, mid, high = _range(rates[i], p, rets, widen)
    drivers.sort(key=lambda d: -abs(d["push"]))
    return {"base_date": dates[i], "base_rate": rates[i], "target_date": target.isoformat(),
            "p_weaker": round(p, 4), "low": low, "mid": mid, "high": high,
            "drivers": drivers, "notes": notes}


def predict_parallel(dates, rates, official_pred, target, sent=(0.0, 0), macro=None):
    """Parallel market. With enough history, train its own model; otherwise lean on the
    official call, the parallel market's own momentum and the news."""
    if len(dates) >= MIN_PARALLEL_HISTORY + 22 and macro is not None:
        X, y, _ = build_dataset(dates, rates, macro, start="0000")
        m = Logistic().fit(X, y)
        out = predict(dates, rates, macro, target, sent, None, m)
        out["method"] = "trained on parallel history"
        return out
    z = 0.6 * _logit(official_pred["p_weaker"])
    drivers = [{"name": "Official-rate call (scaled)", "value": official_pred["p_weaker"],
                "push": round(z, 3)}]
    if len(rates) >= 2:
        mom = 0.25 if rates[-1] > rates[-2] else -0.25 if rates[-1] < rates[-2] else 0.0
        drivers.append({"name": "Parallel market's last move", "value": round(rates[-1] / rates[-2] - 1, 5),
                        "push": mom})
        z += mom
    nz = news_overlay(sent)
    if sent[1]:
        drivers.append({"name": f"News sentiment ({sent[1]} headlines)", "value": round(sent[0], 3),
                        "push": round(nz, 3)})
        z += nz
    p = _sig(z)
    rets = [math.log(rates[k] / rates[k - 1]) for k in range(1, len(rates))][-20:]
    off_vol = abs(official_pred["high"] / official_pred["mid"] - 1) / 1.645
    if len(rets) < 10:
        rets = [off_vol * 2, -off_vol * 2]
    low, mid, high = _range(rates[-1], p, rets, 1.0)
    drivers.sort(key=lambda d: -abs(d["push"]))
    return {"base_date": dates[-1], "base_rate": rates[-1], "target_date": target.isoformat(),
            "p_weaker": round(p, 4), "low": low, "mid": mid, "high": high, "drivers": drivers,
            "notes": official_pred.get("notes", []),
            "method": f"heuristic until {MIN_PARALLEL_HISTORY} days of parallel history"}


def _phi(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def outlook(pred, rets, days_ahead):
    """Projected path over the next few dates (`days_ahead`, first = pred's target).

    Day 1 is the prediction itself. After that the path follows the recent average daily
    move at half strength (trends fade), and the band widens with the square root of the
    horizon. Each day also gets a P(weaker than the last known rate)."""
    rate = pred["base_rate"]
    # Day-1 band already reflects this market's volatility (and holiday/event widening).
    vol = max(math.log(pred["high"] / pred["mid"]) / 1.645, 0.0005)
    trend = 0.5 * statistics.fmean(rets) if rets else 0.0
    cum = math.log(pred["mid"] / rate)
    out = []
    for k, d in enumerate(days_ahead, 1):
        if k == 1:
            out.append({"date": d, "mid": pred["mid"], "low": pred["low"], "high": pred["high"],
                        "p_weaker": pred["p_weaker"]})
            continue
        cum += trend
        sig = vol * math.sqrt(k)
        p = _phi(cum / sig)
        out.append({"date": d, "mid": round(rate * math.exp(cum), 2),
                    "low": round(rate * math.exp(cum - 1.645 * sig), 2),
                    "high": round(rate * math.exp(cum + 1.645 * sig), 2),
                    "p_weaker": round(p, 4)})
    return out


def trend_summary(dates, rates):
    """Recent realised trend of a series, for the 'trend' line on the dashboard."""
    def chg(n):
        return rates[-1] / rates[-1 - n] - 1 if len(rates) > n else None
    c5, c20 = chg(5), chg(20)
    ref = c5 if c5 is not None else chg(1)
    if ref is None:
        label = "Not enough history yet"
    elif abs(ref) < 0.002:
        label = "Sideways"
    elif ref > 0:
        label = "Rising (naira weakening)"
    else:
        label = "Falling (naira strengthening)"
    return {"chg1": chg(1), "chg5": c5, "chg20": c20, "label": label}
