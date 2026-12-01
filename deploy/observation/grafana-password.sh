# Both host launchers load a trusted deployment file. An explicitly supplied
# password, including an empty one, takes precedence over that file.
load_deploy_env() {
  [ -f "$1" ] || return 0
  local password_supplied=${GRAFANA_ADMIN_PASSWORD+x}
  local supplied_password=${GRAFANA_ADMIN_PASSWORD-}
  set -a
  . "$1"
  set +a
  if [ "$password_supplied" = x ]; then
    export GRAFANA_ADMIN_PASSWORD="$supplied_password"
  fi
}

require_grafana_password() {
  case "$1" in
    ''|replace-with-a-long-random-password)
      printf 'Set %s to a private password before enabling Grafana.\n' "$2" >&2
      return 2 ;;
  esac
}
