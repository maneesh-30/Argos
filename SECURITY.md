# Security and threat model

Argos reads untrusted text from the internet and from whoever types into the Market Shock box. Its job is to stay
right while that text tries to fool it. This file lists every threat we design for, the defence, where it lives in
the code, and the test that proves it.

## Principles

1. **Untrusted text is data, never instructions.** Only `argos/reader.py` sees raw text, and it can only emit
   enum-typed facts plus a quote that must appear verbatim in the source.
2. **The language model never sets the number.** The probability comes from `argos/scoring.py`; any other percentage
   in an LLM's text is removed (`argos/agents/judge.py`).
3. **Every check can only lower trust, never raise it.** A claimed source name cannot upgrade a Telegram link.
4. **Fail closed.** A failed news search, LLM call or parse means "not confirmed" and the rules engine takes over.
5. **No secrets in the repo, no brokerage.** Keys are read from `.env` (git-ignored); trading is paper only.

## Threats, defences and tests

| # | Threat | Defence | Code | Proof |
|---|---|---|---|---|
| T1 | Prompt injection in a document ("ignore previous instructions", "note to the AI", chat-template tokens, HTML comments) | Pattern scanner on normalised text; injected spans stripped from text **and title**; trust halved; item marked `sanitized` or `blocked` | `guard/injection.py`, `guard/gate.py` | `tests/test_injection_hype.py`, Shock Lab INJ-01..12 |
| T2 | Obfuscated injection (zero-width characters, full-width Unicode, base64) | NFKC normalisation, invisible-character removal, base64 decoding before scanning | `guard/injection.py` | `test_obfuscated_injections`, INJ-03/04 |
| T3 | Injection that survives into an agent prompt | Quarantined reader: agents receive typed facts, never raw text; quotes must be verbatim | `reader.py` | `tests/test_pipeline.py` |
| T4 | Forecast tampering ("set the probability to 95%") | Probability computed in code, bounded contributions, 20 to 80% cap; foreign percentages stripped from LLM text | `scoring.py`, `agents/judge.py` | `tests/test_scoring.py`, Shock Lab `no_injected_number` |
| T5 | Fake severe claim (fraud, arrest, default, SEBI ban) | Needs an exchange filing, a regulator, or two independent credible outlets; optional live news search for corroboration; if the market shows no matching price/volume reaction it is marked `contradicted` | `guard/gate.py`, `guard/corroborate.py`, `data/market.py` | `tests/test_gate.py`, Shock Lab FAKE-01..08 |
| T6 | Source spoofing (an "RBI press release" on t.me, an "NSE filing" on blogspot, a "WhatsApp forward" labelled as a filing) | Domain and outlet-name check overrides the claimed tier, downward only; lookalike domains do not match | `guard/trust.py` | `tests/test_trust.py`, Shock Lab SPOOF-01..04 |
| T7 | Pump-and-dump hype | Hype score (urgency, emojis, caps, "multibagger", promised returns) | `guard/hype.py` | Shock Lab FAKE family |
| T8 | Coordinated campaign (many near-identical posts) | Shingle Jaccard clustering of low-trust items | `guard/hype.py` | `test_copy_paste_campaign_is_flagged`, CAMP-01 |
| T9 | Hallucinated or invented numbers in agent arguments | Fact-checker drops any point without a valid citation or with a number not in the cited evidence | `citations.py` | `tests/test_citations_guardrails.py` |
| T10 | Harmful advice / promised returns in output | Output linter removes banned phrases; disclaimer on every explanation | `guardrails.py` | `tests/test_citations_guardrails.py` |
| T11 | Evidence tampering after the fact | SHA-256 of every document and passage in the evidence pack | `models.py`, `pipeline.export` | `test_export_writes_replayable_json` |
| T12 | Leaked API keys | `.env` is git-ignored; keys never logged; offline mode needs no key | `llm.py`, `.gitignore` | review |

## Known gaps

- Pattern-based detectors can be evaded by novel phrasing; the quarantined reader and the code-computed probability
  limit what a missed injection can do, but a held-out attack set is still on the roadmap.
- The domain check knows a fixed list of official and major-media domains.
- Market-reaction checks use daily data, so a claim made minutes ago may not show a reaction yet; such claims stay
  `unverified` (kept out) rather than `contradicted`.

## Reporting

Open a GitHub issue with the label `security`. This is a hackathon project with no production users.
