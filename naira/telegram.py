"""Daily Telegram digest. Needs TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID
(env vars, or lines in ~/.naira-watch.env). Missing credentials = print only."""
import html
import os
from pathlib import Path

from . import http

ENV_FILE = Path.home() / ".naira-watch.env"


def _creds():
    vals = {}
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text().splitlines():
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                vals[k.strip()] = v.strip()
    tok = os.environ.get("TELEGRAM_BOT_TOKEN") or vals.get("TELEGRAM_BOT_TOKEN")
    chat = os.environ.get("TELEGRAM_CHAT_ID") or vals.get("TELEGRAM_CHAT_ID")
    return tok, chat


def _call(p):
    if p is None:
        return ["  no data today"]
    pw = p["p_weaker"]
    arrow, word, conf = ("🔺", "weaker", pw) if pw >= 0.5 else ("🔻", "stronger", 1 - pw)
    lines = [f"  {arrow} Naira <b>{word}</b> for {p['target_date']} ({conf:.0%} likely)",
             f"  Range ₦{p['low']:,.2f} – ₦{p['high']:,.2f} (mid ₦{p['mid']:,.2f})"]
    top = [d for d in p["drivers"] if abs(d["push"]) >= 0.05][:3]
    if top:
        lines.append("  Why: " + "; ".join(
            f"{html.escape(d['name'], quote=False)} ({'→ weaker' if d['push'] > 0 else '→ stronger'})" for d in top))
    return lines


def digest(data):
    fc = data["forecast"]
    off, par = fc["official"], fc["parallel"]
    out = [f"<b>💵 Dollar → Naira watch</b> · {data['generated']}", ""]
    tm = fc.get("tomorrow") or {}
    if tm.get("official") or tm.get("parallel"):
        out.append(f"<b>📅 Tomorrow ({tm['date']})</b>")
        for key, label in (("official", "CBN official"), ("parallel", "Parallel")):
            t, p = tm.get(key), fc.get(key)
            if not t or not p:
                continue
            w = t["p_weaker"] >= 0.5
            when = "" if t["date"] == tm["date"] else f" (next fixing {t['date']})"
            out.append(f"  {label}{when}: <b>₦{t['mid']:,.2f}</b> {'🔺 weaker' if w else '🔻 stronger'}"
                       f" {max(t['p_weaker'], 1 - t['p_weaker']):.0%} · ₦{t['low']:,.0f}–₦{t['high']:,.0f}")
        ends = [(lbl, fc[k]["outlook"][-1]) for k, lbl in (("official", "official"), ("parallel", "parallel"))
                if fc.get(k) and fc[k].get("outlook")]
        if ends:
            out.append("  Trend outlook: " + "; ".join(
                f"{lbl} ~₦{o['mid']:,.0f} by {o['date']}" for lbl, o in ends))
        out.append("")
    out.append(f"<b>CBN official</b>: ₦{off['base_rate']:,.2f} ({off['base_date']})")
    out += _call(off)
    out.append("")
    if par:
        out.append(f"<b>Parallel (P2P/street)</b>: ₦{par['base_rate']:,.2f} ({par['base_date']})")
        out += _call(par)
        if fc.get("premium") is not None:
            out.append(f"  Premium over official: {fc['premium']:.1%}")
    else:
        out.append("<b>Parallel</b>: no quote collected today")
    upcoming = [e for e in data["calendar"] if e["kind"] in ("holiday", "event")][:4]
    if upcoming:
        out += ["", "<b>Coming up</b>"] + [
            f"  {e['date']} · {e['region']} · {html.escape(e['title'], quote=False)}" for e in upcoming]
    movers = [n for n in data["news"] if n["score"] != 0 and n["category"] != "Other"][:4]
    if movers:
        out += ["", "<b>Headlines moving it</b>"]
        for n in movers:
            tag = "🟢" if n["score"] > 0 else "🔴"
            out.append(f"  {tag} <a href=\"{html.escape(n['link'])}\">{html.escape(n['title'][:110], quote=False)}</a>"
                       f" — {html.escape(n['source'], quote=False)}")
    st = data["track_stats"]["official"]
    bt = fc["backtest"]
    if st["n"]:
        out += ["", f"Track record (official, last {st['n']}): {st['hit']:.0%} direction, "
                    f"{st['in_range']:.0%} inside range"]
    if bt.get("model") is not None:
        out.append(f"Last {bt['days']} days: trend {bt['momentum']:.0%} · reversal {bt['reversal']:.0%}"
                   f" · model {bt['logistic']:.0%} → using <b>{bt['best']}</b>")
    url = os.environ.get("DASHBOARD_URL")
    if url:
        out += ["", f"📊 <a href=\"{html.escape(url)}\">Open dashboard</a>"]
    out += ["", "<i>Probabilities, not promises. Not financial advice.</i>"]
    return "\n".join(out)


def send(text):
    tok, chat = _creds()
    if not tok or not chat:
        print("[telegram] no credentials; digest follows\n" + text)
        return False
    for i in range(0, len(text), 3900):
        http.get_json(f"https://api.telegram.org/bot{tok}/sendMessage",
                      data={"chat_id": chat, "text": text[i:i + 3900], "parse_mode": "HTML",
                            "disable_web_page_preview": True})
    return True
