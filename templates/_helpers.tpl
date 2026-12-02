{{/*
Expand the name of the chart.
*/}}
{{- define "chart.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/*
Create a default fully qualified app name.
We truncate at 63 chars because some Kubernetes name fields are limited to this (by the DNS naming spec).
If release name contains chart name it will be used as a full name.
*/}}
{{- define "chart.fullname" -}}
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

{{/*
Create chart name and version as used by the chart label.
*/}}
{{- define "chart.chart" -}}
{{- printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/*
Common labels
*/}}
{{- define "chart.labels" -}}
helm.sh/chart: {{ include "chart.chart" . }}
{{ include "chart.selectorLabels" . }}
{{- if .Chart.AppVersion }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
{{- end }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end }}

{{/*
Selector labels
*/}}
{{- define "chart.selectorLabels" -}}
app.kubernetes.io/name: {{ include "chart.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{/*
Create the name of the service account to use
*/}}
{{- define "chart.serviceAccountName" -}}
{{- if .Values.serviceAccount.create }}
{{- default (include "chart.fullname" .) .Values.serviceAccount.name }}
{{- else }}
{{- default "default" .Values.serviceAccount.name }}
{{- end }}
{{- end }}

{{- define "chart.databaseBackupName" -}}
{{- printf "%s-db-backup" (include "chart.fullname" . | trunc 42 | trimSuffix "-") -}}
{{- end -}}

{{- define "chart.databaseBackup.validate" -}}
{{- if not .Values.persistence.enabled -}}
{{- fail "databaseBackup requires persistence.enabled=true" -}}
{{- end -}}
{{- $database := .Values.onepagePub.database -}}
{{- if not (kindIs "string" $database) -}}
{{- fail "databaseBackup requires onepagePub.database to be a file path under /data" -}}
{{- end -}}
{{- if not (hasPrefix "/data/" (clean $database)) -}}
{{- fail "databaseBackup requires onepagePub.database to be a file path under /data" -}}
{{- end -}}
{{- range $setting := list "schedule" "timeZone" -}}
{{- $value := index $.Values.databaseBackup $setting -}}
{{- if or (not (kindIs "string" $value)) (empty (trim $value)) -}}
{{- fail (printf "databaseBackup.%s is required when backups are enabled" $setting) -}}
{{- end -}}
{{- end -}}
{{- range $setting := list "endpoint" "region" "bucket" "existingSecret" -}}
{{- $value := index $.Values.databaseBackup.s3 $setting -}}
{{- if or (not (kindIs "string" $value)) (empty (trim $value)) -}}
{{- fail (printf "databaseBackup.s3.%s is required when backups are enabled" $setting) -}}
{{- end -}}
{{- end -}}
{{- end -}}
