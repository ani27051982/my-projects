{{/* Author: Animesh Kumar Dubey */}}
{{/* HPA and PDB for a component. Call with (dict "root" $ "component" "x" "spec" .Values.x "kind" "Deployment"). */}}
{{- define "corridor.scaling" -}}
{{- $ctx := dict "root" .root "component" .component }}
{{- if .spec.autoscaling.enabled }}
---
apiVersion: autoscaling/v2
kind: HorizontalPodAutoscaler
metadata:
  name: {{ include "corridor.componentName" $ctx }}
  labels:
    {{- include "corridor.componentLabels" $ctx | nindent 4 }}
spec:
  scaleTargetRef:
    apiVersion: apps/v1
    kind: {{ .kind | default "Deployment" }}
    name: {{ include "corridor.componentName" $ctx }}
  minReplicas: {{ .spec.autoscaling.minReplicas }}
  maxReplicas: {{ .spec.autoscaling.maxReplicas }}
  metrics:
    - type: Resource
      resource:
        name: cpu
        target:
          type: Utilization
          averageUtilization: {{ .spec.autoscaling.targetCPUUtilizationPercentage }}
{{- end }}
{{- if .spec.podDisruptionBudget.enabled }}
---
apiVersion: policy/v1
kind: PodDisruptionBudget
metadata:
  name: {{ include "corridor.componentName" $ctx }}
  labels:
    {{- include "corridor.componentLabels" $ctx | nindent 4 }}
spec:
  minAvailable: {{ .spec.podDisruptionBudget.minAvailable }}
  selector:
    matchLabels:
      {{- include "corridor.selectorLabels" $ctx | nindent 6 }}
{{- end }}
{{- end }}
