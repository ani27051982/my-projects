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
