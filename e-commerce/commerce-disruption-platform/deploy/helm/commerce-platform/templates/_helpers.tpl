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
