{{/* Author: Animesh Kumar Dubey */}}
{{/* The environment of each component. */}}

{{- define "commerce-platform.agentServiceEnv" -}}
{{- $v := .Values.agentService }}
{{ include "commerce-platform.oidcEnv" . }}
{{ include "commerce-platform.knowledgeEnv" . }}
- {name: TRIAGE_PROVIDER, value: {{ .Values.ai.triageProvider | quote }}}
- {name: SEED_SAMPLE_KNOWLEDGE, value: {{ $v.seedSampleKnowledge | quote }}}
- {name: SEED_TENANT, value: {{ $v.seedTenant | quote }}}
{{ include "commerce-platform.otelEnv" . }}
{{- end }}

{{- define "commerce-platform.workerEnv" -}}
{{- $v := .Values.investigationWorker }}
{{ include "commerce-platform.databaseUrlEnv" . }}
{{ include "commerce-platform.redisUrlEnv" . }}
- {name: KAFKA_BOOTSTRAP_SERVERS, value: {{ .Values.config.kafka.bootstrapServers | quote }}}
- {name: KAFKA_SECURITY_PROTOCOL, value: {{ .Values.config.kafka.securityProtocol | quote }}}
- {name: KAFKA_SASL_MECHANISM, value: {{ .Values.config.kafka.saslMechanism | quote }}}
{{- if .Values.config.kafka.saslFromSecret }}
{{ include "commerce-platform.secretEnv" (dict "root" . "name" "KAFKA_SASL_USERNAME") }}
{{ include "commerce-platform.secretEnv" (dict "root" . "name" "KAFKA_SASL_PASSWORD") }}
{{- end }}
{{ include "commerce-platform.knowledgeEnv" . }}
{{ include "commerce-platform.modelEnv" . }}
- {name: INVESTIGATIONS_AT_ONCE, value: {{ $v.investigationsAtOnce | quote }}}
- {name: TOKENS_PER_TENANT_HOUR, value: {{ $v.tokensPerTenantHour | int64 | quote }}}
- {name: MAX_AGENT_CALLS, value: {{ $v.maxAgentCalls | quote }}}
- {name: AGENT_STEP_SECONDS, value: {{ $v.agentStepSeconds | quote }}}
{{ include "commerce-platform.otelEnv" . }}
{{- end }}

{{- define "commerce-platform.driftEnv" -}}
{{ include "commerce-platform.databaseUrlEnv" . }}
- {name: DRIFT_CHECK_SECONDS, value: {{ .Values.driftMonitor.checkSeconds | quote }}}
{{ include "commerce-platform.otelEnv" . }}
{{- end }}

{{- define "commerce-platform.aiGatewayEnv" -}}
{{- $v := .Values.aiGateway }}
- {name: PRIMARY_HOST, value: {{ $v.primary.host | quote }}}
- {name: PRIMARY_MODEL, value: {{ $v.primary.model | quote }}}
{{ include "commerce-platform.secretEnv" (dict "root" . "name" "PRIMARY_API_KEY" "key" $v.primary.secretKey "optional" .Values.referenceModel.enabled) }}
- {name: BACKUP_HOST, value: {{ $v.backup.host | quote }}}
- {name: BACKUP_MODEL, value: {{ $v.backup.model | quote }}}
{{ include "commerce-platform.secretEnv" (dict "root" . "name" "BACKUP_API_KEY" "key" $v.backup.secretKey "optional" .Values.referenceModel.enabled) }}
- {name: EMBEDDING_MODEL, value: {{ $v.embeddingModel | quote }}}
{{- end }}

{{- define "commerce-platform.apiEnv" -}}
{{- $v := .Values.apiJava }}
- {name: JDBC_DATABASE_URL, value: {{ include "commerce-platform.jdbcUrl" . | quote }}}
- {name: DATABASE_USER, value: {{ .Values.config.database.user | quote }}}
{{ include "commerce-platform.secretEnv" (dict "root" . "name" "DATABASE_PASSWORD") }}
{{ include "commerce-platform.oidcEnv" . }}
# Signs in as itself before it calls the agent service.
- {name: OIDC_TOKEN_URI, value: {{ include "commerce-platform.tokenUri" . | quote }}}
{{ include "commerce-platform.secretEnv" (dict "root" . "name" "SERVICE_CLIENT_SECRET") }}
- {name: AGENT_SERVICE_URL, value: {{ include "commerce-platform.url" (dict "root" . "component" "agent-service" "port" 8000) | quote }}}
{{ include "commerce-platform.redisUrlEnv" . }}
- {name: KAFKA_BOOTSTRAP_SERVERS, value: {{ .Values.config.kafka.bootstrapServers | quote }}}
- {name: KAFKA_TOPIC_REPLICAS, value: {{ .Values.config.kafka.topicReplicas | quote }}}
- {name: COMMERCE_EVENTS_ENABLED, value: {{ $v.eventsEnabled | quote }}}
- {name: JAVA_TOOL_OPTIONS, value: {{ $v.javaToolOptions | quote }}}
{{ include "commerce-platform.otelEnv" . }}
{{- end }}

{{- define "commerce-platform.consoleEnv" -}}
- {name: OIDC_URL, value: {{ required "frontend.oidcUrl is required: where browsers sign in" .Values.frontend.oidcUrl | quote }}}
- {name: OIDC_REALM, value: {{ .Values.frontend.oidcRealm | quote }}}
- {name: OIDC_CLIENT_ID, value: {{ .Values.frontend.oidcClientId | quote }}}
{{- end }}

{{- define "commerce-platform.gatewayEnv" -}}
{{- $v := .Values.gateway }}
- {name: API_URL, value: {{ include "commerce-platform.url" (dict "root" . "component" "api-java" "port" 8080) | quote }}}
- {name: CONSOLE_URL, value: {{ include "commerce-platform.url" (dict "root" . "component" "frontend" "port" 8080) | quote }}}
{{ include "commerce-platform.redisUrlEnv" . }}
{{ include "commerce-platform.oidcEnv" . }}
- {name: LIMIT_INVESTIGATIONS_COST, value: {{ $v.limits.investigations.cost | quote }}}
- {name: LIMIT_USER_RATE, value: {{ $v.limits.user.rate | quote }}}
- {name: LIMIT_USER_BURST, value: {{ $v.limits.user.burst | quote }}}
- {name: LIMIT_ADDRESS_RATE, value: {{ $v.limits.address.rate | quote }}}
- {name: LIMIT_ADDRESS_BURST, value: {{ $v.limits.address.burst | quote }}}
- {name: TRUSTED_PROXIES, value: {{ $v.trustedProxies | quote }}}
- {name: JAVA_TOOL_OPTIONS, value: {{ $v.javaToolOptions | quote }}}
{{ include "commerce-platform.otelEnv" . }}
{{- end }}
