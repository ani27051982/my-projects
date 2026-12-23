{{/* Author: Animesh Kumar Dubey */}}
{{/*
A Deployment with its Service, autoscaler and disruption budget. Call with a dict:
  root, component, spec (the component's values), env (rendered text), ports (list of name/port),
  and optionally command, account, cache (mount the model cache), annotations, securityContext,
  podSecurityContext, volumes, mounts, grace.
*/}}
{{- define "commerce-platform.workload" -}}
{{- $ctx := dict "root" .root "component" .component }}
{{- $spec := .spec }}
{{- $image := .image | default $spec.image }}
apiVersion: apps/v1
kind: Deployment
metadata:
  name: {{ include "commerce-platform.componentName" $ctx }}
  labels:
    {{- include "commerce-platform.componentLabels" $ctx | nindent 4 }}
spec:
  {{- if not ($spec.autoscaling).enabled }}
  replicas: {{ $spec.replicaCount | default 1 }}
  {{- end }}
  selector:
    matchLabels:
      {{- include "commerce-platform.selectorLabels" $ctx | nindent 6 }}
  template:
    metadata:
      labels:
        {{- include "commerce-platform.componentLabels" $ctx | nindent 8 }}
        {{- with $spec.podLabels }}
        {{- toYaml . | nindent 8 }}
        {{- end }}
      {{- with merge (dict) ($spec.podAnnotations | default dict) (.annotations | default dict) }}
      annotations:
        {{- toYaml . | nindent 8 }}
      {{- end }}
    spec:
      {{- include "commerce-platform.podSpec" . | nindent 6 }}
      {{- with .grace }}
      terminationGracePeriodSeconds: {{ . }}
      {{- end }}
      containers:
        - name: {{ .component }}
          image: {{ include "commerce-platform.image" (dict "root" .root "image" $image) | quote }}
          imagePullPolicy: {{ $image.pullPolicy | default "IfNotPresent" }}
          {{- with .command }}
          command: {{ toJson . }}
          {{- end }}
          {{- with .args }}
          args: {{ toJson . }}
          {{- end }}
          {{- with .ports }}
          ports:
            {{- range . }}
            - {name: {{ .name }}, containerPort: {{ .port }}, protocol: TCP}
            {{- end }}
          {{- end }}
          env:
            {{- .env | trim | nindent 12 }}
            {{- with $spec.extraEnv }}
            {{- toYaml . | nindent 12 }}
            {{- end }}
          {{- range $probe := list "startupProbe" "livenessProbe" "readinessProbe" }}
          {{- with index $spec $probe }}
          {{ $probe }}:
            {{- toYaml . | nindent 12 }}
          {{- end }}
          {{- end }}
          resources:
            {{- toYaml $spec.resources | nindent 12 }}
          securityContext:
            {{- toYaml (.securityContext | default .root.Values.containerSecurityContext) | nindent 12 }}
          volumeMounts:
            {{- include "commerce-platform.mounts" . | nindent 12 }}
{{- if .ports }}
---
apiVersion: v1
kind: Service
metadata:
  name: {{ include "commerce-platform.componentName" $ctx }}
  labels:
    {{- include "commerce-platform.componentLabels" $ctx | nindent 4 }}
  {{- with ($spec.service).annotations }}
  annotations:
    {{- toYaml . | nindent 4 }}
  {{- end }}
spec:
  selector:
    {{- include "commerce-platform.selectorLabels" $ctx | nindent 4 }}
  ports:
    {{- range .ports }}
    - {name: {{ .name }}, port: {{ .port }}, targetPort: {{ .name }}, protocol: TCP}
    {{- end }}
{{- end }}
{{- if ($spec.autoscaling).enabled }}
---
apiVersion: autoscaling/v2
kind: HorizontalPodAutoscaler
metadata:
  name: {{ include "commerce-platform.componentName" $ctx }}
  labels:
    {{- include "commerce-platform.componentLabels" $ctx | nindent 4 }}
spec:
  scaleTargetRef:
    apiVersion: apps/v1
    kind: Deployment
    name: {{ include "commerce-platform.componentName" $ctx }}
  minReplicas: {{ $spec.autoscaling.minReplicas }}
  maxReplicas: {{ $spec.autoscaling.maxReplicas }}
  metrics:
    - type: Resource
      resource:
        name: cpu
        target:
          type: Utilization
          averageUtilization: {{ $spec.autoscaling.targetCPUUtilizationPercentage }}
{{- end }}
{{- if ($spec.pdb).enabled }}
---
apiVersion: policy/v1
kind: PodDisruptionBudget
metadata:
  name: {{ include "commerce-platform.componentName" $ctx }}
  labels:
    {{- include "commerce-platform.componentLabels" $ctx | nindent 4 }}
spec:
  minAvailable: {{ $spec.pdb.minAvailable }}
  selector:
    matchLabels:
      {{- include "commerce-platform.selectorLabels" $ctx | nindent 6 }}
{{- end }}
{{- end }}

{{/* What every pod of the chart has in common, jobs included. */}}
{{- define "commerce-platform.podSpec" -}}
automountServiceAccountToken: false
# Variables like REDIS_PORT for every Service would only confuse the programs.
enableServiceLinks: false
{{- with .account }}
serviceAccountName: {{ . }}
{{- end }}
{{- with .root.Values.imagePullSecrets }}
imagePullSecrets:
  {{- toYaml . | nindent 2 }}
{{- end }}
securityContext:
  {{- toYaml (.podSecurityContext | default .root.Values.podSecurityContext) | nindent 2 }}
{{- range $key := list "nodeSelector" "affinity" "tolerations" }}
{{- with index $.spec $key }}
{{ $key }}:
  {{- toYaml . | nindent 2 }}
{{- end }}
{{- end }}
volumes:
  # The root file system is read-only.
  - {name: tmp, emptyDir: {sizeLimit: 512Mi}}
  {{- if and .cache .root.Values.ai.modelCache.enabled }}
  - {name: models, emptyDir: {sizeLimit: {{ .root.Values.ai.modelCache.sizeLimit }}}}
  {{- end }}
  {{- with .volumes }}
  {{- toYaml . | nindent 2 }}
  {{- end }}
{{- end }}

{{- define "commerce-platform.mounts" -}}
- {name: tmp, mountPath: /tmp}
{{- if and .cache .root.Values.ai.modelCache.enabled }}
- {name: models, mountPath: {{ .root.Values.ai.modelCache.mountPath }}}
{{- end }}
{{- with .mounts }}
{{ toYaml . }}
{{- end }}
{{- end }}
