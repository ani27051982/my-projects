# Author: Animesh Kumar Dubey
# AI risk service. Serving needs NumPy only, so neither PyTorch nor scikit-learn is installed.
# EMBEDDING_MODEL needs one more package: --build-arg EXTRAS=[vector]. It is large and brings PyTorch.
FROM python:3.12-slim AS build
ARG EXTRAS=""
WORKDIR /build
COPY pyproject.toml README.md ./
COPY src ./src
COPY models ./models
COPY policies ./policies
RUN pip wheel --no-cache-dir --wheel-dir /wheels ".${EXTRAS}"

FROM python:3.12-slim
ARG EXTRAS=""
# The base image is rebuilt less often than Debian fixes its packages.
RUN apt-get update && apt-get upgrade -y && rm -rf /var/lib/apt/lists/*
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MODEL_PATH=/app/models/risk_model.json \
    POLICY_DIR=/app/policies
WORKDIR /app
COPY --from=build /wheels /wheels
RUN pip install --no-cache-dir --no-index --find-links=/wheels "online-proctored-exam${EXTRAS}" \
    && rm -r /wheels \
    && useradd --create-home --uid 10001 appuser
COPY models ./models
COPY policies ./policies
USER 10001
EXPOSE 8081
HEALTHCHECK --interval=10s --timeout=3s --start-period=15s --retries=5 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8081/health/live', timeout=2)"
CMD ["uvicorn", "ai_risk.app:app", "--host", "0.0.0.0", "--port", "8081"]
