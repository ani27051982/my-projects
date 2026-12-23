# Author: Animesh Kumar Dubey
# MLflow tracking server at the same version as the Python services' client (services/python/pyproject.toml).
# Runs stored in PostgreSQL, artifacts in MinIO through the S3 API.
FROM python:3.13-slim
ARG MLFLOW_VERSION=3.19.0
# SQLAlchemy 2.1 opens postgresql:// URIs with psycopg 3 (the driver the Python services use too), not psycopg2.
RUN pip install --no-cache-dir "mlflow==${MLFLOW_VERSION}" "psycopg[binary]>=3.2" "boto3>=1.35" \
 && useradd --system --uid 10001 --home-dir /mlflow --create-home mlflow
USER 10001
WORKDIR /mlflow
EXPOSE 5000
HEALTHCHECK --interval=15s --timeout=3s --start-period=20s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:5000/health', timeout=3)"
ENTRYPOINT ["mlflow", "server", "--host", "0.0.0.0", "--port", "5000"]
