# Author: Animesh Kumar Dubey
FROM python:3.12-slim

# INSTALL_ML=true adds the optional open-model and MLflow stack (CPU-only torch) for the Hugging
# Face embeddings, triage and reranker, models from the registry, and the training commands.
ARG INSTALL_ML=false

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app
COPY requirements.txt requirements-ml.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && if [ "$INSTALL_ML" = "true" ]; then \
        pip install --no-cache-dir -r requirements-ml.txt \
            --extra-index-url https://download.pytorch.org/whl/cpu; \
    fi \
    && useradd --create-home --uid 10001 appuser

COPY app ./app
USER 10001
EXPOSE 8000
HEALTHCHECK --interval=5s --timeout=3s --retries=20 CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://localhost:8000/health/live')"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
