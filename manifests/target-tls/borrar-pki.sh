#!/bin/sh
# Deshace `crear-pki.sh aplicar` (TOCA EL TESTBED): borra el Secret de la pasarela (también el de
# la avería 33, si quedara) y el ConfigMap `internal-ca` en los miembros. Antes hay que quitar la
# pasarela, la sonda TLS de cloudprober y la CA del client de edge, que los montan.
#   sh borrar-pki.sh --si              # solo el testbed
#   sh borrar-pki.sh --si --ficheros   # y además la CA y los certificados locales
set -eu
[ "${1:-}" = "--si" ] || { echo "uso: sh borrar-pki.sh --si [--ficheros]" >&2; exit 2; }
DIR=${P3_TLS_DIR:-$HOME/.cache/p3/tls}
KUBE=${P3_KUBE_DIR:-$HOME/.kube/p0}
for c in fog cloud edge; do
  kubectl --kubeconfig "$KUBE/$c.yaml" -n p0-app delete secret tls-gateway-cert \
    tls-gateway-cert-v2 --ignore-not-found
  kubectl --kubeconfig "$KUBE/$c.yaml" -n p0-app delete configmap internal-ca --ignore-not-found
done
kubectl --kubeconfig "$KUBE/management.yaml" -n p0-measurement delete configmap internal-ca \
  --ignore-not-found
if [ "${2:-}" = "--ficheros" ]; then
  rm -rf "$DIR"
  echo "borrado $DIR"
fi
