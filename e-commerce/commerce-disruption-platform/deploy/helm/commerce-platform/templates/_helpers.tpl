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

{{/*
Optional AI/ML settings of the agent service. Each variable is set only when its value (or the
in-release vLLM / MLflow it defaults to) is configured, so the service's own defaults apply
otherwise.
*/}}
{{- define "commerce-platform.agentAiEnv" -}}
{{- $ai := .Values.agentService.ai | default dict }}
{{- with $ai.llmProvider }}
- name: LLM_PROVIDER
  value: {{ . | quote }}
{{- end }}
{{- $vllmBaseUrl := $ai.vllmBaseUrl }}
{{- if and (not $vllmBaseUrl) (eq ($ai.llmProvider | default "") "vllm") .Values.vllm.enabled }}
{{- $vllmBaseUrl = include "commerce-platform.vllmBaseUrl" . }}
{{- end }}
{{- with $vllmBaseUrl }}
- name: VLLM_BASE_URL
  value: {{ . | quote }}
{{- end }}
{{- with $ai.embeddingProvider }}
- name: EMBEDDING_PROVIDER
  value: {{ . | quote }}
{{- end }}
{{- with $ai.embeddingDevice }}
- name: EMBEDDING_DEVICE
  value: {{ . | quote }}
{{- end }}
{{- with $ai.triageProvider }}
- name: TRIAGE_PROVIDER
  value: {{ . | quote }}
{{- end }}
{{- with $ai.triageModel }}
- name: TRIAGE_MODEL
  value: {{ . | quote }}
{{- end }}
{{- $mlflowUri := $ai.mlflowTrackingUri }}
{{- if and (not $mlflowUri) .Values.mlflow.enabled }}
{{- $mlflowUri = include "commerce-platform.mlflowTrackingUri" . }}
{{- end }}
{{- with $mlflowUri }}
- name: MLFLOW_TRACKING_URI
  value: {{ . | quote }}
- name: MLFLOW_DISABLE_TELEMETRY
  value: "true"
{{- end }}
{{- with $ai.riskModelUri }}
- name: RISK_MODEL_URI
  value: {{ . | quote }}
{{- end }}
{{- if (.Values.agentService.modelCache).enabled }}
- name: HF_HOME
  value: {{ .Values.agentService.modelCache.mountPath | quote }}
{{- end }}
{{- end }}
