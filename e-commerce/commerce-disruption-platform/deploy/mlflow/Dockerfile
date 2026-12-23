# Author: Animesh Kumar Dubey
# MLflow tracking server image for the cloud deployments: the official image plus the PostgreSQL
# driver (backend store) and the object-storage SDKs for S3, Azure Blob Storage and GCS
# (artifact store). Build and push it as <registry>/commerce/mlflow (see docs/07-cloud-deployment.md).
FROM ghcr.io/mlflow/mlflow:v3.19.0

RUN apt-get update && apt-get upgrade -y && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir --upgrade "setuptools>=84" "wheel>=0.46.2" && pip install --no-cache-dir \
      "psycopg2-binary>=2.9,<3" \
      "boto3>=1.35,<2" \
      "azure-storage-blob>=12.20,<13" \
      "azure-identity>=1.17,<2" \
      "google-cloud-storage>=2.18,<4"

# The chart runs the server as UID 10001 with a read-only root filesystem and HOME=/tmp.
USER 10001
EXPOSE 5000
