#!/bin/sh
# PKI de la pasarela TLS (avería 33 de P3; decisión T6 aprobada por el autor el 10-12-2026).
#
#   sh crear-pki.sh generar   # SOLO LOCAL: CA y certificados en $DIR (si no existen)
#   sh crear-pki.sh aplicar   # TOCA EL TESTBED: Secret y ConfigMaps en los miembros
#
# generar: una CA propia y dos certificados de servidor firmados por ella, con las extensiones
#   que exige la validación estricta (Python ≥ 3.13):
#   · tls-gateway.crt    → nombres internos del cluster Y el nombre multicluster (canónico);
#   · tls-gateway-v2.crt → SOLO los nombres internos (la rotación defectuosa de la avería 33;
#     el Secret lo crea y lo borra el motor).
#   Todo en $DIR (por defecto ~/.cache/p3/tls), con permisos 700/600. Nada entra en el
#   repositorio; las claves no salen nunca de $DIR salvo hacia kubectl.
# aplicar: Secret `tls-gateway-cert` (el certificado canónico) en p0-app de fog, cloud y edge
#   (directamente en cada miembro, como el PV y el PVC) y ConfigMap `internal-ca` (solo el
#   certificado de la CA) en p0-app de fog, cloud y edge y en p0-measurement de management
#   (cloudprober). Idempotente.
set -eu
DIR=${P3_TLS_DIR:-$HOME/.cache/p3/tls}
KUBE=${P3_KUBE_DIR:-$HOME/.kube/p0}
NS=p0-app
NOMBRE=tls-gateway
INTERNOS="DNS:$NOMBRE,DNS:$NOMBRE.$NS,DNS:$NOMBRE.$NS.svc,DNS:$NOMBRE.$NS.svc.cluster.local"
MULTI="DNS:$NOMBRE.$NS.svc.clusterset.local"

emitir() {  # emitir <fichero> <SAN>
  [ -f "$DIR/$1.crt" ] && { echo "ya existe $1.crt"; return 0; }
  openssl req -newkey rsa:2048 -nodes -keyout "$DIR/$1.key" -out "$DIR/$1.csr" \
    -subj "/O=p0/CN=$NOMBRE.$NS.svc" 2>/dev/null
  printf '%s\n' "subjectAltName=$2" "basicConstraints=critical,CA:FALSE" \
    "keyUsage=critical,digitalSignature,keyEncipherment" "extendedKeyUsage=serverAuth" \
    "authorityKeyIdentifier=keyid" "subjectKeyIdentifier=hash" > "$DIR/$1.ext"
  openssl x509 -req -in "$DIR/$1.csr" -CA "$DIR/ca.crt" -CAkey "$DIR/ca.key" -CAcreateserial \
    -days 365 -sha256 -out "$DIR/$1.crt" -extfile "$DIR/$1.ext" 2>/dev/null
  rm -f "$DIR/$1.csr" "$DIR/$1.ext"
  chmod 600 "$DIR/$1.key"
  echo "emitido $1.crt ($2)"
}

generar() {
  umask 077
  mkdir -p "$DIR"
  chmod 700 "$DIR"
  if [ ! -f "$DIR/ca.crt" ]; then
    openssl req -x509 -newkey rsa:2048 -nodes -keyout "$DIR/ca.key" -out "$DIR/ca.crt" \
      -days 3650 -sha256 -subj "/O=p0/CN=p0 internal CA" \
      -addext "basicConstraints=critical,CA:TRUE" \
      -addext "keyUsage=critical,keyCertSign,cRLSign" \
      -addext "subjectKeyIdentifier=hash" 2>/dev/null
    chmod 600 "$DIR/ca.key"
    echo "creada la CA en $DIR"
  fi
  emitir "$NOMBRE" "$INTERNOS,$MULTI"
  emitir "$NOMBRE-v2" "$INTERNOS"
  for c in "$NOMBRE" "$NOMBRE-v2"; do
    openssl verify -CAfile "$DIR/ca.crt" "$DIR/$c.crt" >/dev/null
  done
  echo "verificados con la CA: $NOMBRE.crt y $NOMBRE-v2.crt"
}

aplicar() {
  for f in ca.crt "$NOMBRE.crt" "$NOMBRE.key"; do
    [ -f "$DIR/$f" ] || { echo "falta $DIR/$f: ejecuta antes 'generar'" >&2; exit 1; }
  done
  for c in fog cloud edge; do
    kubectl --kubeconfig "$KUBE/$c.yaml" -n "$NS" create secret tls "$NOMBRE-cert" \
      --cert="$DIR/$NOMBRE.crt" --key="$DIR/$NOMBRE.key" --dry-run=client -o yaml \
      | kubectl --kubeconfig "$KUBE/$c.yaml" apply -f -
    kubectl --kubeconfig "$KUBE/$c.yaml" -n "$NS" label secret "$NOMBRE-cert" \
      app="$NOMBRE" --overwrite >/dev/null
    kubectl --kubeconfig "$KUBE/$c.yaml" -n "$NS" create configmap internal-ca \
      --from-file=ca.crt="$DIR/ca.crt" --dry-run=client -o yaml \
      | kubectl --kubeconfig "$KUBE/$c.yaml" apply -f -
  done
  kubectl --kubeconfig "$KUBE/management.yaml" -n p0-measurement create configmap internal-ca \
    --from-file=ca.crt="$DIR/ca.crt" --dry-run=client -o yaml \
    | kubectl --kubeconfig "$KUBE/management.yaml" apply -f -
}

case "${1:-}" in
  generar) generar ;;
  aplicar) aplicar ;;
  *) echo "uso: sh crear-pki.sh generar|aplicar" >&2; exit 2 ;;
esac
