# tls-gateway 1.3.0 (P3, avería 33)

**La «versión nueva» de la avería 33 desde el 10-12-2026** (sustituye a la 1.1.0: la canónica pasó
a la 1.2.0). Decisión T5, aprobada por el autor el 10-12-2026. Este
README no entra en la imagen (el Dockerfile solo copia `app/`).

- **Código:** la 1.2.0 (canónica) más el mismo resumen periódico de la actividad en el log
  (`STATS_INTERVAL_SECONDS`, 60 s por defecto: conexiones, saludos TLS fallidos, upstream
  inalcanzable y bytes). Es un cambio inofensivo: con un certificado válido se comporta como la
  1.2.0.
- **El defecto no está en el código, sino en la release:** el despliegue de la 1.3.0 trae también
  la rotación del certificado: la plantilla pasa a montar el Secret `tls-gateway-cert-v2`, cuyo
  certificado se emitió solo para los nombres internos del cluster
  (`tls-gateway`, `tls-gateway.p0-app`, `tls-gateway.p0-app.svc`,
  `tls-gateway.p0-app.svc.cluster.local`) y no para el nombre multicluster por el que entran los
  consumidores (`tls-gateway.p0-app.svc.clusterset.local`). La firma la misma CA: la cadena es
  válida y la caducidad también; falla la comprobación del nombre.
- **Efecto (inferencia hasta medirlo, R23):** todo consumidor que valide el nombre (el client de
  edge y la sonda TLS de cloudprober) rechaza el saludo. En el log de la pasarela, un
  `TLS handshake with <ip>:<puerto> failed: … certificate unknown` por intento; en el client de
  edge, `connection_error`.
- ROLLBACK_RELEASE (volver a la 1.2.0 con el Secret `tls-gateway-cert`) lo arregla; también
  reemitir el certificado con el nombre bueno.

Pruebas: `python3 -m unittest discover -s workloads/tls-gateway-1.3.0/tests` (las de la 1.2.0 más
el resumen periódico).
