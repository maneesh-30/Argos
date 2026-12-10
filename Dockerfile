# Argos on Google Cloud Run: a Streamlit app listening on $PORT (Cloud Run sets it; 8080 by default).
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PORT=8080 \
    STREAMLIT_BROWSER_GATHER_USAGE_STATS=false

WORKDIR /app

# Dependencies first so code edits do not invalidate the pip layer.
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .

# Run as an unprivileged user; it owns /app because the app writes runs/ and cache/ at runtime.
RUN useradd --create-home --uid 10001 argos && chown -R argos:argos /app
USER argos

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\", \"8080\")}/_stcore/health', timeout=4)" || exit 1

# Shell form so $PORT is expanded at start-up. The LLM provider is auto-picked: Gemini when GEMINI_API_KEY
# is present (injected from Secret Manager), otherwise deterministic offline rules.
CMD streamlit run app.py --server.port=${PORT} --server.address=0.0.0.0 --server.headless=true
