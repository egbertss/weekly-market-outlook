import os
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import stocks  # noqa: E402

needs_pricedesk = pytest.mark.skipif(stocks.find() is None, reason="Pricedesk is not next to this folder")


def run(tmp_path, *extra, **env):
    r = subprocess.run([sys.executable, "outlook.py", "--demo", "--no-open", "--out", str(tmp_path), *extra],
                       cwd=ROOT, capture_output=True, text=True, env={**os.environ, **env})
    assert r.returncode == 0, r.stderr[-2000:]
    files = list(tmp_path.glob("weekly_outlook_*_DEMO.html"))
    assert len(files) == 1
    return files[0].read_text(encoding="utf-8"), r


def test_note_without_pricedesk(tmp_path):
    html, r = run(tmp_path, PRICEDESK=str(tmp_path / "nowhere"))
    assert "DEMO DATA" in html and html.count("data:image/png;base64") == 4
    assert "Share by share" not in html and "Pricedesk was not found" in r.stderr


@needs_pricedesk
def test_note_with_shares(tmp_path):
    html, _ = run(tmp_path, "--funds", "--dcf", "--insiders")
    for text in ("Your shares", "What changed this week", "Mood of the market", "Share by share", "Fair value (DCF and peers)", "Berkshire Hathaway"):
        assert text in html, text
    assert html.count("<section class='share'>") == len(stocks.DEMO_TICKERS)
    assert html.count("data:image/png;base64") == 4 + 1 + len(stocks.DEMO_TICKERS)
    assert "nan" not in html.split("<main>")[1].replace("base64", "").split("<img")[0].lower().split()
    assert "shares, stop" not in html and "price.py" not in html      # position size stays private


@needs_pricedesk
def test_one_bad_ticker_does_not_stop_the_rest():
    got = stocks.read(["ALPHA.AS", "NOSUCH"], stocks.find(), demo=True, say=lambda x: None)
    assert [a["ticker"] for a in got["shares"]] == ["ALPHA.AS"] and any("NOSUCH" in x for x in got["skipped"])


def test_split():
    assert stocks.split("pltr, msft nvda;PLTR") == ["PLTR", "MSFT", "NVDA"]
    assert stocks.split(["brk-b", " asml.as "]) == ["BRK-B", "ASML.AS"] and stocks.split("") == []


def test_since_uses_the_last_close_before_the_date():
    s = pd.Series([100.0, 110.0, 121.0], pd.to_datetime(["2026-12-31", "2027-01-08", "2027-01-15"]))
    assert stocks.since(s, 7) == pytest.approx(0.10)
    assert stocks.since(s, "ytd") == pytest.approx(0.21)
    assert np.isnan(stocks.since(s.iloc[-1:], 7))


def fake(ticker, week, label="Mixed", report=None):
    return dict(ticker=ticker, perf=dict(week=week), trend=dict(label=label), next_report=report)


def test_takeaway():
    soon = str(date.today() + timedelta(5))
    text = stocks.takeaway([fake("AAA", 0.05, "Uptrend", soon), fake("BBB", -0.02)], 0.01)
    assert "AAA (+5.0%) was the strongest of your 2" in text and "1 of them beat the S&P 500 (+1.0%)" in text
    assert "In an uptrend: AAA." in text and f"AAA ({soon})" in text
    assert stocks.takeaway([fake("AAA", -0.05)], 0.01).startswith("AAA fell 5.0% over the week, against +1.0%")
    assert stocks.takeaway([]) == ""


@needs_pricedesk
def test_changes_only_reports_this_week():
    desk = stocks.Desk(stocks.find(), demo=True, with_insiders=True)
    a = desk.share("ALPHA.AS", say=lambda x: None)
    end = a["bars"].index[-1]
    row = dict(move=0.12, why=["Earnings report"], z=5, market=0, volume=1, after=0, close=1, news=[], fits=False)
    a["big"] = dict(rows=[dict(row, date=(end - pd.Timedelta(days=2)).date()), dict(row, date=(end - pd.Timedelta(days=7)).date())])
    trade = dict(who="Ann", tax=False, buy=True, value=2e6, planned=False)
    a["insiders"]["trades"] = [dict(trade, filed=str(end.date())), dict(trade, filed=str((end - pd.Timedelta(days=7)).date()), who="Old")]
    text = " ".join(stocks.changes(a, desk.signals))
    assert text.count("Unusual move of +12.0%") == 1 and "Ann bought shares worth 2.00m" in text and "Old" not in text


def test_only_recent_insider_reports_are_read():
    ago = lambda k: str(date.today() - timedelta(k))
    rows = [dict(form="4", filed=ago(5)), dict(form="4", filed=ago(200)), dict(form="8-K", filed=ago(200))]
    asked = []
    sec = type("F", (), dict(recent=lambda s, cik, days: rows, form4=lambda s, cik, x: asked.append(x) or "read"))()
    few = stocks.Recent(sec, True, say=lambda x: None)
    assert few.recent(1, 365) == [rows[0], rows[2]] and few.form4(1, rows[0]) == "read" and asked == [rows[0]]
    assert stocks.Recent(sec).recent(1, 365) == [rows[2]]


@needs_pricedesk
def test_insiders_are_only_a_link_unless_asked():
    a = stocks.read(["ALPHA.AS"], stocks.find(), demo=True, say=lambda x: None)["shares"][0]
    assert not a["insiders"]["trades"] and not any("nsider" in x for x in a["verdict"] + a["news_of_week"] + a["notes"])
    b = stocks.read(["ALPHA.AS"], stocks.find(), demo=True, with_insiders=True, say=lambda x: None)["shares"][0]
    assert len(b["insiders"]["trades"]) == 3 and any("insiders are buying" in x for x in b["verdict"])
    assert "CIK=PLTR&type=4" in stocks.insider_link("PLTR") and stocks.insider_link("ASML.AS") is None


def test_fund_reports_are_downloaded_once(tmp_path, monkeypatch):
    import funds
    monkeypatch.chdir(tmp_path)
    xml = "<t><infoTable><nameOfIssuer>ABC INC</nameOfIssuer><cusip>123456789</cusip><value>5000</value><shrsOrPrnAmt><sshPrnamt>100</sshPrnamt></shrsOrPrnAmt></infoTable></t>"
    asked = []
    monkeypatch.setattr(funds, "_get", lambda url, ua, as_json=True: asked.append(url) or ({"directory": {"item": [{"name": "table.xml"}]}} if as_json else xml))
    first = funds._holdings(1, "0001-26-1", "a@b.com")
    assert funds._holdings(1, "0001-26-1", "a@b.com") == first == ({"123456": (5000.0, 100.0)}, {"123456": "Abc Inc"}) and len(asked) == 2


def test_ipv4_comes_first_and_waiting_is_limited(monkeypatch):
    import socket
    import net
    v6, v4 = (socket.AF_INET6, 1, 6, "", ("::1", 443)), (socket.AF_INET, 1, 6, "", ("1.2.3.4", 443))
    assert net._ipv4_first(lambda *a: [v6, v6, v4])("x", 443) == [v4, v6, v6]
    assert net._limits(60) == (5, 20) and net._limits(None) == (5, 20) and net._limits((2, 3)) == (2, 3)


def test_a_dead_site_is_skipped_after_three_tries():
    import net
    import requests
    tries = []

    def dead(self, request, **k):
        tries.append(k["timeout"])
        raise requests.ConnectTimeout("no answer")
    send, page = net._careful(dead), type("R", (), dict(url="https://dead.example/x"))()
    for _ in range(10):
        with pytest.raises(requests.ConnectionError):
            send(None, page, timeout=60)
    assert tries == [(5, 20)] * 3


def test_slow_work_does_not_hold_up_the_note():
    import time
    import net
    start = time.time()
    slow, quick, bad = net.Later("slow", lambda: time.sleep(5), "nothing"), net.Later("quick", lambda: 7, 0), net.Later("bad", lambda: 1 / 0, "nothing")
    assert (slow.get(0.3), quick.get(1), bad.get(1)) == ("nothing", 7, "nothing") and time.time() - start < 2
