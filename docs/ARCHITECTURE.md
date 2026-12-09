# Architecture

Argos is a pipeline of small, single-purpose stages. Each stage has one job and a typed output, so it can be tested
alone and swapped without touching the others.

```
sources ─► Mailroom ─► Security Gate ─► Quarantined Reader ─► Debate (2 rounds) ─► Fact-checker ─► Judge
   │                        ▲                                      ▲                                │
   └──► Calculator (M:*) ───┴──────────► Confidence Engine ────────┴──► Risk Manager ─► Teacher ◄───┘
```

| Stage | File | Input → output | Key decision |
|---|---|---|---|
| Data | `argos/data/market.py`, `news.py` | yfinance + Google News RSS → prices, `Document`s | Offline snapshot fallback so the desk never shows an error |
| Calculator | `argos/data/market.py` | prices → `Metrics` with ids `M:ret_20d`, `M:base_rate`... | Numbers are computed in Python, never by a model |
| Mailroom | `argos/evidence.py` | `Document` → passages `doc#pN`, SHA-256 | Every claim can point to an exact passage |
| Security Gate | `argos/guard/` | documents → `GateVerdict` (accepted / sanitized / unverified / contradicted / blocked) | Runs before anything reads the text; checks only lower trust |
| Quarantined Reader | `argos/reader.py` | usable passages → `Fact` (enum topic, polarity, strength, verbatim quote) | The only component that sees raw text, and it has no free-text output |
| Debate | `argos/agents/debate.py` | facts + metrics → Bull, Bear, Sceptic, then rebuttals | Round 2 answers the other side's **verified** case only |
| Fact-checker | `argos/citations.py` | arguments → arguments + `CitationReport` | Drops uncited points and numbers not found in the cited evidence |
| Confidence Engine | `argos/scoring.py` | base rate + cited contributions → probability + waterfall | Humility shrink for conflict and volatility; 20 to 80% cap |
| Judge | `argos/agents/judge.py` | probability, arguments → thesis, pre-mortem, invalidation levels | May explain, may not change the number |
| Risk Manager | `argos/portfolio.py` | forecasts + prices → paper portfolio, VaR, beta, stress tests | Hard caps in code; no edge means cash |
| Teacher | `argos/explain.py`, `guardrails.py` | forecast → Riya / Analyst / Hindi text, speech | Output linter + disclaimer on everything shown |
| Orchestrator | `argos/pipeline.py` | everything → `DeskRun`, JSON export | Cost-aware routing: only the stock on screen uses an LLM |

## Where to change things

- Add a stock: `argos/data/universe.py` (ticker, name, sector, news query).
- Add an attack: append a case to `shocklab/cases.json`; CI runs it on the next push.
- Add a trusted domain: `OFFICIAL_DOMAINS` / `MAJOR_DOMAINS` in `argos/guard/trust.py`.
- Change risk limits: `LIMITS` in `argos/portfolio.py`.
- Use an LLM: set `ARGOS_LLM_PROVIDER` in `.env` (anthropic, openai, groq, gemini, ollama).

## Efficiency

- Offline rules engine: about 0.1 s for 12 stocks, ₹0.
- News for 12 companies + macro fetched in parallel (8 workers), each query failing independently.
- Live corroboration runs only for severe claims, only when online, with an 8 s timeout.
- With an LLM, only the focused stock uses it (reader, 3 debaters, 2 rebuttals, judge); a ₹-per-run meter is shown.
