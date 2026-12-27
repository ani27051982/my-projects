# syntax=docker/dockerfile:1.7
# Author: Animesh Kumar Dubey
#
# CrewOps Python services (CPU). One image runs every Python service: `crewops serve <service>`.
# Build from the project folder (aviation/crewops), because the image needs contracts/ and rules/ too:
#
#   docker build -f services/python/Dockerfile -t crewops-python:1.0.0 .
#   docker run --rm -p 8080:8080 crewops-python:1.0.0 forecaster
#
# BuildKit picks up services/python/Dockerfile.dockerignore for this build automatically.
# Services: ingest, graph-builder, notam, forecaster, risk, solver, briefing. Every one listens on $PORT (8080 here).
# For the ml-pipeline jobs (Airflow): --entrypoint python ... -m crewops.ml.cli train|backtest|gate|register

ARG PYTHON_IMAGE=python:3.13-slim

FROM ${PYTHON_IMAGE} AS build
# CPU-only PyTorch wheel. PyPI's Linux x86-64 torch wheel depends on the CUDA 13 libraries (several GB), so the
# CPU wheel comes from PyTorch's own package index; set TORCH_INDEX_URL=https://pypi.org/simple to use PyPI.
ARG TORCH_VERSION=2.15.0
ARG TORCH_INDEX_URL=https://download.pytorch.org/whl/cpu
# mlflow (models:/ URIs) and Ray Tune; set EXTRAS="" for a smaller serving-only image without MLflow. An image for a
# cloud needs EXTRAS=mlops,otel,cloud: the lake on object storage and the sign-in to Amazon MSK.
ARG EXTRAS=mlops,otel
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PYTHONDONTWRITEBYTECODE=1
RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH
RUN pip install --upgrade pip setuptools wheel \
 && pip install --index-url "${TORCH_INDEX_URL}" "torch==${TORCH_VERSION}"
WORKDIR /build
COPY services/python/pyproject.toml ./pyproject.toml
COPY services/python/src ./src
# Ray's wheel carries ray/jars (its Java worker and an older Jackson and Guava inside one jar). Ray starts Java workers
# only when a JVM is on the PATH and this image has none, so the jars could never run here; they are left out.
# torch is already satisfied (2.15.0+cpu matches ==2.15.0), so this does not pull the CUDA build
RUN if [ -n "${EXTRAS}" ]; then pip install ".[${EXTRAS}]"; else pip install .; fi \
 && rm -rf /opt/venv/lib/python*/site-packages/ray/jars \
 && python -c "import crewops.cli"

FROM ${PYTHON_IMAGE} AS runtime
LABEL org.opencontainers.image.title="crewops-python" \
      org.opencontainers.image.description="CrewOps Python services: ingest, graph builder, NOTAM, delay forecaster, risk, solver, briefing" \
      org.opencontainers.image.authors="Animesh Kumar Dubey" \
      org.opencontainers.image.licenses="MIT"
RUN apt-get update \
 && apt-get install -y --no-install-recommends libgomp1 \
 && rm -rf /var/lib/apt/lists/* \
 && groupadd --system --gid 10001 crewops \
 && useradd --system --uid 10001 --gid crewops --home-dir /opt/crewops --shell /usr/sbin/nologin crewops
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    CREWOPS_HOME=/opt/crewops \
    HOST=0.0.0.0 \
    PORT=8080 \
    LAKE_URI=/tmp/crewops-lake \
    MLFLOW_DISABLE_TELEMETRY=true \
    DO_NOT_TRACK=true \
    MLFLOW_ALLOW_FILE_STORE=true \
    MLFLOW_DISABLE_AGENT_HINT=1
COPY --from=build /opt/venv /opt/venv
COPY contracts /opt/crewops/contracts
COPY rules /opt/crewops/rules
COPY ml/data /opt/crewops/ml/data
RUN mkdir -p /opt/crewops/ml/mlruns /opt/crewops/ml/results /opt/crewops/ml/artifacts /tmp/crewops-lake \
 && chown -R 10001:10001 /opt/crewops/ml /tmp/crewops-lake
WORKDIR /opt/crewops
USER 10001:10001
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=90s --retries=3 \
  CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.environ.get('PORT', '8080') + '/health/live', timeout=4)"]
ENTRYPOINT ["crewops", "serve"]
CMD ["--help"]

# The orchestrator (Compose profile airflow; docker build --target airflow): the same image with Airflow in a virtual
# environment of its own, because the two need different versions of the same libraries. The tasks of the DAGs run in
# the crewops environment (CREWOPS_PYTHON). A build without --target leaves this stage out.
FROM runtime AS airflow
ARG AIRFLOW_VERSION=3.4.1
USER root
RUN python -m venv /opt/airflow-venv \
 && /opt/airflow-venv/bin/pip install --no-cache-dir "apache-airflow[postgres]==${AIRFLOW_VERSION}" \
      --constraint "https://raw.githubusercontent.com/apache/airflow/constraints-${AIRFLOW_VERSION}/constraints-3.13.txt" \
 && mkdir -p /opt/airflow && chown 10001:10001 /opt/airflow
ENV PATH=/opt/airflow-venv/bin:$PATH \
    AIRFLOW_HOME=/opt/airflow \
    CREWOPS_PYTHON=/opt/venv/bin/python
USER 10001:10001
HEALTHCHECK NONE
ENTRYPOINT ["airflow"]
CMD ["standalone"]

# The services' image is the last stage, so it is what a plain build gives.
FROM runtime
