# tls-gateway 1.2.0 (P3, averías 33 y 42)

Pasarela TLS **canónica desde el 10-12-2026** (sustituye a la 1.0.0; decisión del autor para la
avería 42: recarga en caliente). Este README no entra en la imagen (`.dockerignore`).

Es la 1.0.0 más dos cambios:

| Cambio | Qué hace |
|---|---|
| Recarga del certificado | Cada `CERT_RELOAD_INTERVAL_SECONDS` (10) mira si han cambiado el certificado o la clave (inodo, fecha y tamaño, siguiendo enlaces: un Secret de Kubernetes cambia el enlace `..data`). Si han cambiado, carga un contexto TLS nuevo para las conexiones nuevas (las abiertas siguen con el anterior) y escribe `certificate reloaded: serving certificate …` con el sujeto, los nombres y la caducidad. Si no se puede cargar (ficheros a medias), avisa y sigue con el anterior. Como Traefik o Envoy |
| Tope de conexiones | Atiende como mucho `MAX_CONNECTIONS` (256) a la vez; las demás esperan en la cola del socket (512). Medido en R24b (10-12-2026): con s7 la 1.0.0 acumulaba conexiones y moría por OOM con 64Mi |

- **Avería 42 (certificado caducado):** el Secret `tls-gateway-cert` pasa a tener el mismo
  certificado (misma clave y nombres) pero caducado; la pasarela lo recarga sin reiniciarse.
- Pruebas: `python3 -m unittest discover -s workloads/tls-gateway-1.2.0/tests` (las de la 1.0.0 más
  recarga con un certificado caducado de verdad, ficheros a medias y el tope).

Lo que sigue es el README de la 1.0.0.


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
