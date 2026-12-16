#!/bin/sh
# Deshace crear-volumen.sh en ESTE nodo: desmonta, quita la unidad y BORRA el fichero del volumen
# (se pierden los datos del target en este nodo). Antes hay que borrar el PVC y el PV del cluster
# y que ningún pod use el volumen.
#
#   sudo sh borrar-volumen.sh --si
set -eu
IMG=/var/lib/appdata/http-workload-target.img
MNT=/var/lib/appdata/http-workload-target
[ "${1:-}" = "--si" ] || { echo "borra el volumen y sus datos: repetir con --si" >&2; exit 2; }
[ "$(id -u)" = 0 ] || { echo "hay que ejecutarlo como root (sudo)" >&2; exit 1; }
UNIT=$(systemd-escape -p --suffix=mount "$MNT")
systemctl disable --now "$UNIT" 2>/dev/null || true
rm -f "/etc/systemd/system/$UNIT"
systemctl daemon-reload
chattr -i "$MNT" 2>/dev/null || true
rmdir "$MNT" 2>/dev/null || true
rm -f "$IMG"
echo "volumen borrado"
