# Public demo image: FastAPI serves the API and the statically exported Next.js dashboard on one port.
# Published to ghcr.io by .github/workflows/deploy.yml and run on Azure Container Apps.
#   docker build -t supply-chain-copilot .
#   docker run -p 7860:7860 -e DATABRICKS_HOST=... -e DATABRICKS_TOKEN=... supply-chain-copilot

# ---- 1. dashboard: static export --------------------------------------------------------------
FROM node:22-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
# Empty API URL = same origin as the page.
ENV STATIC_EXPORT=1 NEXT_PUBLIC_API_URL="" NEXT_TELEMETRY_DISABLED=1
RUN npm run build

# ---- 2. API + data -----------------------------------------------------------------------------
FROM python:3.12-slim
RUN useradd -m -u 1000 user
WORKDIR /app
ENV PIP_NO_CACHE_DIR=1 PYTHONUNBUFFERED=1

COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install -e ".[api]"

COPY data/docs ./data/docs
COPY --from=web /web/out ./web/out
# Build the synthetic lakehouse into the image; visitors' approvals live only until the app restarts.
RUN copilot setup && chown -R user:user /app

USER user
# Commit the image was built from; reported by /api/status so deploys can be verified.
ARG GIT_SHA=dev
ENV GIT_SHA=${GIT_SHA} \
    HOME=/home/user \
    WEB_DIST=/app/web/out \
    DEMO_MODE=1 \
    COPILOT_BACKEND=duckdb \
    LLM_PROVIDER=databricks \
    LLM_MODEL=databricks-meta-llama-3-3-70b-instruct \
    PORT=7860
EXPOSE 7860
# DATABRICKS_HOST and DATABRICKS_TOKEN come from the host's secrets at run time, never from the image.
CMD ["sh", "-c", "uvicorn copilot.api:app --host 0.0.0.0 --port ${PORT} --proxy-headers --forwarded-allow-ips='*'"]
