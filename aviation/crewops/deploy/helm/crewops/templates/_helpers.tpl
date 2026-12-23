{{/* Author: Animesh Kumar Dubey */}}

{{/* Resource name of one component: <release>-<component>, at most 63 characters. */}}
{{- define "crewops.name" -}}
{{- printf "%s-%s" .root.Release.Name .component | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{- define "crewops.selector" -}}
app.kubernetes.io/name: {{ .component }}
app.kubernetes.io/instance: {{ .root.Release.Name }}
{{- end -}}

{{- define "crewops.labels" -}}
{{ include "crewops.selector" . }}
app.kubernetes.io/part-of: crewops
app.kubernetes.io/version: {{ .root.Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .root.Release.Service }}
helm.sh/chart: {{ printf "%s-%s" .root.Chart.Name .root.Chart.Version }}
{{- end -}}

{{/* registry/repository:tag, where an empty tag means the chart's appVersion. */}}
{{- define "crewops.image" -}}
{{- $registry := .root.Values.global.imageRegistry -}}
{{- $tag := .image.tag | default .root.Values.global.imageTag | default .root.Chart.AppVersion -}}
{{- if $registry -}}
{{- printf "%s/%s:%s" $registry .image.repository $tag -}}
{{- else -}}
{{- printf "%s:%s" .image.repository $tag -}}
{{- end -}}
{{- end -}}

{{/* Health and metrics paths by language. */}}
{{- define "crewops.livePath" -}}
{{- if eq .kind "java" -}}/actuator/health/liveness{{- else if eq .kind "python" -}}/health/live{{- else -}}/healthz{{- end -}}
{{- end -}}
{{- define "crewops.readyPath" -}}
{{- if eq .kind "java" -}}/actuator/health/readiness{{- else if eq .kind "python" -}}/health/ready{{- else -}}/healthz{{- end -}}
{{- end -}}
{{- define "crewops.metricsPath" -}}
{{- if eq .kind "java" -}}/actuator/prometheus{{- else -}}/metrics{{- end -}}
{{- end -}}
