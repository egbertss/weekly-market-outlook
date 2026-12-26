"""Weekly market outlook generator.

Pulls FRED and Yahoo Finance data, writes a one-file HTML client note
(optionally a PDF). Settings live in config.toml.

Usage:
    python outlook.py                     # live data, asks for tickers
    python outlook.py PLTR,MSFT,NVDA      # with a page per share, calculated by Pricedesk
    python outlook.py PLTR --funds --dcf  # also which funds own it, and a fair value
    python outlook.py PLTR --full         # also trades of the US Congress and the large funds, slower
    python outlook.py --pdf               # also export PDF (needs playwright)
    python outlook.py --demo              # synthetic data, for testing only
"""
import argparse, io, base64, sys, warnings
from pathlib import Path

warnings.filterwarnings("ignore", message="urllib3 v2 only supports OpenSSL")   # harmless on the Python that ships with macOS
try:
    import tomllib
except ModuleNotFoundError:                 # Python 3.9 and 3.10
    import tomli as tomllib

ap = argparse.ArgumentParser(description="Weekly market outlook")
ap.add_argument("tickers", nargs="*", help="Yahoo tickers, e.g. PLTR,MSFT or ASML.AS. Each one gets a page from Pricedesk")
ap.add_argument("--config", default="config.toml")
ap.add_argument("--out", default="reports")
ap.add_argument("--pdf", action="store_true")
ap.add_argument("--send", action="store_true", help="email/Telegram the note (settings from env vars)")
ap.add_argument("--demo", action="store_true", help="synthetic data, NOT for clients")
ap.add_argument("--funds", action="store_true", help="per share: which well-known funds own it (slow the first time)")
ap.add_argument("--full", action="store_true", help="also trades of the US Congress and the holdings of large funds (slower)")
ap.add_argument("--insiders", action="store_true", help="per share: read the insider reports of the last 100 days (slow, one download per report)")
ap.add_argument("--dcf", action="store_true", help="per share: fair value from the DCF and peers")
ap.add_argument("--no-open", action="store_true", help="do not open the note in the browser")
ARGS = ap.parse_args()

_cfg = tomllib.loads(Path(ARGS.config).read_text(encoding="utf-8"))
CLIENT_NAME = _cfg["note"]["client_name"]
ADVISER = _cfg["note"]["adviser"]
FIRM = _cfg["note"]["firm"]
NOTE_DATE = _cfg["note"].get("note_date") or None
OUR_VIEW = _cfg.get("view", {}).get("our_view", [])
NEXT_WEEK = _cfg.get("view", {}).get("next_week", [])
EQUITIES = _cfg["equities"]
OTHER = _cfg["other"]
WORLD = _cfg["note"]["world_benchmark"]
EV = _cfg.get("events", {})
import os as _os
import net as _net
import stocks as _st
LIMIT = EV.get("limit", 60)         # seconds a part may take before the note goes on without it
_stk = _cfg.get("stocks", {})
TICKERS = _st.split(ARGS.tickers and ",".join(ARGS.tickers)) or _st.split(_stk.get("tickers", []))
if ARGS.demo:
    if TICKERS and set(TICKERS) - set(_st.DEMO_TICKERS):
        print("The demo uses invented companies, so your tickers are ignored.")
    TICKERS = _st.DEMO_TICKERS
elif not TICKERS and len(sys.argv) == 1 and sys.stdin and sys.stdin.isatty():
    TICKERS = _st.split(input("Tickers for the share pages, e.g. PLTR,MSFT (Enter for none): "))
if _os.environ.get("SEC_CONTACT"):
    EV["sec_user_agent"] = _os.environ["SEC_CONTACT"]

_begin = __import__("time").time()

# ---- data ----
# 1. Imports, helpers and data download
from datetime import date
import numpy as np
import pandas as pd
import requests
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates as mdates

def warn(msg):
    print(f"[warn] {msg}", file=sys.stderr)

import time as _time
_clock = [_time.time(), ""]
def step(name):
    """Says what is being read, and how long the step before took."""
    now = _time.time()
    if _clock[1]:
        print(f"    {_clock[1]}: {now - _clock[0]:.0f} seconds")
    _clock[:] = [now, name]
    if name:
        print(f"Reading {name}...", flush=True)

FRED_IDS = {"DGS3MO": "3M", "DGS2": "2Y", "DGS5": "5Y", "DGS10": "10Y", "DGS30": "30Y",
            "BAMLC0A0CM": "IG OAS", "BAMLH0A0HYM2": "HY OAS",
            "DFF": "Fed funds", "T10YIE": "10Y breakeven", "VIXCLS": "VIX"}

def fetch_fred(ids, start):
    """Each FRED series as its own Series (values in percent), via the public CSV endpoint."""
    out = {}
    def one(sid):
        try:
            r = requests.get("https://fred.stlouisfed.org/graph/fredgraph.csv",
                             params={"id": sid, "cosd": start}, timeout=20)
            r.raise_for_status()
            df = pd.read_csv(io.StringIO(r.text))
            s = pd.Series(pd.to_numeric(df.iloc[:, 1], errors="coerce").values,
                          index=pd.to_datetime(df.iloc[:, 0])).dropna()
            if len(s):
                out[sid] = s
        except Exception as e:
            warn(f"FRED {sid} failed: {e}")
    jobs = [_net.Later(f"FRED {sid}", lambda sid=sid: one(sid), None) for sid in ids]
    for j in jobs:
        j.done.wait(max(0.0, j.start + 30 - _time.time()))
    return dict(out)

def fetch_prices(tickers, start):
    """Daily closes, one column per label."""
    import yfinance as yf
    raw = yf.download(list(tickers.values()), start=start, auto_adjust=True, progress=False)["Close"]
    if isinstance(raw, pd.Series):
        raw = raw.to_frame(list(tickers.values())[0])
    inv = {v: k for k, v in tickers.items()}
    raw = raw.rename(columns=inv).ffill()
    raw = raw[[k for k in tickers if k in raw.columns]]
    return raw.dropna(how="all")

def at(s, d):
    """Last value on or before date d."""
    s = s.dropna()
    s = s[s.index <= pd.Timestamp(d)]
    return float(s.iloc[-1]) if len(s) else np.nan

START = (pd.Timestamp.today().normalize() - pd.DateOffset(years=1, months=2)).strftime("%Y-%m-%d")
ALL_TICKERS = {**EQUITIES, **OTHER}
step("market prices and rates")
if ARGS.demo:
    from demo import make_demo
    prices, fred = make_demo(ALL_TICKERS, FRED_IDS, START)
else:
    prices = fetch_prices({**ALL_TICKERS, "_VIX": "^VIX"}, START)
    _vix = prices.pop("_VIX").dropna() if "_VIX" in prices else pd.Series(dtype=float)
    if prices.empty:
        sys.exit("Yahoo Finance gave no prices. Check your internet connection, or wait ten minutes and try again.")
    fred = fetch_fred(FRED_IDS, START)
    if len(_vix):                   # a day newer than FRED, and the same number as in the mood of the market
        fred["VIXCLS"] = _vix
print("Prices:", prices.shape, "| latest", prices.index.max().date())
print("FRED series loaded:", sorted(fred))


# ---- numbers ----
# 2. Numbers: weekly, monthly and year-to-date changes
ASOF = pd.Timestamp(NOTE_DATE) if NOTE_DATE else prices.index.max().normalize()
D1W, D1M = ASOF - pd.Timedelta(days=7), ASOF - pd.DateOffset(months=1)
DYTD = pd.Timestamp(ASOF.year - 1, 12, 31)

def pct(s, d0):
    a, b = at(s, d0), at(s, ASOF)
    return (b / a - 1) * 100 if a and not np.isnan(a) and not np.isnan(b) else np.nan

perf = pd.DataFrame({
    "Last": {k: at(prices[k], ASOF) for k in prices.columns},
    "1W %": {k: pct(prices[k], D1W) for k in prices.columns},
    "1M %": {k: pct(prices[k], D1M) for k in prices.columns},
    "YTD %": {k: pct(prices[k], DYTD) for k in prices.columns},
})

def lvl(sid, d=None):
    return at(fred[sid], d or ASOF) if sid in fred else np.nan

def chg_bp(sid, d0):
    a, b = lvl(sid, d0), lvl(sid)
    return (b - a) * 100

rows = {}
for sid in ["DGS3MO", "DGS2", "DGS5", "DGS10", "DGS30"]:
    if sid in fred:
        rows[f"US Treasury {FRED_IDS[sid]}"] = (lvl(sid), chg_bp(sid, D1W), chg_bp(sid, D1M), chg_bp(sid, DYTD), "%")
if "DGS2" in fred and "DGS10" in fred:
    sl = lambda d: (lvl("DGS10", d) - lvl("DGS2", d)) * 100
    rows["Curve 2s10s (bp)"] = (sl(ASOF), sl(ASOF) - sl(D1W), sl(ASOF) - sl(D1M), sl(ASOF) - sl(DYTD), "bp")
for sid, name in [("BAMLC0A0CM", "US IG spread (bp)"), ("BAMLH0A0HYM2", "US HY spread (bp)")]:
    if sid in fred:
        rows[name] = (lvl(sid) * 100, chg_bp(sid, D1W), chg_bp(sid, D1M), chg_bp(sid, DYTD), "bp")
if "T10YIE" in fred:
    rows["10Y breakeven inflation"] = (lvl("T10YIE"), chg_bp("T10YIE", D1W), chg_bp("T10YIE", D1M), chg_bp("T10YIE", DYTD), "%")
if "VIXCLS" in fred:
    v = lambda d: lvl("VIXCLS", d)
    rows["VIX"] = (v(ASOF), v(ASOF) - v(D1W), v(ASOF) - v(D1M), v(ASOF) - v(DYTD), "pts")
rates = pd.DataFrame(rows, index=["Level", "1W chg", "1M chg", "YTD chg", "unit"]).T

fred_asof = max((s.index.max() for s in fred.values()), default=None)
print("Note date:", ASOF.date(), "| FRED data to:", fred_asof.date() if fred_asof is not None else "n/a")
print(perf.round(2))


# ---- commentary ----
# 3. Commentary: rule based, describes moves, does not explain causes
def move(name, x, unit="%", small=0.3):
    if np.isnan(x):
        return None
    if abs(x) < small:
        return f"{name} was little changed ({x:+.1f}{unit})"
    return f"{name} {'rose' if x > 0 else 'fell'} {abs(x):.1f}{unit}"

def cap(t):
    return t[:1].upper() + t[1:]

def join(items):
    items = [i for i in items if i]
    if not items:
        return ""
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]

def p1w(k):
    return perf.loc[k, "1W %"] if k in perf.index else np.nan

def percentile(sid, mult=1.0):
    s = fred[sid][fred[sid].index > ASOF - pd.DateOffset(years=1)]
    return float((s <= lvl(sid)).mean() * 100) if len(s) > 20 else np.nan

def band(p):
    return "near the tight end" if p <= 20 else "near the wide end" if p >= 80 else "in the middle of the range"

takeaways = []

# Equities
eq = [k for k in EQUITIES if k in perf.index and not np.isnan(p1w(k))]
if eq:
    parts = []
    if WORLD in eq:
        parts.append(move("The MSCI World (" + WORLD.split("(")[-1].rstrip(")") + ")", p1w(WORLD), "%", 0.3) + " over the week.")
    others = [k for k in eq if k != WORLD]
    if others:
        parts.append(cap(join([move(k, p1w(k)) for k in others])) + ".")
        best, worst = max(others, key=p1w), min(others, key=p1w)
        if best != worst:
            parts.append(f"{best} led and {worst} lagged.")
    ytd = perf.loc[WORLD, "YTD %"] if WORLD in perf.index else np.nan
    if not np.isnan(ytd):
        parts.append(f"The MSCI World is {ytd:+.1f}% year to date.")
    takeaways.append(("Equities", " ".join(parts)))

# Rates
if "DGS10" in fred:
    _c = chg_bp('DGS10', D1W)
    t = [f"The US 10-year Treasury yield was unchanged at {lvl('DGS10'):.2f}%." if abs(_c) < 0.5 else
         f"The US 10-year Treasury yield {'rose' if _c > 0 else 'fell'} {abs(_c):.0f}bp to {lvl('DGS10'):.2f}%."]
    if "DGS2" in fred:
        t.append(f"The 2-year ended at {lvl('DGS2'):.2f}% ({chg_bp('DGS2', D1W):+.0f}bp).")
        slope = (lvl("DGS10") - lvl("DGS2")) * 100
        shape = "inverted" if slope < 0 else "flat" if slope < 25 else "moderately positive" if slope < 75 else "steep"
        t.append(f"The 2s10s slope is {slope:+.0f}bp, which is {shape}.")
    if "DFF" in fred:
        t.append(f"The effective Fed funds rate is {lvl('DFF'):.2f}%.")
    if "T10YIE" in fred:
        t.append(f"Ten-year breakeven inflation is {lvl('T10YIE'):.2f}% ({chg_bp('T10YIE', D1W):+.0f}bp on the week).")
    takeaways.append(("Rates", " ".join(t)))

# Credit
cr = []
for sid, nm in [("BAMLC0A0CM", "Investment grade"), ("BAMLH0A0HYM2", "High yield")]:
    if sid in fred:
        d, p = chg_bp(sid, D1W), percentile(sid)
        way = "tightened" if d < -0.5 else "widened" if d > 0.5 else "were unchanged"
        s = (f"{nm} spreads {way}" + (f" by {abs(d):.0f}bp to" if abs(d) > 0.5 else " at") + f" {lvl(sid) * 100:.0f}bp")
        if not np.isnan(p):
            s += f", {band(p)} of the past year"
        cr.append(s + ".")
if cr:
    takeaways.append(("Credit", " ".join(cr)))

# FX, commodities, volatility
xa = []
for k, nm in [("EUR/USD", "EUR/USD"), ("Gold", "Gold"), ("Brent", "Brent crude")]:
    if k in perf.index and not np.isnan(p1w(k)):
        xa.append(move(nm, p1w(k)) + (f" to {perf.loc[k, 'Last']:,.2f}" if k != "Gold" else f" to {perf.loc[k, 'Last']:,.0f}"))
txt = (join(xa) + ".") if xa else ""
if "VIXCLS" in fred:
    vx = lvl("VIXCLS")
    mood = "a low" if vx < 15 else "a normal" if vx < 20 else "an elevated" if vx < 30 else "a high"
    txt += f" The VIX is at {vx:.1f}, {mood} level."
if txt.strip():
    takeaways.append(("FX, commodities and volatility", cap(txt.strip())))

# ---- background ----
# These sources do not depend on each other, so they are read while Pricedesk works on your shares.
from datetime import timedelta
import os
import events as _ev
import politics as _po
import europe as _eu
import funds as _fu
import news as _nw
_pd = _st.find(_stk.get("pricedesk", ""))
_today = ASOF.date()
_mon = _today + timedelta(days=(7 - _today.weekday()) % 7 or 7)   # next Monday
_fri = _mon + timedelta(days=4)
_back = (_today - timedelta(days=7)).isoformat()
_jobs = {}
if not ARGS.demo:
    if _pd and not EV.get("sec_user_agent"):                      # the address saved with: python price.py email
        EV["sec_user_agent"] = _st.saved_contact(_pd)
    # your shares also join the earnings and filings lists
    _watch, _ua = dict(EV.get("earnings_watchlist", {})), EV.get("sec_user_agent", "")
    _watch.update({t: t for t in TICKERS if t not in _watch.values()})
    _filers = list(dict.fromkeys([t for t in TICKERS if "." not in t] + list(EV.get("sec_watchlist", []))))
    if EV.get("enabled", True):
        _jobs["calendar"] = _net.Later("calendar", lambda: _ev.macro_calendar(_mon.isoformat(), _fri.isoformat(), EV.get("countries", ["united states", "euro area"]),
                                       manual=EV.get("manual_events", []), fred_keywords=EV.get("fred_releases")), ([], ""))
        _jobs["earnings"] = _net.Later("earnings dates", lambda: _ev.earnings(_watch, _mon, _fri), [])
        _jobs["sec"] = _net.Later("SEC filings", lambda: _ev.sec_filings(_filers, _back, _ua), [])
        if ARGS.full or EV.get("congress_official", False) or os.environ.get("QUIVER_API_KEY"):
            _jobs["congress"] = _net.Later("trades of the US Congress", lambda: (_ev.politician_trades(_back, set(_filers) or None), []) if os.environ.get("QUIVER_API_KEY")
                                           else (_po.senate_trades(_back), _po.house_filings(_back)), ([], []))
        if ARGS.full or EV.get("show_13f", False):
            _funds_cfg = {k: int(v) for k, v in EV.get("funds_13f", {}).items()} or _fu.DEFAULT_FUNDS
            _jobs["13f"] = _net.Later("large funds (13F)", lambda: _fu.fund_moves(_funds_cfg, _ua), [])
    if EV.get("europe_rates", True):
        _jobs["europe"] = _net.Later("euro area rates", _eu.euro_rates, [])
    if EV.get("news", True):
        _jobs["news"] = _net.Later("headlines", lambda: _nw.headlines(EV.get("news_feeds") or None), [])

def fetched(name, empty, slow=1):
    return _jobs[name].get(LIMIT * slow) if name in _jobs else empty

# ---- shares ----
# Pricedesk reads each ticker. Without Pricedesk the note is made without share pages.
SHARES, SKIPPED, MOOD = [], [], None
step("your shares and the sectors")
if _pd:
    print(f"Pricedesk: {_pd}" + (f"\nReading {len(TICKERS)} shares..." if TICKERS and not ARGS.demo else ""))
    try:
        _got = _st.read(TICKERS, _pd, EV.get("sec_user_agent", ""), ARGS.demo, ARGS.funds or _stk.get("funds", False), ARGS.dcf or _stk.get("dcf", False),
                        ARGS.insiders or _stk.get("insiders", False))
        SHARES, SKIPPED, MOOD = _got["shares"], _got["skipped"], _got["mood"]
    except Exception as e:
        warn(f"Pricedesk did not start ({type(e).__name__}: {e}). Install its packages with: pip install -r requirements.txt")
elif TICKERS:
    warn(_st.MISSING)
for x in SKIPPED:
    warn(x)
if SHARES:
    takeaways.insert(0, ("Your shares", _st.takeaway(SHARES, None if ARGS.demo else p1w("S&P 500") / 100)))

_er = _eu.demo_rates() if ARGS.demo else fetched("europe", [])
_ea = {r["name"]: r for r in _er}
_ten, _dep = _ea.get("Euro area AAA 10Y"), _ea.get("ECB deposit facility rate")
if _ten and _ten["w"] is not None:
    _way = "was unchanged at" if abs(_ten["w"]) < 0.5 else f"{'rose' if _ten['w'] > 0 else 'fell'} {abs(_ten['w']):.0f}bp to"
    _t = f"The euro area AAA 10-year yield {_way} {_ten['level']:.2f}%."
    if _dep:
        _t += f" The ECB deposit rate is {_dep['level']:.2f}%" + (f", {_dep['w']:+.0f}bp on the week." if _dep["w"] and abs(_dep["w"]) >= 1 else ".")
    _at = next((k for k, (h, _) in enumerate(takeaways) if h == "Rates"), len(takeaways) - 1)
    takeaways.insert(_at + 1, ("Euro area", _t))

step("")
for h, t in takeaways:
    print(f"{h}: {t}\n")


# ---- charts ----
# 4. Charts (one axis per chart, thin lines, recessive grid, direct labels plus legend)
INK, MUTED, GRID, SURFACE = "#0b0b0b", "#52514e", "#e6e5e1", "#fcfcfb"
BLUE, ORANGE, AQUA, YELLOW = "#2a78d6", "#eb6834", "#1baf7a", "#eda100"
BLUES = ["#b9d3f2", "#7fb0e8", "#2a78d6", "#14447f"]      # one hue, light to dark = older to newer
CAT = [BLUE, ORANGE, AQUA, YELLOW, "#e87ba4", "#008300"]

plt.rcParams.update({
    "figure.facecolor": SURFACE, "axes.facecolor": SURFACE, "savefig.facecolor": SURFACE,
    "axes.edgecolor": GRID, "axes.labelcolor": MUTED, "xtick.color": MUTED, "ytick.color": MUTED,
    "text.color": INK, "font.size": 10, "axes.spines.top": False, "axes.spines.right": False,
    "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.8, "axes.axisbelow": True,
    "legend.frameon": False,
})

def to_b64(fig):
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=160, bbox_inches="tight")
    plt.close(fig)
    return base64.b64encode(buf.getvalue()).decode()

def spread_labels(ys, gap):
    """Nudge end-of-line labels apart so they never overlap."""
    order = np.argsort(ys)
    out = np.array(ys, dtype=float)
    for i in range(1, len(order)):
        a, b = order[i - 1], order[i]
        if out[b] - out[a] < gap:
            out[b] = out[a] + gap
    return out

charts = {}

# Chart 1: equities rebased to 100, last six months
eqcols = [k for k in EQUITIES if k in prices.columns]
if eqcols:
    start6 = ASOF - pd.DateOffset(months=6)
    px = prices.loc[(prices.index >= start6) & (prices.index <= ASOF), eqcols].ffill().dropna(how="all")
    reb = px / px.bfill().iloc[0] * 100
    fig, ax = plt.subplots(figsize=(8, 3.8))
    ends = [float(reb[c].dropna().iloc[-1]) for c in eqcols]
    _all = reb.to_numpy(dtype=float)
    lab = spread_labels(ends, (np.nanmax(_all) - np.nanmin(_all)) * 0.07)
    for i, c in enumerate(eqcols):
        ax.plot(reb.index, reb[c], color=CAT[i % len(CAT)], lw=2, label=c)
        ax.text(1.01, lab[i], f"{c} {ends[i]:.0f}", transform=ax.get_yaxis_transform(), color=INK,
                fontsize=9, va="center", clip_on=False)
    ax.set_title("Equities, rebased to 100 (six months)", loc="left", fontsize=11, color=INK)
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.1), ncol=min(len(eqcols), 3), fontsize=9, labelcolor=INK)
    ax.xaxis.set_major_locator(mdates.MonthLocator())
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%b"))
    ax.set_xlim(reb.index[0], reb.index[-1])
    charts["equities"] = to_b64(fig)

# Chart 2: US Treasury curve, four dates (one hue, darker = more recent)
curve_ids = [s for s in ["DGS3MO", "DGS2", "DGS5", "DGS10", "DGS30"] if s in fred]
if len(curve_ids) >= 4:
    snaps = [("Start of year", DYTD), ("1 month ago", D1M), ("1 week ago", D1W), ("Latest", ASOF)]
    fig, ax = plt.subplots(figsize=(8, 3.8))
    xs = np.arange(len(curve_ids))
    for (nm, d), col, lw in zip(snaps, BLUES, [1.6, 1.6, 1.8, 2.6]):
        ys = [lvl(s, d) for s in curve_ids]
        ax.plot(xs, ys, color=col, lw=lw, marker="o", ms=4, label=nm)
    ax.set_xticks(xs)
    ax.set_xticklabels([FRED_IDS[s] for s in curve_ids])
    ax.set_ylabel("Yield, %")
    ax.set_title("US Treasury yield curve", loc="left", fontsize=11, color=INK)
    ax.legend(loc="best", fontsize=9, labelcolor=INK)
    charts["curve"] = to_b64(fig)

# Chart 3: credit spreads, two panels (different scales, so never one shared axis)
sp = [(sid, nm, c) for sid, nm, c in [("BAMLC0A0CM", "Investment grade spread (bp)", BLUE),
                                      ("BAMLH0A0HYM2", "High yield spread (bp)", ORANGE)] if sid in fred]
if sp:
    fig, axes = plt.subplots(1, len(sp), figsize=(8, 3.2), squeeze=False)
    for ax, (sid, nm, col) in zip(axes[0], sp):
        s = fred[sid][(fred[sid].index > ASOF - pd.DateOffset(years=1)) & (fred[sid].index <= ASOF)] * 100
        ax.plot(s.index, s.values, color=col, lw=2)
        ax.axhline(float(s.median()), color=MUTED, lw=1, ls=(0, (4, 3)), alpha=0.7)
        ax.annotate(f"{s.iloc[-1]:.0f}", (s.index[-1], s.iloc[-1]), xytext=(4, 6), textcoords="offset points",
                    color=INK, fontsize=9)
        ax.plot([s.index[-1]], [s.iloc[-1]], "o", color=col, ms=6, mec=SURFACE, mew=2)
        ax.set_title(nm, loc="left", fontsize=10, color=INK)
        ax.text(0.01, 0.03, "dashed = 1y median", transform=ax.transAxes, fontsize=8, color=MUTED)
        ax.xaxis.set_major_locator(mdates.MonthLocator(interval=3))
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %y"))
    charts["credit"] = to_b64(fig)

# Chart 4: one-week performance, sorted, two-hue diverging (blue up, orange down)
def week_bars(w, title):
    w = w.dropna().sort_values()
    fig, ax = plt.subplots(figsize=(8, 0.42 * len(w) + 1.2))
    cols = [BLUE if v >= 0 else ORANGE for v in w.values]
    ax.barh(w.index, w.values, color=cols, height=0.55)
    ax.axvline(0, color=MUTED, lw=1)
    pad = (w.abs().max() or 1) * 0.02
    for i, v in enumerate(w.values):
        ax.text(v + (pad if v >= 0 else -pad), i, f"{v:+.1f}%", va="center", ha="left" if v >= 0 else "right",
                fontsize=9, color=INK)
    lim = (w.abs().max() or 1) * 1.25
    ax.set_xlim(-lim, lim)
    ax.grid(axis="y", visible=False)
    ax.set_title(title, loc="left", fontsize=11, color=INK)
    return to_b64(fig)

if perf["1W %"].notna().any():
    charts["weekly"] = week_bars(perf["1W %"], "One-week performance (blue up, orange down)")
if len(SHARES) > 1:
    charts["shares"] = week_bars(pd.Series({a["ticker"]: a["perf"]["week"] * 100 for a in SHARES}), "Your shares, one week (blue up, orange down)")

# One chart per share: a year of prices, the two averages, unusual days and insider buying
def share_chart(a):
    d = a["bars"]
    c = d["Close"]
    m50, m200 = c.rolling(50).mean().iloc[-252:], c.rolling(200).mean().iloc[-252:]
    y = c.iloc[-252:]
    fig, ax = plt.subplots(figsize=(8, 2.9))
    ax.plot(y.index, y, color=BLUE, lw=2, label="Price")
    ax.plot(m50.index, m50, color=ORANGE, lw=1.3, label="50-day average")
    ax.plot(m200.index, m200, color=MUTED, lw=1.3, ls=(0, (5, 3)), label="200-day average")
    big = [r for r in (a["big"]["rows"] if a["big"] else []) if pd.Timestamp(r["date"]) in y.index]
    if big:
        ax.scatter([pd.Timestamp(r["date"]) for r in big], [y[pd.Timestamp(r["date"])] for r in big], s=52, color=YELLOW, edgecolor=SURFACE, linewidth=1.5, zorder=4, label="Unusual day")
    buys = sorted({pd.Timestamp(r["date"]) for r in (a["insiders"]["trades"] if a["insiders"] else []) if r["buy"]})
    buys = [b for b in buys if b in y.index]
    if buys:
        ax.scatter(buys, [y[b] for b in buys], marker="^", s=60, color="#008300", edgecolor=SURFACE, linewidth=1.5, zorder=5, label="Insider bought (last 100 days)")
    ax.xaxis.set_major_locator(mdates.MonthLocator(interval=2))
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %y"))
    ax.set_xlim(y.index[0], y.index[-1] + pd.Timedelta(days=5))
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.12), ncol=5, fontsize=8.5, labelcolor=INK, handletextpad=0.4, columnspacing=1.2)
    return to_b64(fig)

for a in SHARES:
    charts["share_" + a["ticker"]] = share_chart(a)

print("Charts built:", list(charts))


# ---- note ----
# 5. Build the note as one HTML file
import html as _h

def fmt_table(df, cols, formats, caption):
    head = "".join(f"<th>{_h.escape(c)}</th>" for c in ["", *cols])
    body = ""
    for idx, r in df.iterrows():
        cells = "".join(f"<td>{formats[c](r)}</td>" for c in cols)
        body += f"<tr><th scope='row'>{_h.escape(str(idx))}</th>{cells}</tr>"
    return f"<table><caption>{caption}</caption><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"

def sgn(x, d=1, unit=""):
    return "n/a" if pd.isna(x) else f"{x if round(x, d) else 0:+.{d}f}{unit}"     # no "-0"

mkt_html = fmt_table(
    perf, ["Last", "1W %", "1M %", "YTD %"],
    {"Last": lambda r: "n/a" if pd.isna(r["Last"]) else (f"{r['Last']:.4f}" if r.name.count("/") == 1 and len(r.name) == 7 else f"{r['Last']:,.2f}"),
     "1W %": lambda r: sgn(r["1W %"], 1, "%"), "1M %": lambda r: sgn(r["1M %"], 1, "%"),
     "YTD %": lambda r: sgn(r["YTD %"], 1, "%")}, "Markets")

def lvl_fmt(r):
    if pd.isna(r["Level"]):
        return "n/a"
    return f"{r['Level']:.2f}%" if r["unit"] == "%" else f"{r['Level']:.0f}" if r["unit"] == "bp" else f"{r['Level']:.1f}"

def chg_fmt(col):
    return lambda r: sgn(r[col], 0 if r["unit"] in ("%", "bp") else 1, "bp" if r["unit"] in ("%", "bp") else "")

rates_html = fmt_table(rates, ["Level", "1W chg", "1M chg", "YTD chg"],
                       {"Level": lvl_fmt, "1W chg": chg_fmt("1W chg"), "1M chg": chg_fmt("1M chg"),
                        "YTD chg": chg_fmt("YTD chg")}, "Rates, credit and volatility") if len(rates) else ""

def img(key, alt):
    return f"<img alt='{alt}' src='data:image/png;base64,{charts[key]}'>" if key in charts else ""

def bullets(items):
    return "<ul>" + "".join(f"<li>{_h.escape(i)}</li>" for i in items) + "</ul>" if items else ""

take_html = "".join(f"<h3>{_h.escape(h)}</h3><p>{_h.escape(t)}</p>" for h, t in takeaways)
view_html = f"<h2>Our view</h2>{bullets(OUR_VIEW)}" if OUR_VIEW else ""
next_html = f"<h2>Next week</h2>{bullets(NEXT_WEEK)}" if NEXT_WEEK else ""
fred_note = f"US rates and credit data from FRED to {fred_asof.date()}." if fred_asof is not None else ""

PUBLIC = _cfg["note"].get("public", False)
PREP = "" if ADVISER in ("", "Your name") else (f"Prepared by {_h.escape(ADVISER)}." if PUBLIC else
        f"Prepared for {_h.escape(CLIENT_NAME)} by {_h.escape(ADVISER)}, {_h.escape(FIRM)}.")
# ---- events ----
# 6. Week ahead: macro calendar, earnings, SEC filings, politician trades
if not ARGS.demo:
    print("Collecting what was read in the background...")

NOWRAP = ";white-space:nowrap"
def _table(caption, head, rows):
    if not rows:
        return ""
    th = "".join(f"<th style='text-align:left'>{_h.escape(h)}</th>" for h in head)
    body = "".join("<tr>" + "".join(f"<td style='text-align:left{NOWRAP if len(str(c)) < 12 else str()}'>{_h.escape(str(c if c is not None else ''))}</td>" for c in r) + "</tr>" for r in rows)
    top = f"<thead><tr>{th}</tr></thead>" if any(head) else "<colgroup><col style='width:30%'><col></colgroup>"
    return f"<table><caption>{_h.escape(caption)}</caption>{top}<tbody>{body}</tbody></table>"

_mac_src = ""
if EV.get("enabled", True):
    if ARGS.demo:
        _mac, _earn, _sec, _pol = _ev.demo_events(_mon)
        _pol, _house = _po.demo_politics()
    else:
        _mac, _mac_src = fetched("calendar", ([], ""))
        _names = {a["ticker"]: a["name"] for a in SHARES}
        _earn = [dict(r, company=_names.get(r["ticker"], r["company"])) for r in fetched("earnings", [])]
        _sec = fetched("sec", [])
        _pol, _house = fetched("congress", ([], []), 3)
else:
    _mac = _earn = _sec = _pol = []
    _house = []
events_html = ""
if not (_mac or _earn) and EV.get("enabled", True):
    events_html += f"<h2>Week ahead ({_mon.strftime('%d %b')} to {_fri.strftime('%d %b')})</h2><p>No company on the watchlist reports."
    events_html += "" if _mac_src else " Macro releases are not shown, because no calendar key is set."
    events_html += "</p>"
if _mac or _earn:
    events_html += f"<h2>Week ahead ({_mon.strftime('%d %b')} to {_fri.strftime('%d %b')})</h2>"
    events_html += _table("Key macro releases" + (f" ({_mac_src})" if _mac_src else ""), ["When (UTC)", "Country", "Event", "Previous", "Forecast"],
                          [(r["when"], r["country"], r["event"], r["previous"], r["forecast"]) for r in _mac[:15]])
    events_html += _table("Earnings from the watchlist", ["Date", "Company", "Ticker", "EPS est."],
                          [(r["when"], r["company"], r["ticker"], f"{r['eps_est']:.2f}" if isinstance(r["eps_est"], (int, float)) else "") for r in _earn])
def _link_table(caption, head, rows):
    """Like _table, but the last item of each row is a URL shown as a link."""
    if not rows:
        return ""
    th = "".join(f"<th style='text-align:left'>{_h.escape(h)}</th>" for h in head)
    body = ""
    for r in rows:
        *cells, url = r
        tds = "".join(f"<td style='text-align:left'>{_h.escape(str(c or ''))}</td>" for c in cells)
        link = f"<a href='{_h.escape(url)}'>filing</a>" if url else ""
        body += f"<tr>{tds}<td style='text-align:left'>{link}</td></tr>"
    return f"<table><caption>{_h.escape(caption)}</caption><thead><tr>{th}</tr></thead><tbody>{body}</tbody></table>"

if _sec or _pol or _house:
    events_html += "<h2>Filings and disclosures (last 7 days)</h2>"
    events_html += _link_table("SEC filings, watchlist", ["Filed", "Ticker", "Form", "Source"],
                               [(r["when"], r["ticker"], r["form"], r["url"] or _st.insider_link(r["ticker"]) or "") for r in _sec[:20]])
    events_html += _link_table("US Senate trades reported in the last 7 days (trades can be up to 45 days older)",
                               ["Reported", "Traded", "Senator", "Ticker / asset", "Side", "Size", "Source"],
                               [(r["reported"], r["traded"], r["who"], r["ticker"] or r.get("asset", ""), r["side"], r["size"], r.get("url", "")) for r in _pol])
    events_html += _link_table("US House trade reports filed in the last 7 days",
                               ["Filed", "Member", "Tickers in report", "Source"],
                               [(r["reported"], r["who"], r["tickers"], r["url"]) for r in _house])

# ---- Europe ----
def _f(x, d=0, suf=""):
    return "" if x is None else f"{x if round(x, d) else 0:+.{d}f}{suf}"
europe_html = ""
if _er:
    _rows = [(r["name"], r["asof"], f"{r['level']:.0f} bp" if r.get("bp") else f"{r['level']:.2f}%",
              _f(r["w"], 0, " bp"), _f(r["m"], 0, " bp")) for r in _er]
    europe_html = "<h2>Euro area rates</h2>" + _table("ECB Data Portal", ["Series", "As of", "Level", "1W chg", "1M chg"], _rows)

# ---- big funds (13F) ----
_fd = _fu.demo_funds() if ARGS.demo else fetched("13f", [], 3)
funds_html = ""
if _fd:
    funds_html = ("<h2>Big funds: latest 13F filings</h2>"
                  "<p class='small'>US-listed long positions at quarter end, filed up to 45 days later. "
                  "Adds and cuts are ranked by the dollar value of shares bought or sold versus the previous quarter, "
                  "at the quarter-end price. Share classes are combined. Options excluded.</p>")
    for r in _fd:
        _stale = " [no newer 13F filed]" if r.get("stale") else ""
        funds_html += "<div class='keep'>" + _table(f"{r['fund']}, quarter to {r['quarter']} (filed {r['filed']}), ${r['total_bn']:.1f}bn in {r['n']} positions{_stale}",
                             ["Item", "Detail"],
                             [("Top holdings", r["top"]), ("Biggest adds", r["adds"]), ("Biggest cuts", r["cuts"]),
                              ("New positions", r["new"]), ("Exits", r["exits"])]) + "</div>"

# ---- news ----
_news = _nw.demo_news() if ARGS.demo else fetched("news", [])
news_html = ""
if _news:
    news_html = "<h2>Headlines this week</h2><ul>" + "".join(
        f"<li><span class='small'>{_h.escape(n['source'])}, {_h.escape(n['date'])}.</span> "
        + (f"<a href='{_h.escape(n['url'])}'>{_h.escape(n['title'])}</a>" if n["url"] else _h.escape(n["title"])) + "</li>"
        for n in _news) + "</ul><p class='small'>Headlines link to the original publishers.</p>"

# ---- share pages ----
def _pc(x, d=1):
    return "n/a" if x is None or x != x else f"{x * 100:+.{d}f}%"

def _li(items):
    return "<ul>" + "".join(f"<li>{i}</li>" for i in items) + "</ul>" if items else ""

mood_html = shares_html = pages_html = ""
if MOOD and MOOD["checks"]:
    mood_html = f"<h2>Mood of the market: {_h.escape(MOOD['label'].lower())}</h2>" + _table(
        "Five questions", ["Question", "Now", "Answer"], [(n, v, {True: "yes", False: "no", None: "unknown"}[ok]) for n, v, ok in MOOD["checks"]])
    mood_html += "<div class='keep'>" + _table("US sectors, strongest over six months first", ["Sector", "1W", "1M", "6M", "200-day average"],
                        [(x["name"], _pc(x["week"]), _pc(x["month"]), _pc(x["half"]), "above" if x["above"] else "below") for x in MOOD["sectors"]]) + "</div>"
if SHARES:
    _tr = lambda t: "n/a" if t["score"] is None else f"{t['label']} {t['score']}/{len(t['checks'])}"
    _rows = [(a["ticker"], f"{a['snap']['price']:,.2f} {a['currency']}", _pc(a["perf"]["week"]), _pc(a["perf"]["month"]), _pc(a["perf"]["ytd"]), _pc(a["snap"]["from_high"]),
              _tr(a["trend"]), _tr(a["trend_before"]), a["next_report"] or "") for a in SHARES]
    shares_html = "<h2>Your shares</h2>" + _table("Overview", ["Share", "Price", "1W", "1M", "YTD", "From high", "Trend now", "A week ago", "Next report"], _rows) + img("shares", "One-week performance of your shares")
    _new = "".join(f"<h3>{_h.escape(a['ticker'])}</h3>" + _li(_h.escape(x) for x in a["news_of_week"]) for a in SHARES if a["news_of_week"])
    shares_html += "<h2>What changed this week</h2>" + (_new or "<p>No trend change, unusual move or new filing.</p>")
    _quiet = [a["ticker"] for a in SHARES if not a["news_of_week"]]
    if _new and _quiet:
        shares_html += f"<p class='small'>Nothing special: {_h.escape(', '.join(_quiet))}.</p>"
    for a in SHARES:
        lv, band = a["levels"], a["band"]
        body = ("<h2>Share by share</h2>" if a is SHARES[0] else "") + f"<h3>{_h.escape(a['name'])} ({_h.escape(a['ticker'])})</h3>"
        body += _li([f"<strong>Careful:</strong> {_h.escape(x)}" for x in a["flags"]] + [_h.escape(x) for x in a["verdict"]])
        body += f"<img alt='Price of {_h.escape(a['name'])} over one year' src='data:image/png;base64,{charts['share_' + a['ticker']]}'>"
        facts = [("Support and resistance", f"{lv['support'][0]:,.2f} and {lv['resistance'][0]:,.2f}" if lv["support"] and lv["resistance"] else f"support {lv['support'][0]:,.2f}" if lv["support"] else f"resistance {lv['resistance'][0]:,.2f}" if lv["resistance"] else "none found"),
                 ("RSI, volatility over a year", f"{a['snap']['rsi']:.0f}, {a['snap']['vol_year']:.0%}")]
        if band is not None:
            facts.insert(0, ("Likely range in a month (80%)", f"{band[1]:,.2f} to {band[5]:,.2f}"))
        facts.append(("Investor styles", "; ".join(f"{x['name']} {x['passed']}/{x['known']}" for x in a["styles"] if x["known"] and x["name"] != "Short seller")))
        if a["dcf"]:
            v = a["dcf"]
            _n = lambda x: "n/a" if x is None or x != x else f"{x:,.2f}"
            facts.append(("Fair value (DCF and peers)", (f"{_n(v['fair'])} {a['currency']}, {_pc(v['upside'], 0)} against the price" if v["fair"] > 0 else "none, today's margins do not support a positive value") + (f". WACC {v['wacc']:.1%}" if v["wacc"] else "")))
            if v["base"] is not None:
                facts.append(("DCF: bear, base, bull", f"{_n(v['bear'])}, {_n(v['base'])}, {_n(v['bull'])}"))
        body += _table("In numbers", ["", ""], facts)
        links = [(r, n) for r in (a["big"]["rows"] if a["big"] else []) if pd.Timestamp(r["date"]) > ASOF - pd.DateOffset(months=3) for n in r["news"][:2]]
        if a["big"] and a["big"]["rows"]:
            body += _table("Latest unusual days", ["Date", "Move", "What happened that day"], [(r["date"], _pc(r["move"]), "; ".join(r["why"]) or "no reason found") for r in a["big"]["rows"][:4]])
        if links:
            body += "<p class='small'>Headlines around those days: " + "; ".join((f"<a href='{_h.escape(n['url'])}'>{_h.escape(n['title'])}</a>" if n["url"] else _h.escape(n["title"])) + f" ({r['date']:%d %b})" for r, n in links[:4]) + "</p>"
        if a["insider_link"]:
            body += f"<p><a href='{_h.escape(a['insider_link'])}'>Insider trades of {_h.escape(a['ticker'])} at the SEC (Form 4)</a></p>"
        if a["owners"]:
            body += _table("Well-known funds that own it (13F, up to 45 days late)", ["Fund", "Quarter", "Value, USD m", "Share of fund", "Change"],
                           [(o["fund"], o["period"], f"{o['value'] / 1e6:,.0f}", f"{o['weight']:.1%}", o["change"]) for o in a["owners"]])
        if a["notes"]:
            body += "<p class='small'>" + " ".join(_h.escape(x) for x in a["notes"]) + "</p>"
        pages_html += f"<section class='share'>{body}</section>"
    pages_html += "<p class='small'>Calculated by Pricedesk. The styles are checklists of what these investors have said in public. A pass means the share fits the style, not that they would buy it.</p>"
if SKIPPED:
    shares_html += "<p class='small'>Left out: " + _h.escape("; ".join(SKIPPED)) + "</p>"
_mine = set(t for t in TICKERS)
_seen = [f"{r['who']} ({r['side'].lower()} {r['ticker']}, reported {r['reported']})" for r in _pol if r["ticker"] in _mine]
_seen += [f"{r['who']} (report of {r['reported']} mentions {', '.join(sorted(_mine & set(r['tickers'].split(', '))))})" for r in _house if _mine & set(r["tickers"].split(", "))]
if _seen:
    shares_html += "<h3>Your shares in reports of the US Congress</h3>" + _li(_h.escape(x) for x in _seen)

_srcs = ["Yahoo Finance (prices, delayed)", "FRED (Federal Reserve Bank of St. Louis)"]
if _er: _srcs.append("ECB Data Portal (euro area rates)")
if _mac and _mac_src and _mac_src != "FRED": _srcs.append(f"{_mac_src} (calendar)")
if _sec or _fd or any(a["insiders"] and a["insiders"].get("via") == "SEC" for a in SHARES): _srcs.append("SEC EDGAR" + (" (13F)" if _fd else ""))
if _pol and os.environ.get("QUIVER_API_KEY"): _srcs.append("Quiver Quantitative (Congress trades)")
elif _pol or _house: _srcs.append("US Senate eFD and House Clerk disclosures")
if _news: _srcs.append("public RSS feeds (headlines)")
_src_note = ", ".join(_srcs)
NOTE = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Weekly market outlook, week ending {ASOF.date()}</title>
<style>
:root {{ color-scheme: light; --bg:#fcfcfb; --ink:#0b0b0b; --muted:#52514e; --line:#e6e5e1; --accent:#2a78d6; }}
body {{ margin:0; background:var(--bg); color:var(--ink); font:16px/1.55 system-ui,-apple-system,Segoe UI,sans-serif; }}
main {{ max-width:780px; margin:0 auto; padding:32px 16px 48px; }}
h1 {{ font-size:28px; margin:0 0 4px; }} h2 {{ font-size:20px; margin:36px 0 8px; border-top:1px solid var(--line); padding-top:20px; }}
h3 {{ font-size:15px; margin:18px 0 2px; color:var(--accent); text-transform:uppercase; letter-spacing:.04em; }}
.sub {{ color:var(--muted); margin:0 0 8px; }} p {{ margin:4px 0 8px; }}
img {{ width:100%; height:auto; margin:12px 0; }}
table {{ width:100%; border-collapse:collapse; font-size:14px; margin:12px 0; font-variant-numeric:tabular-nums; }}
caption {{ text-align:left; font-weight:600; padding:4px 0; }}
th, td {{ padding:6px 8px; border-bottom:1px solid var(--line); text-align:right; }}
th:first-child, thead th:first-child {{ text-align:left; }} thead th {{ color:var(--muted); font-weight:500; }}
tbody th {{ font-weight:400; }}
.small {{ font-size:12px; color:var(--muted); }}
ul {{ padding-left:20px; margin:4px 0 10px; }} li {{ margin:3px 0; }} .share {{ margin-bottom:36px; }}
@media (max-width:640px) {{ table {{ display:block; overflow-x:auto; }} }}
@media print {{
  @page {{ size:A4; margin:14mm 12mm; }}
  body {{ font-size:12px; background:#fff; }} main {{ padding:0; max-width:none; }}
  h2 {{ font-size:16px; margin:18px 0 6px; padding-top:10px; break-after:avoid; page-break-after:avoid; }}
  h3, caption {{ break-after:avoid; page-break-after:avoid; }}
  table {{ font-size:10.5px; }} thead {{ display:table-header-group; }} tr, img {{ break-inside:avoid; page-break-inside:avoid; }}
  img {{ max-height:80mm; width:auto; max-width:100%; display:block; margin:8px auto; }}
  .keep {{ break-inside:avoid; page-break-inside:avoid; }}
  .share {{ break-before:page; page-break-before:always; }} .share img {{ max-height:58mm; }} .share h2 {{ margin-top:0; border:0; }} .share td {{ padding:4px 8px; }}
  img[alt^="One-week performance of your"] {{ max-height:46mm; }}
  a {{ color:var(--accent); text-decoration:none; }}
}}
</style></head><body><main>
<h1>Weekly market outlook</h1>
<p class="sub">Week ending {ASOF.strftime('%d %B %Y')}. {PREP}</p>
<h2>Key takeaways</h2>{take_html}{view_html}{next_html}
{shares_html}{mood_html}
<h2>Charts</h2><div class="charts">
{img('equities', 'Equity indices rebased to 100 over six months')}
{img('weekly', 'One-week performance by asset')}
{img('curve', 'US Treasury yield curve at four dates')}
{img('credit', 'US investment grade and high yield credit spreads over one year')}</div>
{pages_html}{europe_html}{events_html}{funds_html}{news_html}
<h2>Data</h2>{mkt_html}{rates_html}
<p class="small">Sources: {_src_note}. {fred_note}
Changes are measured from the last observation on or before the comparison date.</p>
<p class="small"><strong>Important.</strong> This note is generated automatically from public data for information only.
It is not investment advice or an offer to buy or sell any security. Past performance is not a guide to future returns.
Commentary describes recent moves and does not explain their causes. Check the data before sending to clients.</p>
</main></body></html>"""

if ARGS.demo:
    NOTE = NOTE.replace("<h1>Weekly market outlook</h1>", "<h1>Weekly market outlook (DEMO DATA, NOT REAL)</h1>")
outdir = Path(ARGS.out); outdir.mkdir(parents=True, exist_ok=True)
stem = f"weekly_outlook_{ASOF.date()}" + ("_DEMO" if ARGS.demo else "")
fname = outdir / f"{stem}.html"
fname.write_text(NOTE, encoding="utf-8")
print("Saved", fname, f"({len(NOTE) / 1e6:.1f} MB)")
if not (ARGS.no_open or ARGS.send or _os.environ.get("CI")):
    import webbrowser
    webbrowser.open(fname.resolve().as_uri())

PDF_SCRIPT = r"""
import sys
from playwright.sync_api import sync_playwright
src, dst = sys.argv[1], sys.argv[2]
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page()
    pg.goto(src)
    pg.pdf(path=dst, format="A4", print_background=True,
           margin={"top": "15mm", "bottom": "15mm", "left": "12mm", "right": "12mm"})
    b.close()
"""
pdf_path = None
if ARGS.pdf:
    import subprocess
    _r = subprocess.run([sys.executable, "-c", PDF_SCRIPT, fname.resolve().as_uri(), str(outdir / f"{stem}.pdf")],
                        capture_output=True, text=True)
    if _r.returncode == 0:
        pdf_path = outdir / f"{stem}.pdf"
        print("Saved", pdf_path)
    else:
        warn("PDF failed (pip install playwright && python -m playwright install --with-deps chromium): "
             + (_r.stderr.strip().splitlines()[-1] if _r.stderr.strip() else "unknown error"))

# ---- deliver ----
SUMMARY = "\n\n".join(f"{h}: {t}" for h, t in takeaways)
if ARGS.send:
    import notify as _nt
    _nt.deliver(f"Weekly market outlook, week ending {ASOF.strftime('%d %B %Y')}",
                SUMMARY + "\n\nFull note attached. Not investment advice.", pdf_path or fname)
print(f"Ready in {_time.time() - _begin:.0f} seconds.")
