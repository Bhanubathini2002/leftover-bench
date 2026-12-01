FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app

COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install . && useradd --create-home --uid 10001 lb && mkdir -p /data && chown lb /data

USER lb
ENV LB_DB_PATH=/data/leftover-bench.db LB_PAYOUT_JOURNAL=/data/payouts.jsonl
VOLUME ["/data"]
EXPOSE 8787

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8787/health').status==200 else 1)"

CMD ["leftover-bench", "server", "--host", "0.0.0.0", "--port", "8787"]
