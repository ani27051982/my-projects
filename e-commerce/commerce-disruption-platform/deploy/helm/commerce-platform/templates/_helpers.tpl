{{/* Author: Animesh Kumar Dubey */}}

{{- define "commerce-platform.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" }}
{{- end }}

{{- define "commerce-platform.fullname" -}}
{{- if .Values.fullnameOverride }}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- $name := default .Chart.Name .Values.nameOverride }}
{{- if contains $name .Release.Name }}
{{- .Release.Name | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- printf "%s-%s" .Release.Name $name | trunc 63 | trimSuffix "-" }}
{{- end }}
{{- end }}
{{- end }}

{{- define "commerce-platform.chart" -}}
{{- printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/* Name of a component's objects. Call with (dict "root" $ "component" "api-java"). */}}
{{- define "commerce-platform.componentName" -}}
{{- printf "%s-%s" (include "commerce-platform.fullname" .root | trunc 48 | trimSuffix "-") .component }}
{{- end }}

{{/* Labels shared by every object of the release. */}}
{{- define "commerce-platform.releaseSelectorLabels" -}}
app.kubernetes.io/name: {{ include "commerce-platform.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{- define "commerce-platform.labels" -}}
helm.sh/chart: {{ include "commerce-platform.chart" . }}
{{ include "commerce-platform.releaseSelectorLabels" . }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
app.kubernetes.io/part-of: commerce-platform
{{- end }}

{{/* Selector labels of one component. Call with (dict "root" $ "component" "api-java"). */}}
{{- define "commerce-platform.selectorLabels" -}}
{{ include "commerce-platform.releaseSelectorLabels" .root }}
app.kubernetes.io/component: {{ .component }}
{{- end }}

{{- define "commerce-platform.componentLabels" -}}
{{ include "commerce-platform.labels" .root }}
app.kubernetes.io/component: {{ .component }}
{{- end }}

{{- define "commerce-platform.image" -}}
{{- printf "%s:%s" .image.repository (default .root.Chart.AppVersion .image.tag | toString) }}
{{- end }}

{{- define "commerce-platform.secretName" -}}
{{- default (printf "%s-secrets" (include "commerce-platform.fullname" .)) .Values.secrets.existingSecret }}
{{- end }}

{{- define "commerce-platform.jdbcUrl" -}}
{{- if .Values.config.jdbcUrl }}
{{- .Values.config.jdbcUrl }}
{{- else }}
{{- with .Values.config.database }}
{{- printf "jdbc:postgresql://%s:%v/%s" .host .port .name }}
{{- end }}
{{- end }}
{{- end }}

{{- define "commerce-platform.jwkSetUri" -}}
{{- default (printf "%s/protocol/openid-connect/certs" (trimSuffix "/" .Values.config.oidc.issuerUri)) .Values.config.oidc.jwkSetUri }}
{{- end }}

{{- define "commerce-platform.agentServiceUrl" -}}
{{- default (printf "http://%s:%v" (include "commerce-platform.componentName" (dict "root" . "component" "agent-service")) .Values.agentService.service.port) .Values.apiJava.agentServiceUrl }}
{{- end }}

{{/*
Service account of a component. Call with (dict "root" $ "component" "api-java" "sa" .serviceAccount).
Empty when the component neither creates one nor names one (the namespace default is used).
*/}}
{{- define "commerce-platform.serviceAccountName" -}}
{{- $sa := .sa | default dict }}
{{- if $sa.create }}
{{- default (include "commerce-platform.componentName" (dict "root" .root "component" .component)) $sa.name }}
{{- else }}
{{- $sa.name | default "" }}
{{- end }}
{{- end }}

{{/* In-release vLLM endpoint (OpenAI-compatible, so it ends in /v1). */}}
{{- define "commerce-platform.vllmBaseUrl" -}}
{{- printf "http://%s:%v/v1" (include "commerce-platform.componentName" (dict "root" . "component" "vllm")) .Values.vllm.service.port }}
{{- end }}

{{/* In-release MLflow tracking server. */}}
{{- define "commerce-platform.mlflowTrackingUri" -}}
{{- printf "http://%s:%v" (include "commerce-platform.componentName" (dict "root" . "component" "mlflow")) .Values.mlflow.service.port }}
{{- end }}

{{/*
REDIS_URL env entry: from the Secret when config.redisUrlSecretKey is set (URLs that carry a
password, e.g. Azure Managed Redis), otherwise the plain config.redisUrl value.
*/}}
{{- define "commerce-platform.redisUrlEnv" -}}
- name: REDIS_URL
{{- if .Values.config.redisUrlSecretKey }}
  valueFrom:
    secretKeyRef:
      name: {{ include "commerce-platform.secretName" . }}
      key: {{ .Values.config.redisUrlSecretKey }}
{{- else }}
  value: {{ .Values.config.redisUrl | quote }}
{{- end }}
{{- end }}

{{- define "commerce-platform.tokenUri" -}}
{{- default (printf "%s/protocol/openid-connect/token" (trimSuffix "/" .Values.config.oidc.issuerUri)) .Values.config.oidc.tokenUri }}
{{- end }}

{{/* Address of a component inside the release. Call with (dict "root" $ "component" "x" "port" 8000). */}}
{{- define "commerce-platform.url" -}}
{{- printf "http://%s:%v" (include "commerce-platform.componentName" (dict "root" .root "component" .component)) .port }}
{{- end }}

{{/* One variable from the release's Secret. Call with (dict "root" $ "name" "X" "optional" false). */}}
{{- define "commerce-platform.secretEnv" -}}
- name: {{ .name }}
  valueFrom:
    secretKeyRef:
      name: {{ include "commerce-platform.secretName" .root }}
      key: {{ .key | default .name }}
      {{- if .optional }}
      optional: true
      {{- end }}
{{- end }}

{{/* Traces, metrics and logs go to one collector. Nothing scrapes the pods. */}}
{{- define "commerce-platform.otelEnv" -}}
{{- with .Values.config.otelExporterOtlpEndpoint }}
- {name: OTEL_ENABLED, value: "true"}
- {name: OTEL_LOGS_ENABLED, value: "true"}
- {name: OTEL_EXPORTER_OTLP_ENDPOINT, value: {{ . | quote }}}
{{- end }}
{{- end }}

{{- define "commerce-platform.oidcEnv" -}}
- {name: OIDC_ISSUER_URI, value: {{ .Values.config.oidc.issuerUri | quote }}}
- {name: OIDC_JWK_SET_URI, value: {{ include "commerce-platform.jwkSetUri" . | quote }}}
{{- end }}

{{/* DATABASE_URL for the Python parts. Kubernetes expands $(VAR), so the password stays in the
     Secret; one with URL-reserved characters must be stored URL-encoded. */}}
{{- define "commerce-platform.databaseUrlEnv" -}}
{{- $db := .Values.config.database }}
- {name: DATABASE_USER, value: {{ $db.user | quote }}}
{{ include "commerce-platform.secretEnv" (dict "root" . "name" "DATABASE_PASSWORD") }}
- name: DATABASE_URL
  value: {{ printf "postgresql://$(DATABASE_USER):$(DATABASE_PASSWORD)@%s:%v/%s%s" $db.host $db.port $db.name (ternary (printf "?sslmode=%s" $db.sslMode) "" (ne $db.sslMode "")) | quote }}
{{- end }}

{{/* The AI gateway, which holds the providers' keys and decides which model answers. */}}
{{- define "commerce-platform.aiGatewayUrl" -}}
{{- if eq .Values.aiGateway.mode "controller" }}
{{- printf "http://%s.%s/v1" (include "commerce-platform.componentName" (dict "root" . "component" "ai-gateway")) .Values.aiGateway.controller.envoyNamespace }}
{{- else }}
{{- printf "%s/v1" (include "commerce-platform.url" (dict "root" . "component" "ai-gateway" "port" 1975)) }}
{{- end }}
{{- end }}

{{/* What the agent service, the workers and the evaluation need to search and to score. */}}
{{- define "commerce-platform.knowledgeEnv" -}}
{{- $ai := .Values.ai }}
- {name: QDRANT_URL, value: {{ .Values.config.qdrantUrl | quote }}}
- {name: QDRANT_COLLECTION, value: {{ $ai.collection | quote }}}
- {name: EMBEDDING_PROVIDER, value: {{ $ai.embedding.provider | quote }}}
- {name: EMBEDDING_BASE_URL, value: {{ include "commerce-platform.aiGatewayUrl" . | quote }}}
- {name: EMBEDDING_MODEL, value: {{ $ai.embedding.model | quote }}}
- {name: EMBEDDING_DIMENSION, value: {{ $ai.embedding.dimension | quote }}}
- {name: EMBEDDING_DEVICE, value: {{ $ai.embedding.device | quote }}}
- {name: RERANKER, value: {{ $ai.reranker | quote }}}
- {name: RISK_MODEL_URI, value: {{ $ai.riskModelUri | quote }}}
- {name: FORECAST_MODEL_URI, value: {{ $ai.forecastModelUri | quote }}}
- {name: REQUEST_TIMEOUT_SECONDS, value: {{ $ai.requestTimeoutSeconds | quote }}}
{{- with (default (ternary (include "commerce-platform.mlflowTrackingUri" .) "" .Values.mlflow.enabled) $ai.mlflowTrackingUri) }}
- {name: MLFLOW_TRACKING_URI, value: {{ . | quote }}}
- {name: MLFLOW_DISABLE_TELEMETRY, value: "true"}
{{- end }}
{{- if $ai.modelCache.enabled }}
- {name: HF_HOME, value: {{ $ai.modelCache.mountPath | quote }}}
{{- end }}
{{- end }}

{{/* The language models of the agents. */}}
{{- define "commerce-platform.modelEnv" -}}
{{- $llm := .Values.ai.llm }}
- {name: LLM_PROVIDER, value: {{ $llm.provider | quote }}}
- {name: LLM_BASE_URL, value: {{ include "commerce-platform.aiGatewayUrl" . | quote }}}
- {name: LLM_MODEL, value: {{ $llm.model | quote }}}
- {name: LLM_BACKUP_MODEL, value: {{ $llm.backupModel | quote }}}
- {name: LLM_BACKUP_PROVIDER, value: "openai"}
{{- if eq $llm.provider "vllm" }}
- {name: VLLM_BASE_URL, value: {{ default (include "commerce-platform.vllmBaseUrl" .) $llm.vllmBaseUrl | quote }}}
{{- end }}
{{- end }}

{{/* Service account of the Python parts, shared because they use the same data. */}}
{{- define "commerce-platform.agentsAccount" -}}
{{- include "commerce-platform.serviceAccountName" (dict "root" . "component" "agent-service" "sa" .Values.agentService.serviceAccount) }}
{{- end }}
