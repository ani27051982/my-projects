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

{{/* parentRefs of the release's HTTPRoutes: its own Gateway's listener (when it creates one) and any extra parents. */}}
{{- define "crewops.parentRefs" -}}
{{- $g := .root.Values.gatewayApi -}}
{{- if $g.createGateway }}
- name: {{ .root.Release.Name }}
  sectionName: {{ .listener }}
{{- end }}
{{- range $g.parentRefs }}
- {{- toYaml . | nindent 2 }}
{{- end }}
{{- end -}}

{{/* The OTLP endpoint the services use: the release's own collector when it runs one. */}}
{{- define "crewops.otlpEndpoint" -}}
{{- if .Values.observability.otelCollector.enabled -}}
{{- printf "http://%s-otel-collector:4318" .Release.Name -}}
{{- else -}}
{{- .Values.config.otlpEndpoint -}}
{{- end -}}
{{- end -}}

{{/* The Kafka password from the runtime Secret, for user and password sign-in; Java takes both in one JAAS line. */}}
{{- define "crewops.kafkaPasswordEnv" -}}
{{- $k := .root.Values.config.kafka -}}
{{- if and $k.saslMechanism (ne $k.saslMechanism "AWS_MSK_IAM") }}
- name: KAFKA_SASL_PASSWORD
  valueFrom: {secretKeyRef: {name: {{ .root.Values.runtimeSecret.name }}, key: kafka-sasl-password}}
{{- if eq .kind "java" }}
{{- $module := ternary "scram.ScramLoginModule" "plain.PlainLoginModule" (hasPrefix "SCRAM" $k.saslMechanism) }}
- name: SPRING_KAFKA_PROPERTIES_SASL_JAAS_CONFIG
  value: {{ printf "org.apache.kafka.common.security.%s required username=\"%s\" password=\"$(KAFKA_SASL_PASSWORD)\";" $module $k.saslUsername | squote }}
{{- end }}
{{- end }}
{{- end -}}

{{/* True ("true") when vLLM runs behind an InferencePool (two or more replicas). */}}
{{- define "crewops.inferencePool" -}}
{{- if and .Values.vllm.enabled .Values.vllm.inferencePool.enabled (gt (int .Values.vllm.replicas) 1) -}}true{{- end -}}
{{- end -}}
