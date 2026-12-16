#!/bin/sh
# Volumen propio del target (averías 21–25 de P3; decisiones D2 y D3 del 08-12-2026).
#
# Crea en ESTE nodo un sistema de ficheros ext4 de tamaño fijo dentro de un fichero, montado en
# loop por una unidad systemd que arranca antes que k3s, en la ruta del PersistentVolume local
# (pv.yaml). Así el volumen se llena sin tocar el disco del nodo. Idempotente: si ya existe, solo
# comprueba que está montado.
#
#   sudo sh crear-volumen.sh            # en fog, cloud y edge
#
# Mientras NO está montado, el punto de montaje es inmutable (chattr +i): si el montaje fallara
# tras un reinicio, el pod no podría escribir en el disco del nodo (fallaría en vez de llenarlo).
set -eu
IMG=/var/lib/appdata/http-workload-target.img
MNT=/var/lib/appdata/http-workload-target
SIZE_MB=${SIZE_MB:-256}

[ "$(id -u)" = 0 ] || { echo "hay que ejecutarlo como root (sudo)" >&2; exit 1; }
mkdir -p /var/lib/appdata
if [ ! -f "$IMG" ]; then
  fallocate -l "${SIZE_MB}M" "$IMG"
  mkfs.ext4 -q -F -m 0 -L appdata-target "$IMG"
  echo "creado $IMG (${SIZE_MB} MiB, ext4 sin bloques reservados)"
fi
if ! mountpoint -q "$MNT"; then
  mkdir -p "$MNT"
  chattr +i "$MNT" 2>/dev/null || echo "aviso: no se pudo marcar $MNT como inmutable" >&2
fi
UNIT=$(systemd-escape -p --suffix=mount "$MNT")
cat > "/etc/systemd/system/$UNIT" <<UNITEOF
[Unit]
Description=Data volume of http-workload-target
Before=k3s.service k3s-agent.service

[Mount]
What=$IMG
Where=$MNT
Type=ext4
Options=loop,noatime

[Install]
WantedBy=local-fs.target
UNITEOF
systemctl daemon-reload
systemctl enable --now "$UNIT"
mountpoint "$MNT"
df -h "$MNT"
