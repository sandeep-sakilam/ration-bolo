FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PORT=8000

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /srv
COPY requirements.txt .
# Optional: builds behind a TLS-intercepting proxy pass its CA (base64) as a build arg.
# Empty everywhere else (Railway, CI, judges' machines). Plain RUN: Railway's builder
# accepts no secret mounts.
ARG EXTRA_CA_B64=""
RUN set -e; \
    if [ -n "$EXTRA_CA_B64" ]; then echo "$EXTRA_CA_B64" | base64 -d > /tmp/extra-ca.pem; \
      export PIP_CERT=/tmp/extra-ca.pem; fi; \
    pip install --no-cache-dir -r requirements.txt; \
    rm -f /tmp/extra-ca.pem

# Commit the image is built from (shown on /health and page footers). Railway sets
# RAILWAY_GIT_COMMIT_SHA itself; elsewhere pass --build-arg GIT_SHA=$(git rev-parse HEAD).
ARG GIT_SHA=""
ENV GIT_SHA=${GIT_SHA}

COPY app ./app
COPY packs ./packs
COPY tests/fixtures ./tests/fixtures
RUN mkdir -p /srv/data

EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=5 \
    CMD python -c "import urllib.request,os;urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\",\"8000\")}/health')"
CMD ["sh", "-c", "uvicorn --factory app.main:create_app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'"]
