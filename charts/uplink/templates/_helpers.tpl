{{- define "uplink.name" -}}
{{- .Release.Name | trunc 48 | trimSuffix "-" -}}
{{- end -}}
