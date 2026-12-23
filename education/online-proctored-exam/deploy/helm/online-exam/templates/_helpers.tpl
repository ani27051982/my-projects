{{/* Author: Animesh Kumar Dubey */}}

{{/* Call these with (dict "root" $ "component" "exam"). Components are gateway, exam, ai and web. */}}
{{- define "online-exam.name" -}}
{{ .root.Release.Name }}-{{ .component }}
{{- end -}}

{{- define "online-exam.selector" -}}
app.kubernetes.io/name: {{ .root.Chart.Name }}
app.kubernetes.io/instance: {{ .root.Release.Name }}
app.kubernetes.io/component: {{ .component }}
{{- end -}}

{{- define "online-exam.labels" -}}
{{ include "online-exam.selector" . }}
app.kubernetes.io/version: {{ .root.Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .root.Release.Service }}
helm.sh/chart: {{ .root.Chart.Name }}-{{ .root.Chart.Version }}
{{- end -}}

{{- define "online-exam.image" -}}
{{- $image := index .root.Values.images .component -}}
image: "{{ $image.repository }}:{{ $image.tag | default .root.Chart.AppVersion }}"
imagePullPolicy: {{ .root.Values.images.pullPolicy }}
{{- end -}}

{{/* What every pod has: no cluster access, no root, and copies spread over zones and nodes. */}}
{{- define "online-exam.pod" -}}
serviceAccountName: {{ .root.Release.Name }}
automountServiceAccountToken: false
enableServiceLinks: false
{{- with .root.Values.imagePullSecrets }}
imagePullSecrets: {{- toYaml . | nindent 2 }}
{{- end }}
securityContext:
  runAsNonRoot: true
  runAsUser: {{ .user }}
  runAsGroup: {{ .user }}
  seccompProfile: {type: RuntimeDefault}
topologySpreadConstraints:
  {{- range tuple "topology.kubernetes.io/zone" "kubernetes.io/hostname" }}
  - topologyKey: {{ . }}
    maxSkew: 1
    whenUnsatisfiable: ScheduleAnyway
    labelSelector:
      matchLabels: {{- include "online-exam.selector" $ | nindent 8 }}
  {{- end }}
{{- end -}}

{{- define "online-exam.containerSecurity" -}}
allowPrivilegeEscalation: false
readOnlyRootFilesystem: true
capabilities: {drop: [ALL]}
{{- end -}}

{{- define "online-exam.scrape" -}}
{{- if .root.Values.metrics.scrapeAnnotations }}
annotations:
  prometheus.io/scrape: "true"
  prometheus.io/port: {{ .port | quote }}
  prometheus.io/path: {{ .path }}
{{- end }}
{{- end -}}

{{- define "online-exam.dns" -}}
ports: [{port: 53, protocol: UDP}, {port: 53, protocol: TCP}]
to: {{- toYaml .Values.networkPolicy.dnsTo | nindent 2 }}
{{- end -}}

{{/* Traces and logs of the Java services. */}}
{{- define "online-exam.telemetry" -}}
{{- with .Values.telemetry.otlpEndpoint -}}
- {name: OTEL_ENABLED, value: "true"}
- {name: OTEL_LOGS_ENABLED, value: "true"}
- {name: OTEL_EXPORTER_OTLP_ENDPOINT, value: {{ . | quote }}}
- {name: TRACE_SAMPLING, value: {{ $.Values.telemetry.traceSampling | quote }}}
{{- end }}
{{- end -}}

{{/* One password for each service, so that one can't write what only the other may. */}}
{{- define "online-exam.kafkaPassword" -}}
valueFrom: {secretKeyRef: {name: {{ .root.Values.secretName }}, key: kafka-{{ .component }}-password}}
{{- end -}}
