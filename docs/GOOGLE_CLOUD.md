# Google services in Argos

| Service | What it does in Argos | Where in code |
|---|---|---|
| **Gemini API** (Google AI, `generativelanguage.googleapis.com`) | Default LLM for the agents: `gemini-2.5-flash-lite` reads documents (Reader, Bull, Bear), `gemini-2.5-flash` writes the Judge's thesis. JSON mode for structured agent output. | `argos/llm.py` (`LLM._gemini`, `auto_provider`) |
| **Google News RSS** | Live news for each stock plus macro headlines (RBI, CPI, Nifty), India edition (`hl=en-IN&gl=IN`). No key. Falls back to `snapshots/news.json` offline. | `argos/data/news.py` (`RSS`, `fetch_rss`, `fetch_news`) |
| **Cloud Run** | Hosts the Streamlit app (container, scales to zero, region `asia-south1`). | `Dockerfile`, `cloudbuild.yaml` (deploy step) |
| **Cloud Build** | Builds the image, pushes it, deploys it. | `cloudbuild.yaml` |
| **Artifact Registry** | Stores the Docker image (`asia-south1-docker.pkg.dev/PROJECT/argos/argos`). | `cloudbuild.yaml` (build/push steps) |
| **Secret Manager** | Holds `GEMINI_API_KEY`; Cloud Run injects it as an env var. The key is never in the image, the repo or a URL. | `cloudbuild.yaml` (`--set-secrets`) |

## Gemini integration (`argos/llm.py`)

- Plain REST through `requests`, no SDK: `POST https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent`.
- The key is sent in the `x-goog-api-key` header, never in the query string, so it cannot leak into logs or proxies.
- `systemInstruction` carries the agent's role prompt; `generationConfig` sets `temperature: 0`, `maxOutputTokens`,
  `responseMimeType: "application/json"` for JSON calls, and `thinkingConfig.thinkingBudget: 0` (2.5 models) so
  hidden thinking tokens do not eat the rate limit.
- `usageMetadata.promptTokenCount` / `candidatesTokenCount` (+ `thoughtsTokenCount`) feed the same usage counters,
  cost meter and per-agent trace as every other provider.
- Same safety contract as the other providers: never raises; returns `None` on any failure (HTTP error, 429,
  blocked prompt, empty or malformed reply) and that agent falls back to deterministic rules, with the reason in the
  trace. A 429 with a short `RetryInfo.retryDelay` (or `retry-after`) is retried once.
- A sliding 60-second token budget stops calls *before* the provider would rate-limit; Gemini has its own, larger
  budget (default 200,000 tokens/min, under the free tier's ~250K), and the Judge keeps a reserved share.
- Tests: `tests/test_gemini.py` (fake HTTP, no key, no network).

### Environment variables

| Variable | Default | Meaning |
|---|---|---|
| `ARGOS_LLM_PROVIDER` | `auto` | `auto` / unset: Gemini if a Gemini key exists, else Groq if `GROQ_API_KEY`, else offline. Or force `gemini`, `groq`, `offline`, ... |
| `GEMINI_API_KEY` (or `GOOGLE_API_KEY`) | none | Gemini API key (from Google AI Studio). |
| `ARGOS_GEMINI_READER_MODEL` / `ARGOS_GEMINI_JUDGE_MODEL` | `gemini-2.5-flash-lite` / `gemini-2.5-flash` | Model overrides for Gemini (the generic `ARGOS_READER_MODEL` / `ARGOS_JUDGE_MODEL` also work). |
| `ARGOS_GEMINI_TPM_BUDGET` | `200000` | Tokens per minute Argos lets itself use on Gemini. |
| `ARGOS_GEMINI_THINKING_BUDGET` | `0` | Thinking tokens for 2.5 models; `-1` = let the model decide. |
| `ARGOS_LLM_TPM_BUDGET` | `7600` | Budget for the other providers (Groq free tier). |

Run locally with Gemini:

```bash
export GEMINI_API_KEY=...        # from https://aistudio.google.com/apikey
streamlit run app.py             # provider auto-picks gemini
```

## Deploy to Cloud Run

One-time setup (replace `PROJECT_ID`):

```bash
gcloud config set project PROJECT_ID
gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com \
    secretmanager.googleapis.com generativelanguage.googleapis.com

gcloud artifacts repositories create argos --repository-format=docker --location=asia-south1

printf '%s' "YOUR_GEMINI_KEY" | gcloud secrets create GEMINI_API_KEY --data-file=-

PROJECT_NUMBER=$(gcloud projects describe PROJECT_ID --format='value(projectNumber)')
# Cloud Run's runtime service account reads the secret.
gcloud secrets add-iam-policy-binding GEMINI_API_KEY \
    --member="serviceAccount:${PROJECT_NUMBER}-compute@developer.gserviceaccount.com" \
    --role=roles/secretmanager.secretAccessor
# Cloud Build's service account deploys to Cloud Run.
for ROLE in roles/run.admin roles/iam.serviceAccountUser roles/artifactregistry.writer; do
  gcloud projects add-iam-policy-binding PROJECT_ID \
      --member="serviceAccount:${PROJECT_NUMBER}@cloudbuild.gserviceaccount.com" --role="$ROLE"
done
```

(Newer projects may run Cloud Build as the Compute Engine default service account; grant the same roles to
whichever account `gcloud builds submit` reports.)

Build, push and deploy (every release):

```bash
gcloud builds submit --config cloudbuild.yaml .
gcloud run services describe argos --region asia-south1 --format='value(status.url)'
```

Equivalent without Cloud Build (source deploy):

```bash
gcloud run deploy argos --source . --region asia-south1 --allow-unauthenticated --port 8080 \
    --memory 1Gi --session-affinity \
    --set-env-vars ARGOS_LLM_PROVIDER=gemini --set-secrets GEMINI_API_KEY=GEMINI_API_KEY:latest
```

Run the same container locally:

```bash
docker build -t argos .
docker run --rm -p 8080:8080 -e GEMINI_API_KEY=... argos     # http://localhost:8080
```

Without a key the container still runs end to end on deterministic rules and the news snapshot.
