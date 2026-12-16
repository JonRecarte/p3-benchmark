# http-workload-target 0.2.5 · versión DEFECTUOSA a propósito (avería 16 de P3)

0.2.4 (la canónica) con una funcionalidad nueva: **respuestas idempotentes** (`app/main.py`,
`_keep_reply`, `_cached_reply` y `_reply_sweeper`). Guarda la respuesta (y la petición, con sus cabeceras) de cada
(`source_id`, `sequence_id`) durante `IDEMPOTENCY_TTL_SECONDS` (120 s) para devolver la misma
respuesta si un client reintenta; una tarea de fondo purga las caducadas cada 15 s.

**El defecto (mezcla de relojes):** la caducidad se guarda con el reloj de pared
(`time.time() + ttl`, ~1,7·10⁹) y la purga la compara con el reloj monótono
(`time.monotonic()`, segundos desde el arranque del host). Ninguna entrada parece caducada nunca:
cada petición deja ~2–3 KiB que no se liberan. Con tráfico, la memoria crece hasta el límite del
contenedor (80Mi) y el kernel lo mata (OOMKilled); el kubelet lo reinicia y vuelve a empezar. Es
la avería 16 del Excel («Fuga de memoria en la versión nueva», ROLLBACK_RELEASE): volver a la 0.2.4
lo arregla.

- Nada en la imagen delata la avería: el log de arranque dice `idempotent replies enabled: ttl
  120s, sweep every 15s`. Este README no entra en la imagen.
- `GET /admin/store` incluye `replies.tracked` y `replies.expired`: el motor puede medir la fuga.
  Las herramientas evaluadas no alcanzan `/admin/*`.
- Imagen: `192.168.0.65:5000/p0-http-workload-target:0.2.5` (hash en CLAUDE.md §4).
