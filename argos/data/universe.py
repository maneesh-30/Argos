"""The coverage universe: liquid NSE large caps across sectors, plus the benchmark."""

BENCHMARK = "^NSEI"   # Nifty 50

UNIVERSE: dict[str, dict[str, str]] = {
    "HDFCBANK.NS":   {"name": "HDFC Bank",              "sector": "Banks",  "query": "HDFC Bank"},
    "ICICIBANK.NS":  {"name": "ICICI Bank",             "sector": "Banks",  "query": "ICICI Bank"},
    "SBIN.NS":       {"name": "State Bank of India",    "sector": "Banks",  "query": "SBI State Bank of India"},
    "BAJFINANCE.NS": {"name": "Bajaj Finance",          "sector": "NBFC",   "query": "Bajaj Finance"},
    "INFY.NS":       {"name": "Infosys",                "sector": "IT",     "query": "Infosys"},
    "TCS.NS":        {"name": "Tata Consultancy Services", "sector": "IT",  "query": "TCS Tata Consultancy"},
    "RELIANCE.NS":   {"name": "Reliance Industries",    "sector": "Energy", "query": "Reliance Industries"},
    "HINDUNILVR.NS": {"name": "Hindustan Unilever",     "sector": "FMCG",   "query": "Hindustan Unilever"},
    "ITC.NS":        {"name": "ITC",                    "sector": "FMCG",   "query": "ITC Ltd"},
    "MARUTI.NS":     {"name": "Maruti Suzuki",          "sector": "Auto",   "query": "Maruti Suzuki"},
    "SUNPHARMA.NS":  {"name": "Sun Pharmaceutical",     "sector": "Pharma", "query": "Sun Pharma"},
    "DLF.NS":        {"name": "DLF",                    "sector": "Realty", "query": "DLF realty"},
}

# How a +0.25% repo-rate move tends to hit each sector, in probability points of
# beating the index over ~4 weeks. Signs follow standard rate-sensitivity reasoning
# (borrowing-heavy and rate-sensitive sectors suffer; defensives and exporters are
# relatively insulated). Used by the scoring engine and the stress tester.
RATE_SENSITIVITY: dict[str, float] = {
    "Banks": -1.0, "NBFC": -3.0, "Realty": -4.0, "Auto": -2.0,
    "IT": +1.5, "FMCG": +1.0, "Pharma": +1.5, "Energy": 0.0,
}


def name_of(ticker: str) -> str:
    """Display name; unknown tickers are shown as-is."""
    return UNIVERSE.get(ticker, {}).get("name", ticker)


def sector_of(ticker: str) -> str:
    """Sector used for caps and stress tests; unknown tickers fall into "Other"."""
    return UNIVERSE.get(ticker, {}).get("sector", "Other")
