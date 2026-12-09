# Efficiency

Argos spends its time in two places: waiting on the network (prices, news, fundamentals, LLM calls) and its own
Python. The network side is handled by caching, parallel fetches and a token budget; the Python side is measured
with `scripts/bench.py` and guarded in CI by `tests/test_efficiency.py`.

## Measured numbers

```
python -X utf8 scripts/bench.py            # median of 5 runs, per-stage table
python -X utf8 scripts/bench.py --runs 9 --profile
```

Offline desk on the committed snapshots (96 documents, 13 price series x 1,734 trading days, 12 stocks), LLM provider
forced to `offline` so the numbers measure Argos's own code. Windows 11 laptop, Python 3.11. Absolute timings on this
machine swing by up to 2x with background load, so before/after was measured **interleaved in one process** (old and
new implementation alternating, 15 rounds) rather than as two separate runs.

**Current per-stage profile** (`scripts/bench.py --runs 9`, medians):

| Stage | ms | Share |
|---|---:|---:|
| Calculator (metrics, 12 stocks) | 45 | 31% |
| Security Gate | 42 | 29% |
| Mailroom (chunking) | 1 | 1% |
| Reader (fact extraction) | 12 | 8% |
| Debate + Judge (12 stocks) | 18 | 13% |
| Risk Manager (portfolio) | 28 | 19% |
| **`run_desk` end to end** | **147** | |
| Snapshot load (CSV + JSON, once per session) | 39 | |

On an idle machine the same run measures 77-95 ms. Either way the offline desk finishes in well under a quarter of a
second, so a user pressing **Run** in the app waits on the network and the LLM, never on the analysis code.

### What was optimised

`cProfile` showed the Security Gate as the largest stage, and inside it `guard/hype.coordinated_clusters`
(copy-paste campaign detection). It compared every pair of documents with `jaccard(a, b)`, and `jaccard` re-tokenised
**both** texts on every call. In the desk the 53 low-trust snapshot documents give 1,378 pairs and 2,756
tokenisations per run; over all 96 documents it is 4,560 pairs and 9,120 tokenisations: O(n²) regex work.

Fix (`argos/guard/hype.py`): tokenise each text once into a `frozenset` of 4-word shingles, then compare the sets
pairwise; the word regex is precompiled. Identical clusters (checked against the old implementation on the snapshot,
and covered by `tests/test_injection_hype.py`).

| Interleaved A/B, median of 15 rounds | Before | After | Change |
|---|---:|---:|---:|
| `coordinated_clusters`, all 96 snapshot documents | 226 ms | 17 ms | **13x faster** |
| `run_desk` end to end (offline, snapshots) | 203 ms | 164 ms | **-19%** |

(The A/B ran while other jobs loaded the machine, which is why both `run_desk` figures sit above the table above.)

`tests/test_efficiency.py::test_cluster_detection_shingles_each_text_once` asserts the shingler runs exactly
once per document, so the quadratic version cannot come back unnoticed.

### Looked at, deliberately left alone

- **Calculator** (~2.5 ms per stock): already vectorised pandas (one `pct_change`, rolling `shift` for the base rate,
  `cummax` for drawdown); no Python loops over rows. Sharing the benchmark series across tickers would save a few
  milliseconds at the cost of clarity.
- **Risk Manager**: computes returns over the full history before taking the last 252 days. Slicing first would be
  faster but can change values when a price gap sits at the window edge (`pct_change` forward-fills), so it stays.
- **Document copy in `run_desk`** (`dataclasses.asdict`, ~10 ms): a deep copy is what keeps the caller's documents
  untouched when the Mailroom fills in passages; the safety is worth more than 10 ms.
- Regexes in the Reader and injection scanner are either precompiled or hit Python's `re` cache (512 patterns).

## Caching

| What | Where | Lifetime |
|---|---|---|
| Live prices (yfinance, 7 years, 13 series) | `app.py` `load_prices`, `@st.cache_data(ttl=1800)` | 30 min, shared across reruns and users |
| Live news + fundamentals | `app.py` `load_news`, `@st.cache_data(ttl=1800)` | 30 min |
| The last desk run | `st.session_state.run` | Re-run only when the focus stock changes or the user presses Run |
| Offline fallback | `snapshots/` (prices, volumes, news, fundamentals) | Committed; used when a live feed fails |

A Streamlit rerun (any widget click) therefore re-renders from cached data and the stored run; it does not refetch or
re-analyse.

## Parallel fetches

- `argos/data/fundamentals.py::fetch_stats` fetches key statistics for all 12 stocks with a
  `ThreadPoolExecutor(max_workers=6)`; one failing ticker logs a warning and is skipped.
- `argos/data/news.py::fetch_news` runs the per-stock Google News queries on a `ThreadPoolExecutor(max_workers=8)`.
- `argos/data/market.py::fetch_prices` downloads all tickers in one `yf.download(..., threads=True)` call.

All are I/O-bound, so threads (not processes) are the right tool; wall time is roughly that of the slowest request.

## LLM cost and token budget

- **Cost-aware routing** (`argos/pipeline.py`): only the stock on screen gets LLM debaters and the LLM judge; the
  other 11 use the deterministic rules. The Reader sends at most `MAX_LLM_PASSAGES = 12` passages (about 2-3K tokens)
  for the focused stock, newest first.
- **Per-minute token budget** (`argos/llm.py`): a shared, thread-safe 60-second sliding window of tokens used.
  A call that would cross the budget waits briefly (`ARGOS_LLM_MAX_WAIT`, 6 s) and otherwise falls back to rules, so
  the desk degrades instead of hitting a provider 429. Defaults: 7,600 tokens/min (Groq free tier is ~8K), 200,000 for
  Gemini; `JUDGE_RESERVE` keeps 1,800 tokens free for the Judge, whose thesis users read first. All are configurable
  through `ARGOS_LLM_TPM_BUDGET`, `ARGOS_GEMINI_TPM_BUDGET`, `ARGOS_LLM_JUDGE_RESERVE`.
- Every run records calls, input/output tokens and estimated cost in `DeskRun.usage`, shown in the app and written
  to `outputs/forecasts.json`.

## Guards in CI

`tests/test_efficiency.py` (generous bounds, to survive slow shared runners):

- offline `run_desk` on the snapshots finishes in under 10 s (measured 0.08-0.2 s) and makes zero LLM calls;
- metrics for the whole universe finish in under 3 s;
- cluster detection tokenises each document exactly once, and ~300 documents (~45K pairs) cluster in under 5 s.
