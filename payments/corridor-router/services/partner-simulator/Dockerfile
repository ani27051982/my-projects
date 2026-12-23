# Author: Animesh Kumar Dubey
# Simulated payout partners. Mutual TLS is on when TLS_CERT is set.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt && useradd --create-home --uid 10001 appuser
COPY app ./app
USER 10001
EXPOSE 8090
CMD ["python", "-m", "app.main"]
