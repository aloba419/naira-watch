import datetime as dt
import math
import random
import unittest

from naira import calendar as cal
from naira import db, model, telegram, dashboard
from naira.sources import cbn, fred, news, parallel

RSS = """<?xml version="1.0"?><rss><channel>
<item><title>Naira weakens to N1,455 at parallel market - Arise News</title>
<link>https://x.test/1</link><pubDate>Wed, 25 Nov 2026 09:00:00 GMT</pubDate>
<source url="https://arise.tv">Arise News</source></item>
<item><title>Nigeria's external reserves rise to $45bn - Punch</title>
<link>https://x.test/2</link><pubDate>Wed, 25 Nov 2026 10:00:00 GMT</pubDate>
<source url="https://punch.ng">Punch</source></item>
<item><title>Dangote shares to list</title><link>https://x.test/3</link>
<pubDate>Wed, 25 Nov 2026 10:00:00 GMT</pubDate></item>
</channel></rss>"""


class Sources(unittest.TestCase):
    def test_cbn_parses_usd_only(self):
        rows = cbn.parse_usd([
            {"currency": "US DOLLAR", "ratedate": "2026-11-25", "buyingrate": "1391.2",
             "centralrate": "1391.7", "sellingrate": "1392.2"},
            {"currency": "CFA", "ratedate": "2026-11-25", "buyingrate": "2", "centralrate": "2",
             "sellingrate": "2"},
            {"currency": "US DOLLAR", "ratedate": "2026-11-24", "centralrate": "bad"}])
        self.assertEqual([(r["date"], r["rate"]) for r in rows], [("2026-11-25", 1391.7)])

    def test_fred_skips_missing(self):
        self.assertEqual(fred.parse_csv("observation_date,X\n2026-11-01,.\n2026-11-02,4.9\n"),
                         [("2026-11-02", 4.9)])

    def test_rss_parse_classify_score(self):
        items = news.parse_rss(RSS, "test")
        self.assertEqual(len(items), 3)
        a, b, c = items
        self.assertEqual(a["title"], "Naira weakens to N1,455 at parallel market")
        self.assertEqual(a["source"], "Arise News")
        self.assertEqual(a["category"], "FX market")
        self.assertLess(a["score"], 0)
        self.assertEqual(b["category"], "Reserves")
        self.assertGreater(b["score"], 0)
        self.assertEqual(c["category"], "Other")
        self.assertEqual(news.parse_rss(RSS, "t", keep_relevant_only=True)[-1]["category"], "Reserves")

    def test_sentiment_examples(self):
        self.assertGreater(news.score("Naira appreciates to N1,392/$1 as CBN injects liquidity"), 0)
        self.assertLess(news.score("Oil prices slump as OPEC output rises"), 0)
        self.assertLess(news.score("Dollar strengthens after hot US jobs data"), 0)
        self.assertEqual(news.score("CBN governor speaks at summit"), 0)

    def test_headline_quotes_need_parallel_words(self):
        q = parallel.quotes_from_headlines([
            {"date": "2026-11-25", "title": "Naira weakens to ₦1,455 at parallel market"},
            {"date": "2026-11-25", "title": "Naira closes at N1,392 at official window"},
            {"date": "2026-11-25", "title": "Black market rate hits N12 for something"}])
        self.assertEqual(q, {"2026-11-25": [1455.0]})

    def test_headline_quotes_pick_the_parallel_clause(self):
        titles = [
            "Naira - Dollar Rate (November 24, 2026) : Naira Rises to N1,393/$ at NAFEM, Falls to N1,446 in Parallel Market",
            "Naira Trades N1,394/$1 at Official Market, N1,440/$1 at Parallel Market",
            "Dollar to Naira Exchange Rate Today, November 25, 2026: Black Market Sells at ₦1,460, Official Rate ₦1,394",
            "Naira weakens to N1,394/$ at the official window as the street rate eases to N1,445. What moved it",
            "Naira seen strengthening to N1,360 as CBN lifts parallel dollar market supply",
        ]
        q = parallel.quotes_from_headlines([{"date": "d", "title": t} for t in titles])
        self.assertEqual(q, {"d": [1446.0, 1440.0, 1460.0, 1445.0]})


class Store(unittest.TestCase):
    def setUp(self):
        self.con = db.connect(":memory:")

    def test_parallel_prefers_exchanges(self):
        db.upsert_rates(self.con, [
            {"date": "2026-11-25", "market": "parallel", "source": "news", "rate": 1500},
            {"date": "2026-11-25", "market": "parallel", "source": "binance_p2p", "rate": 1460},
            {"date": "2026-11-25", "market": "parallel", "source": "quidax", "rate": 1470},
            {"date": "2026-11-24", "market": "parallel", "source": "news", "rate": 1450}])
        self.assertEqual(db.series(self.con, "parallel"), [("2026-11-24", 1450), ("2026-11-25", 1465)])

    def test_settle_scores_direction_and_range(self):
        db.save_prediction(self.con, {"target_date": "2026-11-26", "market": "official",
                                      "made_on": "2026-11-26", "base_date": "2026-11-25",
                                      "base_rate": 1390, "p_weaker": 0.7, "low": 1380, "mid": 1392,
                                      "high": 1400, "drivers": []})
        db.upsert_rates(self.con, [{"date": "2026-11-26", "market": "official", "source": "cbn", "rate": 1385}])
        self.assertEqual(db.settle(self.con), 1)
        r = self.con.execute("SELECT hit, in_range FROM predictions").fetchone()
        self.assertEqual((r["hit"], r["in_range"]), (0, 1))


class Calendar(unittest.TestCase):
    def test_business_days_skip_weekend_and_holiday(self):
        self.assertEqual(cal.next_business_day(dt.date(2026, 11, 27)), dt.date(2026, 11, 30))
        self.assertEqual(cal.next_business_day(dt.date(2026, 12, 24)), dt.date(2026, 12, 29))

    def test_first_friday_and_flags(self):
        self.assertEqual(cal.first_friday(2026, 12), dt.date(2026, 12, 4))
        f = cal.flags_for(dt.date(2026, 12, 9), dt.date(2026, 12, 8))
        self.assertEqual(f["event_near"], 1.0)
        self.assertIn("FOMC rate decision", f["notes"])


def synthetic(n=400, seed=1):
    """Rate series where a rising dollar index predicts naira weakness next day."""
    rnd = random.Random(seed)
    d0 = dt.date(2024, 3, 1)
    dates, rates, dxy = [], [], []
    r, x = 1500.0, 100.0
    day = d0
    for _ in range(n):
        while not cal.is_business_day(day):
            day += dt.timedelta(days=1)
        dates.append(day.isoformat())
        dx = rnd.gauss(0, 0.4)
        x += dx
        dxy.append((day.isoformat(), x))
        rates.append(r)
        r *= math.exp(0.004 * (1 if dx > 0 else -1) + rnd.gauss(0, 0.001))
        day += dt.timedelta(days=1)
    macro = {"dxy": model.Aligned(dxy), "brent": model.Aligned([]), "us10y": model.Aligned([])}
    return dates, rates, macro


class Model(unittest.TestCase):
    def test_learns_signal_and_backtests(self):
        dates, rates, macro = synthetic()
        X, y, _ = model.build_dataset(dates, rates, macro, start="2024-01-01")
        bt = model.backtest(X, y, test=100)
        self.assertGreater(bt["model"], 0.6)

    def test_predict_shape_and_range(self):
        dates, rates, macro = synthetic(250)
        X, y, _ = model.build_dataset(dates, rates, macro, start="2024-01-01")
        m = model.Logistic().fit(X, y, iters=200)
        target = cal.next_business_day(dt.date.fromisoformat(dates[-1]))
        p = model.predict(dates, rates, macro, target, sent=(0.5, 10), premium=0.06, model=m)
        self.assertTrue(0 < p["p_weaker"] < 1)
        self.assertLess(p["low"], p["mid"])
        self.assertLess(p["mid"], p["high"])
        names = [d["name"] for d in p["drivers"]]
        self.assertIn("Parallel premium over official", names)
        par = model.predict_parallel(dates[-5:], rates[-5:], p, target + dt.timedelta(days=1), (0.0, 0))
        self.assertIn("heuristic", par["method"])
        self.assertLess(par["low"], par["high"])

    def test_positive_news_lowers_weaker_probability(self):
        self.assertLess(model.news_overlay((0.8, 10)), 0)
        self.assertGreater(model.news_overlay((-0.8, 10)), 0)


class Outputs(unittest.TestCase):
    def test_digest_and_dashboard(self):
        import tempfile, pathlib
        p = {"base_date": "2026-11-25", "base_rate": 1391.7, "target_date": "2026-11-26",
             "p_weaker": 0.62, "low": 1385.0, "mid": 1393.0, "high": 1401.0, "method": "x",
             "drivers": [{"name": "US dollar index <5d>", "value": 0.01, "push": 0.3}], "notes": []}
        data = {"generated": "now", "official": [["2026-11-25", 1391.7]], "parallel": [],
                "parallel_quotes": [], "macro": {}, "macro_labels": {},
                "forecast": {"official": p, "parallel": None, "premium": None,
                             "sentiment": (0.0, 0), "backtest": {"model": 0.55, "logistic": 0.55, "momentum": 0.58,
                                                                 "reversal": 0.42, "best": "momentum",
                                                                 "always_weaker": 0.6, "days": 120}},
                "track": [], "track_stats": {"official": {"n": 0}, "parallel": {"n": 0}},
                "news": [{"title": "Naira </script> falls", "link": "https://x", "source": "S",
                          "category": "FX market", "score": -1.0, "date": "2026-11-25",
                          "published": "2026-11-25T10:00:00+01:00"}],
                "news_daily": [], "calendar": [], "sources": []}
        text = telegram.digest(data)
        self.assertIn("62% likely", text)
        self.assertIn("&lt;5d&gt;", text)
        self.assertIn("using <b>momentum</b>", text)
        with tempfile.TemporaryDirectory() as d:
            out = dashboard.write(data, pathlib.Path(d) / "i.html")
            html = out.read_text()
            self.assertNotIn("/*__DATA__*/null", html)
            self.assertNotIn("Naira </script>", html)


if __name__ == "__main__":
    unittest.main()


class Outlook(unittest.TestCase):
    def test_band_widens_and_direction_matches_path(self):
        pred = {"base_rate": 1400.0, "mid": 1399.0, "low": 1390.0, "high": 1408.0, "p_weaker": 0.45}
        rets = [0.002] * 20  # strong up-trend
        out = model.outlook(pred, rets, ["d1", "d2", "d3", "d4"])
        widths = [o["high"] - o["low"] for o in out]
        self.assertEqual(widths, sorted(widths))
        for o in out[1:]:
            self.assertEqual(o["p_weaker"] >= 0.5, o["mid"] > pred["base_rate"])

    def test_trend_summary(self):
        self.assertTrue(model.trend_summary([], [100, 100, 100, 100, 100, 103])["label"].startswith("Rising"))
        self.assertEqual(model.trend_summary([], [100])["label"], "Not enough history yet")


class Bybit(unittest.TestCase):
    def test_parse(self):
        d = {"ret_code": 0, "result": {"items": [{"price": "1450", "lastQuantity": "100"},
                                                  {"price": "1460", "lastQuantity": "50"},
                                                  {"price": "1455", "lastQuantity": "0"}]}}
        self.assertEqual(parallel.parse_bybit(d), (1455.0, 150.0))

    def test_error_and_empty(self):
        with self.assertRaises(RuntimeError):
            parallel.parse_bybit({"ret_code": 10001, "ret_msg": "bad"})
        with self.assertRaises(RuntimeError):
            parallel.parse_bybit({"ret_code": 0, "result": {"items": []}})


class DigestOnce(unittest.TestCase):
    def test_due_once_after_nine(self):
        import run, tempfile, pathlib
        with tempfile.TemporaryDirectory() as d:
            run.LAST_DIGEST = pathlib.Path(d) / "last_digest"
            tz = dt.timezone(dt.timedelta(hours=1))
            self.assertFalse(run.digest_due(dt.datetime(2026, 11, 30, 8, 23, tzinfo=tz)))
            self.assertTrue(run.digest_due(dt.datetime(2026, 11, 30, 9, 23, tzinfo=tz)))
            run.LAST_DIGEST.write_text("2026-11-30\n")
            self.assertFalse(run.digest_due(dt.datetime(2026, 11, 30, 14, 23, tzinfo=tz)))
            self.assertTrue(run.digest_due(dt.datetime(2026, 12, 1, 9, 23, tzinfo=tz)))
