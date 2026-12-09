# Data sources

Every piece of evidence Argos uses, how much the Security Gate trusts it, how often it is refreshed and what
happens when it is unavailable. Trust tiers live in `argos/guard/trust.py` (`TIERS`); the gate can only
**lower** a claimed tier (a link off the official domain, or a source name that looks like social media),
never raise it.

| Source | Module | What it gives | Tier (trust) | Refresh | Fallback |
|---|---|---|---|---|---|
| Yahoo Finance prices and volumes (yfinance) | `argos/data/market.py` | 7 years of daily close and volume for the universe and the Nifty 50 (`^NSEI`) | `market_data` (0.95) | Every run (Streamlit caches it) | `snapshots/prices.csv`, `snapshots/volumes.csv` |
| Yahoo Finance key statistics (yfinance) | `argos/data/fundamentals.py` | P/E, P/B, ROE, margins, profit and revenue growth, written as plain sentences | `market_data` (0.95), link on `finance.yahoo.com` | Every run | `snapshots/fundamentals.json` |
| Google News RSS search | `argos/data/news.py` | Headlines per stock and three macro queries (RBI policy, CPI, Nifty), last 30 days | By outlet name: `major_media` (0.72), `media` (0.50), `blog` (0.25), `social` (0.12), `anonymous` (0.05). Links are Google redirects, so the domain check is skipped | Every run (Streamlit: 30 min cache) | `snapshots/news.json` |
| RBI press releases RSS, `https://www.rbi.org.in/pressreleases_rss.xml` | `argos/data/official.py` | RBI press releases, last 30 days, market-wide (`ticker=None`) | `regulator` (0.95), link on `rbi.org.in` | On each `fetch_official()` call | `snapshots/official.json` (RBI items) |
| SEBI RSS, `https://www.sebi.gov.in/sebirss.xml` | `argos/data/official.py` | SEBI press releases, circulars, orders, last 30 days. Tagged to a stock only when the title names the company with its legal suffix ("ITC Limited", not "ITC Hotels Limited") | `regulator` (0.95), link on `sebi.gov.in` | On each `fetch_official()` call | `snapshots/official.json` (SEBI items) |
| NSE announcements RSS, `https://nsearchives.nseindia.com/content/RSS/Online_announcements.xml` | `argos/data/official.py` | Corporate announcements filed with NSE, kept only for universe companies (exact legal-name match or `SYMBOL_` in the file name), last 30 days | `exchange_filing` (0.92), link on `nseindia.com` | On each `fetch_official()` call. The feed itself covers roughly one trading day, so frequent refreshes catch more | `snapshots/official.json` (NSE items) |
| Live corroboration (Google News RSS, 7 days) | `argos/guard/corroborate.py` | For severe claims only: which regulators, exchanges or major outlets independently report the story | Counts only `regulator`, `exchange_filing`, `major_media`, each outlet once | Only when online, 8 s timeout | A failed search means "not corroborated", never "confirmed" |
| User-added feed items | `argos/pipeline.py` (`make_feed_item`), `app.py` | Text a user pastes in, with a claimed source type and an optional link | The claimed tier, lowered by the domain and name checks (for example "RBI" on `t.me` drops to `social`) | Manual | None: the item is only used in the run it was added to |
| Attack cases (Shock Lab) | `shocklab/cases.json` | Adversarial documents for the injection, hype and trust tests | As claimed, then checked by the gate | Run in CI | Not used for forecasts |

The LLM providers in `argos/llm.py` (Anthropic, OpenAI, Groq, Gemini, Ollama) are **not** data sources: they
only read passages the gate let through, and every number they quote is checked against the cited evidence.

## Official RSS feeds: rules

- Only feeds the RBI, SEBI and NSE openly publish as RSS for automated readers. No page scraping, no cookies,
  no session tricks, nothing that works around an access control or a bot block.
- One plain GET per feed, a 10 s timeout and an honest User-Agent: `Argos-research-desk/0.2 (educational)`.
- If a feed refuses access (HTTP error, timeout, an HTML block page instead of RSS), it is recorded as
  unavailable and only that feed is filled from the snapshot. The functions never raise.
- Items without a parseable date or older than 30 days are dropped. Dates without a time zone are read as IST.
- Duplicates are removed by link and by identical title and text.
- Link clean-up keeps trust honest: SEBI sometimes doubles the `https://www.sebi.gov.in/` prefix, which is
  removed; NSE links point to `nsearchives.nseindia.in`, which serves the same files as
  `nsearchives.nseindia.com` (the exchange domain in `OFFICIAL_DOMAINS`), so the `.com` form is stored. Any
  other link not on the expected official domain is replaced by the feed address it came from.
- Refresh the snapshot with `python -m argos.data.official` (writes `snapshots/official.json`, including the
  status of each feed at fetch time). The snapshot is loaded without a date filter, so offline demos keep
  working.

## Snapshots

| File | Written by | Read by |
|---|---|---|
| `snapshots/prices.csv`, `snapshots/volumes.csv` | `market.save_snapshot` (`run_desk.py --save-snapshot`) | `market.fetch_prices` fallback, `--snapshot`, `ARGOS_DATA=snapshot`, tests |
| `snapshots/fundamentals.json` | `fundamentals.save_snapshot` | `fundamentals.fetch_fundamentals` fallback, tests |
| `snapshots/news.json` | `news.save_snapshot` | `news.fetch_news` fallback, tests |
| `snapshots/official.json` | `official.save_snapshot` (`python -m argos.data.official`) | `official.fetch_official` fallback per feed, tests |
