{{- define "mpa.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{- define "mpa.fullname" -}}
{{- if .Values.fullnameOverride -}}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- $name := default .Chart.Name .Values.nameOverride -}}
{{- if contains $name .Release.Name -}}
{{- .Release.Name | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- printf "%s-%s" .Release.Name $name | trunc 63 | trimSuffix "-" -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{/* Labels every object carries. */}}
{{- define "mpa.labels" -}}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" }}
app.kubernetes.io/name: {{ include "mpa.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end -}}

{{/* The release's pods, any component. */}}
{{- define "mpa.releaseSelector" -}}
app.kubernetes.io/name: {{ include "mpa.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}

{{/* One component of the release: include "mpa.selector" (list . "backend") */}}
{{- define "mpa.selector" -}}
{{- $root := index . 0 -}}
{{ include "mpa.releaseSelector" $root }}
app.kubernetes.io/component: {{ index . 1 }}
{{- end -}}

{{/* <registry>/<repository>@<digest> or :<tag>: include "mpa.image" (list . .Values.backend.image)
     The digest is the image's own `digest` if set; otherwise the release's, from
     image.digests (keyed by repository), but only while the image runs at the
     chart's appVersion: a digest is of one build, and kept beside another tag
     it would deploy the old build under the new name. */}}
{{- define "mpa.image" -}}
{{- $root := index . 0 -}}
{{- $img := index . 1 -}}
{{- $repo := $img.repository -}}
{{- if $root.Values.image.registry -}}
{{- $repo = printf "%s/%s" (trimSuffix "/" $root.Values.image.registry) $img.repository -}}
{{- end -}}
{{- $tag := $img.tag | default $root.Values.image.tag | default $root.Chart.AppVersion -}}
{{- $digest := $img.digest -}}
{{- if and (not $digest) (eq $tag $root.Chart.AppVersion) -}}
{{- $digest = index ($root.Values.image.digests | default dict) $img.repository | default "" -}}
{{- end -}}
{{- if $digest -}}
{{- printf "%s:%s@%s" $repo $tag $digest -}}
{{- else -}}
{{- printf "%s:%s" $repo $tag -}}
{{- end -}}
{{- end -}}

{{/* Third-party images ignore the house registry unless they name one. */}}
{{- define "mpa.externalImage" -}}
{{- $img := . -}}
{{- if $img.digest -}}
{{- printf "%s@%s" $img.repository $img.digest -}}
{{- else -}}
{{- printf "%s:%s" $img.repository (required "a tag or digest is required for third-party images" $img.tag) -}}
{{- end -}}
{{- end -}}

{{- define "mpa.serviceAccountName" -}}
{{- if .Values.serviceAccount.create -}}
{{- default (include "mpa.fullname" .) .Values.serviceAccount.name -}}
{{- else -}}
{{- default "default" .Values.serviceAccount.name -}}
{{- end -}}
{{- end -}}

{{- define "mpa.secretName" -}}
{{- default (printf "%s-secrets" (include "mpa.fullname" .)) .Values.secrets.existingSecret -}}
{{- end -}}

{{- define "mpa.backendHost" -}}
{{- printf "%s-backend" (include "mpa.fullname" .) -}}
{{- end -}}

{{- define "mpa.backendUrl" -}}
{{- printf "http://%s:%v" (include "mpa.backendHost" .) .Values.backend.port -}}
{{- end -}}

{{- define "mpa.postgresHost" -}}
{{- printf "%s-postgres" (include "mpa.fullname" .) -}}
{{- end -}}

{{- define "mpa.rustfsHost" -}}
{{- printf "%s-rustfs" (include "mpa.fullname" .) -}}
{{- end -}}

{{- define "mpa.pluginHost" -}}
{{- $root := index . 0 -}}
{{- printf "%s-%s-plugin" (include "mpa.fullname" $root) (index . 1) -}}
{{- end -}}

{{/* A plugin's helper: include "mpa.helperHost" (list $root "office" "convert") */}}
{{- define "mpa.helperHost" -}}
{{- $root := index . 0 -}}
{{- printf "%s-%s-%s" (include "mpa.fullname" $root) (index . 1) (index . 2) | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{/* The variable a plugin finds its helper in: MPA_HELPER_CONVERT for "convert". */}}
{{- define "mpa.helperEnv" -}}
{{- printf "MPA_HELPER_%s" (. | upper | replace "-" "_") -}}
{{- end -}}

{{/* MPA_PLUGINS: "pdf=http://…:8091,image=…" over the enabled plugins. */}}
{{- define "mpa.pluginRegistry" -}}
{{- $root := . -}}
{{- $out := list -}}
{{- range $id, $p := .Values.plugins -}}
{{- if $p.enabled -}}
{{- $out = append $out (printf "%s=http://%s:%v" $id (include "mpa.pluginHost" (list $root $id)) $p.port) -}}
{{- end -}}
{{- end -}}
{{- join "," $out -}}
{{- end -}}

{{/* Scheduling and pod-level settings shared by every pod. */}}
{{- define "mpa.podCommon" -}}
serviceAccountName: {{ include "mpa.serviceAccountName" . }}
automountServiceAccountToken: false
enableServiceLinks: false
{{- with .Values.image.pullSecrets }}
imagePullSecrets:
  {{- toYaml . | nindent 2 }}
{{- end }}
{{- with .Values.priorityClassName }}
priorityClassName: {{ . }}
{{- end }}
{{- with .Values.nodeSelector }}
nodeSelector:
  {{- toYaml . | nindent 2 }}
{{- end }}
{{- with .Values.tolerations }}
tolerations:
  {{- toYaml . | nindent 2 }}
{{- end }}
{{- with .Values.affinity }}
affinity:
  {{- toYaml . | nindent 2 }}
{{- end }}
{{- end -}}

{{- define "mpa.podMeta" -}}
{{- with .Values.podAnnotations }}
annotations:
  {{- toYaml . | nindent 2 }}
{{- end }}
{{- end -}}
