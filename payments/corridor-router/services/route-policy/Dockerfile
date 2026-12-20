# Author: Animesh Kumar Dubey
# Serving image: NumPy or ONNX Runtime inference, no PyTorch unless WITH_HF=true.
FROM python:3.12-slim

ARG WITH_HF=false
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    MODEL_PATH=/app/models/policy.npz \
    HF_HOME=/app/.cache/huggingface \
    MLFLOW_DISABLE_TELEMETRY=true

WORKDIR /app
COPY requirements.txt requirements-hf.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && if [ "$WITH_HF" = "true" ]; then \
         pip install --no-cache-dir -r requirements-hf.txt \
           --extra-index-url https://download.pytorch.org/whl/cpu; \
       fi \
    && useradd --create-home --uid 10001 appuser \
    && mkdir -p /app/.cache && chown 10001 /app/.cache

COPY app ./app
COPY models ./models
USER 10001
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --retries=5 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz')"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
