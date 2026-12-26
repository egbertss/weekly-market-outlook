# Weekly Market Outlook

[![tests](https://github.com/egbertss/weekly-market-outlook/actions/workflows/tests.yml/badge.svg)](https://github.com/egbertss/weekly-market-outlook/actions/workflows/tests.yml)

A weekly market note from free public data, as one HTML page or a PDF. Type your tickers and every share gets its own page: trend now against a week ago, unusual moves and the reason, investor checklists and, if you want, a fair value.

Built by ([@egbertss](https://github.com/egbertss)).

![First page of the note, with invented data](docs/sample_page.png)

Sample with invented data: [docs/sample.pdf](docs/sample.pdf)

## Try it

Python 3.9 or newer. The share pages are calculated by [Pricedesk](https://github.com/egbertss/pricedesk), so put the two folders next to each other:

```bash
git clone https://github.com/egbertss/pricedesk.git
git clone https://github.com/egbertss/weekly-market-outlook.git
cd weekly-market-outlook
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python outlook.py --demo
python outlook.py PLTR,MSFT,NVDA
```

| Command | What it does |
|---|---|
| `python outlook.py` | Asks for your tickers, then makes the note. Enter for a note without shares |
| `python outlook.py PLTR,ASML.AS` | The note with a page per share |
| `python outlook.py PLTR --dcf` | Adds a fair value from the DCF and peers |
| `python outlook.py PLTR --full` | Adds trades by members of Congress and the holdings of large funds. Slower |
| `python outlook.py PLTR --insiders` | Reads the insider reports of the last 100 days. Slow, because each report is a separate download. Without it you get a link to them |
| `python outlook.py PLTR --funds` | Adds which well-known funds own it |
| `python outlook.py --pdf` | Also a PDF (first `pip install -r requirements-pdf.txt` and `playwright install chromium`) |
| `python outlook.py --pdf --send` | Also sends it by e-mail or Telegram |
| `python outlook.py --demo` | Invented data, no internet needed |

The note opens in your browser and is saved in `reports/`. Without Pricedesk it still works, but has no share pages.

## What is in the note

- Key takeaways in a few sentences, your shares first
- Your shares: week, month, year to date, trend now and a week ago, next earnings report
- What changed this week: trend changes, unusual moves with the likely reason, SEC filings, and insider reports if you ask for them
- Mood of the market in five questions, and the eleven US sectors
- Charts: equities, one-week performance, yield curve, credit spreads
- One page per share: chart, checklists of nine investor styles, likely range for a month, support and resistance
- Euro area rates, week ahead, filings, headlines. With `--full` also trades by members of Congress and positions of large funds

Your tickers also join the earnings and SEC lists. The position size that Pricedesk calculates is left out on purpose, because it depends on your own account.

## Settings

Edit `config.toml`: your usual tickers under `[stocks]`, names, your own view, and the tickers for equities and other assets.

## Week ahead and filings

Optional blocks, all set in the `[events]` section of `config.toml`:

- Macro calendar: next week's key releases. It uses the first key it finds: `TE_API_KEY` (Trading Economics, paid), `FMP_API_KEY` (Financial Modeling Prep) or `FRED_API_KEY` (free, US release dates only, no forecasts). Add ECB meetings and other dates by hand under `manual_events`.
- Earnings: next report dates for a watchlist, via Yahoo Finance.
- SEC EDGAR: 8-K, 10-Q and 10-K filings from the last 7 days for the watchlist, plus a count of Form 4 insider trades. EDGAR wants a contact address. The note uses the one you gave Pricedesk, or `sec_user_agent`, or the `SEC_CONTACT` variable.
- US Congress trades: free from the official STOCK Act sources. Senate trades are read line by line from efdsearch.senate.gov. House reports come from disclosures-clerk.house.gov, with tickers read from the PDF where it has text. Disclosures lag trades by up to 45 days. A paid `QUIVER_API_KEY` replaces both if set.

- Big funds (13F): for Berkshire, Bridgewater, Pershing Square, Scion, Renaissance and others, the latest 13F-HR from SEC EDGAR with top holdings, biggest adds and cuts, new positions and exits versus the previous quarter. Free, uses the same `sec_user_agent`. US long positions only, at quarter end, filed up to 45 days later.

A block with no key or no data is simply left out. In GitHub, add the keys under Settings, Secrets and variables, Actions.

## Headlines

Headlines from public RSS feeds (Federal Reserve, ECB, CNBC), last 7 days, with links to the publishers. Change the list with `news_feeds` in `config.toml`.

## Europe

- DAX and CAC 40 sit next to the Euro Stoxx 50 and FTSE MIB in the equity charts and tables.
- A "Euro area rates" table comes from the ECB Data Portal (free, no key): AAA 2Y and 10Y yields, the 2s10s slope, the deposit facility rate, and the Italy and Germany 10Y yields with the BTP-Bund spread. The two country yields are month-end figures and lag, which the table shows in its "As of" column.
- The earnings watchlist includes ASML, SAP, LVMH, Nestle, Intesa Sanpaolo, UniCredit and Eni. The macro calendar covers the euro area, Germany, France and Italy.

## Google Colab

Paste `colab/weekly_outlook_colab.py` into one Colab cell, fill in the settings at the top, tickers included, and run it. The file is made from this code with `python build_colab.py`.

## Every Sunday by e-mail or Telegram

`.github/workflows/weekly.yml` can build the note every Sunday and send it to you. It is off until you add the repository variable `WEEKLY` with the value `on` (Settings, Secrets and variables, Actions). Put your tickers in the variable `TICKERS`, for example `PLTR,MSFT`, and these in secrets:

| Secret | What |
|---|---|
| `SEC_CONTACT` | your e-mail address, for SEC filings |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `EMAIL_TO` | your mailbox, with an app password and never your normal one |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | from @BotFather, instead of e-mail |
| `FRED_API_KEY` | free, for the US calendar |
| `FMP_API_KEY`, `TE_API_KEY`, `QUIVER_API_KEY` | optional, for more events |

Yahoo sometimes refuses requests from GitHub's computers. Then run it on your own.

## Limits

- The commentary says what moved, not why. The reason for an unusual move is matched by date. It is a lead, not proof.
- Yahoo data is unofficial and can be late or wrong. FRED series come with a delay.
- Insider trades exist for US companies only. Many European shares have a price page without accounts.
- A 13F can appear 45 days after the quarter and leaves out shorts and foreign shares.

## Data and terms

This repository holds code and invented samples only. Notes with real data are for your own use: Yahoo Finance data, through yfinance, is meant for personal use, so do not publish or sell a note that contains it. News headlines belong to their publishers. FRED, ECB, SEC and Congress data have their own terms.

For education and information. This is not investment advice.

## Tests

`python -m pytest tests`

## Licence

MIT
