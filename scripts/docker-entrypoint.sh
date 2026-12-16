#!/bin/sh
set -efu
umask 077
case "${SHIRITAI_BIND:-0.0.0.0}" in
    127.0.0.1|0.0.0.0) ;;
    *) echo "SHIRITAI_BIND must be 127.0.0.1 or 0.0.0.0." >&2; exit 2 ;;
esac
if [ ! -w /data ] || [ ! -x /data ]; then
    echo "ShiritaiBot needs write access to /data (UID $(id -u), GID $(id -g))." >&2
    exit 1
fi
set -- shiritaibot run --home /data --host "${SHIRITAI_BIND:-0.0.0.0}" --port "${SHIRITAI_PORT:-8765}"
# One host per whitespace-delimited word. Disable glob expansion for wildcard hosts.
for host in ${SHIRITAI_ALLOWED_HOSTS:-}; do
    set -- "$@" --allowed-host "$host"
done
exec "$@"
