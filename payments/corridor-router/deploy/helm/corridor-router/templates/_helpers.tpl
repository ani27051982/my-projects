{{/* Author: Animesh Kumar Dubey */}}

{{- define "corridor.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" }}
{{- end }}

{{- define "corridor.fullname" -}}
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

{{/* Name of a component's objects. Call with (dict "root" $ "component" "payout-api"). */}}
{{- define "corridor.componentName" -}}
{{- printf "%s-%s" (include "corridor.fullname" .root | trunc 45 | trimSuffix "-") .component }}
{{- end }}

{{- define "corridor.releaseSelectorLabels" -}}
app.kubernetes.io/name: {{ include "corridor.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{- define "corridor.labels" -}}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" }}
{{ include "corridor.releaseSelectorLabels" . }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
app.kubernetes.io/part-of: corridor-router
{{- end }}

{{- define "corridor.selectorLabels" -}}
{{ include "corridor.releaseSelectorLabels" .root }}
app.kubernetes.io/component: {{ .component }}
{{- end }}

{{- define "corridor.componentLabels" -}}
{{ include "corridor.labels" .root }}
app.kubernetes.io/component: {{ .component }}
{{- end }}

{{/* Image reference. Call with (dict "root" $ "name" .Values.images.payoutApi). */}}
{{- define "corridor.image" -}}
{{- $v := .root.Values.images }}
{{- if $v.registry }}
{{- printf "%s/%s:%s" (trimSuffix "/" $v.registry) .name ($v.tag | toString) }}
{{- else }}
{{- printf "%s:%s" .name ($v.tag | toString) }}
{{- end }}
{{- end }}

{{- define "corridor.secretName" -}}
{{- default (printf "%s-secrets" (include "corridor.fullname" .)) .Values.secrets.existingSecret }}
{{- end }}

{{- define "corridor.serviceAccountName" -}}
{{- if .Values.serviceAccount.create }}
{{- default (include "corridor.fullname" .) .Values.serviceAccount.name }}
{{- else }}
{{- default "default" .Values.serviceAccount.name }}
{{- end }}
{{- end }}

{{- define "corridor.url" -}}
{{- printf "http://%s:%v" (include "corridor.componentName" (dict "root" .root "component" .component)) .port }}
{{- end }}

{{- define "corridor.jwkSetUri" -}}
{{- default (printf "%s/protocol/openid-connect/certs" (trimSuffix "/" .Values.config.oidc.issuerUri)) .Values.config.oidc.jwkSetUri }}
{{- end }}

{{- define "corridor.tokenUri" -}}
{{- default (printf "%s/protocol/openid-connect/token" (trimSuffix "/" .Values.config.oidc.issuerUri)) .Values.config.oidc.tokenUri }}
{{- end }}

{{/* Kafka settings for the Python workers. Call with the root context. */}}
{{- define "corridor.kafkaEnv" -}}
- {name: KAFKA_BOOTSTRAP_SERVERS, value: {{ .Values.config.kafka.bootstrapServers | quote }}}
- {name: KAFKA_SECURITY_PROTOCOL, value: {{ .Values.config.kafka.securityProtocol | quote }}}
- {name: KAFKA_SASL_MECHANISM, value: {{ .Values.config.kafka.saslMechanism | quote }}}
{{- if .Values.config.kafka.saslFromSecret }}
{{- range $key := list "KAFKA_SASL_USERNAME" "KAFKA_SASL_PASSWORD" }}
- name: {{ $key }}
  valueFrom: {secretKeyRef: {name: {{ include "corridor.secretName" $ }}, key: {{ $key }}}}
{{- end }}
{{- end }}
{{- end }}

{{- define "corridor.otelEnv" -}}
- {name: OTEL_ENABLED, value: {{ .Values.config.otel.enabled | quote }}}
- {name: OTEL_LOGS_ENABLED, value: {{ .Values.config.otel.enabled | quote }}}
{{- if .Values.config.otel.enabled }}
- {name: OTEL_EXPORTER_OTLP_ENDPOINT, value: {{ .Values.config.otel.endpoint | quote }}}
{{- end }}
{{- end }}

{{- define "corridor.redisUrlEnv" -}}
- name: REDIS_URL
{{- if .Values.config.redis.fromSecret }}
  valueFrom: {secretKeyRef: {name: {{ include "corridor.secretName" . }}, key: REDIS_URL}}
{{- else }}
  value: {{ .Values.config.redis.url | quote }}
{{- end }}
{{- end }}

{{/* The same for the Python services, which also need to be told about a Redis's own authority. */}}
{{- define "corridor.redisPythonEnv" -}}
{{ include "corridor.redisUrlEnv" . }}
{{- if .Values.config.redis.ownCertificateAuthority }}
- {name: REDIS_CA_CERT, value: /etc/redis-ca/ca.crt}
{{- end }}
{{- end }}

{{/* The certificate authority of a Redis that has its own: mount and volume. Call with the root context. */}}
{{- define "corridor.redisCaMount" -}}
{{- if .Values.config.redis.ownCertificateAuthority }}
- {name: redis-ca, mountPath: /etc/redis-ca, readOnly: true}
{{- end }}
{{- end }}

{{- define "corridor.redisCaVolume" -}}
{{- if .Values.config.redis.ownCertificateAuthority }}
- name: redis-ca
  secret:
    secretName: {{ include "corridor.secretName" . }}
    items: [{key: REDIS_CA_CERT, path: ca.crt}]
{{- end }}
{{- end }}

{{- define "corridor.clickhouseEnv" -}}
- {name: CLICKHOUSE_URL, value: {{ required "config.clickhouse.url is required" .Values.config.clickhouse.url | quote }}}
- {name: CLICKHOUSE_USER, value: {{ .Values.config.clickhouse.user | quote }}}
- {name: CLICKHOUSE_DATABASE, value: {{ .Values.config.clickhouse.database | quote }}}
- name: CLICKHOUSE_PASSWORD
  valueFrom: {secretKeyRef: {name: {{ include "corridor.secretName" . }}, key: CLICKHOUSE_PASSWORD}}
{{- end }}

{{/* The parts every pod has. Call with the root context. */}}
{{- define "corridor.podDefaults" -}}
serviceAccountName: {{ include "corridor.serviceAccountName" . }}
{{- with .Values.imagePullSecrets }}
imagePullSecrets:
  {{- toYaml . | nindent 2 }}
{{- end }}
securityContext:
  {{- toYaml .Values.podSecurityContext | nindent 2 }}
{{- end }}
