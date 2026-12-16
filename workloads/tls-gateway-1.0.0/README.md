# tls-gateway 1.0.0 (P3, avería 33)

Pasarela TLS **canónica**, desplegada en fog delante del target (decisión T1 de la avería 33,
aprobada por el autor el 10-12-2026). Este README no entra en la imagen (`.dockerignore`).

- Termina TLS en el 8443 y reenvía los bytes, sin interpretar HTTP, a
  `http-workload-target.p0-app.svc.clusterset.local:8080` (el nombre se resuelve en cada
  conexión: si el target se moviera de cluster, la pasarela iría tras él).
- `/health` en HTTP plano en el 8090, para las sondas de Kubernetes.
- Certificado y clave en `/etc/tls-gateway/tls.crt` y `tls.key` (Secret montado). Al arrancar
  escribe en el log el sujeto, el emisor, los nombres DNS y la caducidad del certificado servido.
- Log: un aviso por cada saludo TLS fallido (`TLS handshake with <ip>:<puerto> failed: …`) y por
  cada upstream inalcanzable. Las conexiones que se cierran sin saludo (comprobaciones de puerto)
  van a `DEBUG`.
- Solo biblioteca estándar; `python:3.11-slim`. SIGTERM la cierra limpia.

Pruebas (procesos y certificados reales con `openssl`, sin Docker):

    python3 -m unittest discover -s workloads/tls-gateway-1.0.0/tests
