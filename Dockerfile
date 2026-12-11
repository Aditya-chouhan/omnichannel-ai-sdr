FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SDR_DB_PATH=/data/omnichannel_sdr.db

WORKDIR /app

COPY pyproject.toml README.md LICENSE ./
COPY omnichannel_sdr/ ./omnichannel_sdr/

RUN useradd --create-home --shell /bin/bash sdruser && \
    mkdir -p /data && chown -R sdruser:sdruser /data /app

USER sdruser
EXPOSE 8787

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
  CMD python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8787/health').read()"

CMD ["python3", "-m", "omnichannel_sdr", "--db", "/data/omnichannel_sdr.db", "serve", "--host", "0.0.0.0", "--port", "8787"]
