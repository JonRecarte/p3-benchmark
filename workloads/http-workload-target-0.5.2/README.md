# http-workload-target 0.5.2 · versión DEFECTUOSA a propósito (avería 16 de P3, sobre la 0.4.0)

> **Port a la 0.5.0 (10-12-2026):** el mismo código que la 0.4.2, sobre la canónica 0.5.0
> (0.4.0 + validación de fuentes contra el registro externo, averías 40 y 41).
> Código de origen: `../http-workload-target-0.4.2/`. Lo que sigue es el README de la 0.4.2.

> **Port a la 0.4.0 (09-12-2026):** el mismo código que la 0.3.2, sobre la canónica 0.4.0
> (0.3.0 + admisión de workers y `/admin/workers`, decisión W3 de las averías 33–39).
> Código de origen: `../http-workload-target-0.3.2/`.

El mismo defecto que la 0.2.5 (`../http-workload-target-0.2.5/README.md`), portado a la 0.4.0
(candidata a canónica, con disco) para que la versión defectuosa siga siendo **más nueva** que la
canónica (decisión D1 de las averías de disco, 08-12-2026): **respuestas idempotentes** cuya
caducidad se guarda con el reloj de pared y se purga con el monótono, así que no caduca ninguna y
cada petición deja ~2–3 KiB. Un evento repetido devuelve la respuesta guardada sin volver a
escribirse en el registro.

- Log de arranque: `idempotent replies enabled: ttl 120s, sweep every 15s`.
- `GET /admin/store` incluye `replies.tracked` y `replies.expired`.
- Imagen: `192.168.0.65:5000/p0-http-workload-target:0.4.2` (sin construir todavía).
