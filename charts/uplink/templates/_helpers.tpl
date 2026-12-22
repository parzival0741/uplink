{{- define "uplink.name" -}}
{{- .Release.Name | trunc 48 | trimSuffix "-" -}}
{{- end -}}

{{- define "uplink.httpPlacement" -}}
{{- if .values.transferNodeSelector }}
nodeSelector:
  {{- toYaml .values.transferNodeSelector | nindent 2 }}
{{- end }}
{{- if .values.preferSameNode }}
topologySpreadConstraints:
  - maxSkew: 1
    topologyKey: kubernetes.io/hostname
    whenUnsatisfiable: DoNotSchedule
    nodeAffinityPolicy: Honor
    nodeTaintsPolicy: Honor
    labelSelector:
      matchLabels:
        app: {{ .id }}
{{- end }}
{{- end -}}
