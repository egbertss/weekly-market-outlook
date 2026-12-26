"""One section per share, calculated by Pricedesk (https://github.com/egbertss/pricedesk).

Give tickers and this module finds the Pricedesk folder, lets it read each share, and compares
now with a week ago. Never raises for one bad ticker: that share is reported as skipped.
"""
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent if "__file__" in globals() else Path.cwd()
MISSING = ("Pricedesk was not found, so the note has no share pages. Put it next to this folder with:\n"
           "    git clone https://github.com/egbertss/pricedesk.git ../pricedesk\n"
           "or write its path in config.toml, under [stocks], as pricedesk = \"...\"")
DEMO_TICKERS = ["ALPHA.AS", "FOX.AS", "DELTA.MI"]


def split(text):
    """'pltr, msft nvda' becomes ['PLTR', 'MSFT', 'NVDA']. Doubles are dropped."""
    parts = text if isinstance(text, (list, tuple)) else re.split(r"[\s,;]+", text or "")
    return list(dict.fromkeys(str(t).strip().upper() for t in parts if str(t).strip()))


def find(setting=""):
    """The Pricedesk folder: the setting, the PRICEDESK variable, then the usual places."""
    chosen = setting or os.environ.get("PRICEDESK", "")
    if chosen:
        places = [Path(chosen).expanduser()]
    else:
        places = [HERE.parent / "pricedesk", HERE / "pricedesk", HERE.parent / "pricedesk-github",
                  Path.home() / "Projects" / "pricedesk", Path.home() / "Projects" / "pricedesk-github"]
    for p in places:
        if (p / "tape" / "engine.py").exists() and (p / "strategy.toml").exists():
            return p.resolve()
    return None


class Recent:
    """The SEC filings of Pricedesk without the insider reports, because each report is a separate download.
    With insiders=True the reports of the last 100 days are read. Other filings come in one download."""

    def __init__(self, filings, insiders=False, say=print):
        self.filings, self.insiders, self.say, self.left = filings, insiders, say, 0

    def number(self, ticker):
        return self.filings.number(ticker)

    def recent(self, cik, days=365):
        first = str(date.today() - timedelta(100))
        rows = [x for x in self.filings.recent(cik, days) if x["form"] != "4" or (self.insiders and x["filed"] >= first)]
        self.left = sum(x["form"] == "4" for x in rows)
        return rows

    def form4(self, cik, x):
        self.left -= 1
        if self.left and self.left % 10 == 0:
            self.say(f"    {self.left} insider reports left")
        return self.filings.form4(cik, x)


class Desk:
    """Pricedesk, loaded from its own folder, with its settings, cache and SEC address."""

    def __init__(self, folder, contact="", demo=False, with_insiders=False):
        if str(folder) not in sys.path:
            sys.path.append(str(folder))
        from desk import config
        from tape import engine, funds, insiders, mood, signals
        from tape.source import Source, clean
        self.engine, self.owners, self.mood, self.signals, self.clean = engine, funds.owners, mood, signals, clean
        self.cfg, self.demo, self.with_insiders = config.load(local=not demo), demo, with_insiders
        found = re.search(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+", contact or "")
        self.contact = self.cfg["funds"]["contact"] or (found.group(0) if found else "")
        if demo:
            from tape.demo import DemoFilings, DemoSec, DemoSource
            self.source, self.sec, self.filings = DemoSource(), DemoSec(), Recent(DemoFilings(), with_insiders)
            self.cfg = {**self.cfg, "funds": {**self.cfg["funds"], "list": [x for x in self.cfg["funds"]["list"] if x[2] in ("berkshire", "citadel")]}}
        else:
            self.source, self.sec = Source(self.cfg["data"]["cache_hours"]), funds.Sec(self.contact)
            self.filings = Recent(insiders.Filings(self.sec), with_insiders)

    def market(self):
        """Mood of the market and the sectors, with the week added."""
        m = self.mood.read(self.source)
        for x in m["sectors"]:
            x["week"] = since(self.clean(self.source.bars(x["ticker"]))["Adj Close"], 7)
        return m

    def share(self, ticker, with_funds=False, with_dcf=False, say=print):
        say(f"  {ticker}")
        a = self.engine.look(self.source, ticker, self.cfg, filings=self.filings, progress=lambda x: say("  " + x))
        a["insider_link"] = insider_link(ticker)
        if a["insiders"] and not self.with_insiders:      # not read, so say nothing about buying or selling
            quiet = f"{a['insiders']['label']}. {a['insiders']['text']}"
            a["verdict"] = [x for x in a["verdict"] if x != quiet]
            a["insiders"]["trades"] = []
            a["notes"] = [x for x in a["notes"] if not x.startswith("Insider trades come from Yahoo")]
        a["perf"] = {k: since(a["bars"]["Adj Close"], v) for k, v in (("week", 7), ("month", "month"), ("ytd", "ytd"))}
        a["news_of_week"] = changes(a, self.signals)
        # the note says how Pricedesk sees the share, not how large your position should be
        a["verdict"] = [x for x in a["verdict"] if "price.py" not in x]
        a["owners"], a["dcf"] = None, None
        if with_funds:
            rows, failed = self.owners(self.sec, a["name"], self.cfg, lambda x: None)
            a["owners"] = rows
            a["notes"] += failed
        if with_dcf:
            a["dcf"] = self.value(ticker, a)
        return a

    def value(self, ticker, a):
        try:
            from desk import engine as deep
            v = deep.analyse(self.source, ticker, self.cfg, None)
        except Exception as e:  # an extra, so the share page stays
            a["notes"].append(f"No DCF ({type(e).__name__}: {e}).")
            return None
        scen = v["scenarios"] or {}
        good = lambda x: x is not None and x == x
        if not good(v["fair"]):
            a["notes"].append("The accounts do not allow a fair value.")
            return None
        return dict(fair=v["fair"], upside=v["metrics"]["upside"], wacc=v["wacc"] if good(v["wacc"]) else None,
                    methods={k: v["methods"][k] for k in v["used"]}, bear=scen.get("bear"), base=scen.get("base"), bull=scen.get("bull"))


def insider_link(ticker):
    """The SEC's own list of insider reports. None for shares listed outside the US."""
    if not re.fullmatch(r"[A-Z]+(-[A-Z])?", ticker):
        return None
    return f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={ticker}&type=4&owner=include&count=40"


def since(s, back):
    """Return since the last close on or before the comparison date, as in the market table."""
    s = s.dropna()
    end = s.index[-1]
    then = end - pd.DateOffset(months=1) if back == "month" else pd.Timestamp(end.year - 1, 12, 31) if back == "ytd" else end - pd.Timedelta(days=back)
    old = s[s.index <= then]
    return float(s.iloc[-1] / old.iloc[-1] - 1) if len(old) else np.nan


def changes(a, signals):
    """What is different from a week ago, in sentences. Empty when nothing happened."""
    d, out = a["bars"], []
    end = d.index[-1]
    cut = end - pd.Timedelta(days=7)
    old = d[d.index <= cut]
    before = signals.trend(old, a["bench"])
    a["trend_before"] = before
    now = a["trend"]
    if before["score"] is not None:
        if before["label"] != now["label"]:
            out.append(f"Trend went from {before['label'].lower()} ({before['score']} of {len(before['checks'])}) to {now['label'].lower()} ({now['score']} of {len(now['checks'])}).")
        c, m = d["Close"], d["Close"].rolling(200).mean()
        was, is_ = c[c.index <= cut].iloc[-1] > m[m.index <= cut].iloc[-1], c.iloc[-1] > m.iloc[-1]
        if was != is_:
            out.append(f"The price moved {'above' if is_ else 'below'} its 200-day average.")
    for r in (a["big"]["rows"] if a["big"] else []):
        if pd.Timestamp(r["date"]) > cut:
            why = "; ".join(r["why"]) or "no reason found"
            out.append(f"Unusual move of {r['move']:+.1%} on {r['date']:%d %b}: {why}.")
    for x in signals.today(d, within=5):
        if pd.Timestamp(x["date"]) > cut:
            past = f" After {x['count']} earlier cases the next month was {x['after']:+.1%} on average, against {x['usual']:+.1%} for any month." if x["count"] >= 5 else ""
            out.append(f"{x['name'].split(':')[0]} on {x['date']:%d %b}.{past}")
    if a["insiders"]:
        first = str((cut + pd.Timedelta(days=1)).date())
        fresh = [r for r in a["insiders"]["trades"] if r["filed"] >= first and not r["tax"]]
        buys, sells = [r for r in fresh if r["buy"]], [r for r in fresh if not r["buy"]]
        for rows, word in ((buys, "bought"), (sells, "sold")):
            if rows:
                people = sorted({r["who"] for r in rows})
                who = " and ".join(people) if len(people) < 3 else f"{len(people)} insiders"
                plan = ", all under plans made earlier" if word == "sold" and all(r["planned"] for r in rows) else ""
                out.append(f"New insider report: {who} {word} shares worth {sum(r['value'] for r in rows) / 1e6:,.2f}m{plan}.")
        for o in a["insiders"]["other"]:
            if o["date"] >= first:
                out.append(f"SEC filing: {o['what'].lower()} ({o['form']}, {o['date']}).")
    if a["next_report"] and (date.fromisoformat(a["next_report"]) - date.today()).days <= 14:
        out.append(f"Earnings report expected around {a['next_report']}.")
    return out


def read(tickers, folder, contact="", demo=False, with_funds=False, with_dcf=False, with_insiders=False, say=print):
    """dict(shares, skipped, mood). shares keeps the order of the tickers."""
    desk = Desk(folder, contact, demo, with_insiders)
    shares, skipped, mood = [], [], None
    try:
        mood = desk.market()
    except Exception as e:
        skipped.append(f"Mood of the market: {type(e).__name__}")

    def one(t):
        start = time.time()
        try:
            a = desk.share(t, with_funds, with_dcf, say)
            say(f"  {t} ready, {time.time() - start:.0f} seconds")
            return a
        except Exception as e:
            return str(e) if type(e).__name__ == "DataError" else f"{t}: {type(e).__name__}: {e}"

    # The first share alone, because it also stores what the others need (index, exchange rate). Then three at a time.
    got = [one(t) for t in tickers[:1]]
    if len(tickers) > 1:
        with ThreadPoolExecutor(3) as pool:
            got += pool.map(one, tickers[1:])
    for x in got:
        (skipped if isinstance(x, str) else shares).append(x)
    return dict(shares=shares, skipped=skipped, mood=mood)


def takeaway(shares, market=None):
    """One paragraph for the top of the note."""
    known = [a for a in shares if a["perf"]["week"] == a["perf"]["week"]]
    if not known:
        return ""
    rank = sorted(known, key=lambda a: -a["perf"]["week"])
    show = lambda a: f"{a['ticker']} ({a['perf']['week']:+.1%})"
    if len(rank) == 1:
        text = f"{rank[0]['ticker']} {'rose' if rank[0]['perf']['week'] >= 0 else 'fell'} {abs(rank[0]['perf']['week']):.1%} over the week"
        text += f", against {market:+.1%} for the S&P 500." if market is not None and market == market else "."
    else:
        text = f"{show(rank[0])} was the strongest of your {len(rank)} shares this week and {show(rank[-1])} the weakest."
        if market is not None and market == market:
            better = sum(a["perf"]["week"] > market for a in rank)
            text += f" {'None' if not better else 'All' if better == len(rank) else better} of them beat the S&P 500 ({market:+.1%})."
    ups = [a["ticker"] for a in shares if a["trend"]["label"] == "Uptrend"]
    text += f" In an uptrend: {', '.join(ups)}." if ups else " None is in an uptrend."
    soon = [f"{a['ticker']} ({a['next_report']})" for a in shares if a["next_report"] and (date.fromisoformat(a["next_report"]) - date.today()).days <= 14]
    if soon:
        text += f" Earnings within two weeks: {', '.join(soon)}."
    return text


def saved_contact(folder):
    """The address given to Pricedesk with: python price.py email. Empty if there is none."""
    if str(folder) not in sys.path:
        sys.path.append(str(folder))
    try:
        from desk import config
        return config.load()["funds"]["contact"]
    except (ImportError, SystemExit):
        return ""
