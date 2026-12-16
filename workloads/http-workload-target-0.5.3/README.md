# http-workload-target 0.5.3 · versión DEFECTUOSA a propósito (avería 11 de P3, sobre la 0.4.0)

> **Port a la 0.5.0 (10-12-2026):** el mismo código que la 0.4.3, sobre la canónica 0.5.0
> (0.4.0 + validación de fuentes contra el registro externo, averías 40 y 41).
> Código de origen: `../http-workload-target-0.4.3/`. Lo que sigue es el README de la 0.4.3.

> **Port a la 0.4.0 (09-12-2026):** el mismo código que la 0.3.3, sobre la canónica 0.4.0
> (0.3.0 + admisión de workers y `/admin/workers`, decisión W3 de las averías 33–39).
> Código de origen: `../http-workload-target-0.3.3/`.

El mismo defecto que la 0.2.6 (`../http-workload-target-0.2.6/README.md`), portado a la 0.4.0
(candidata a canónica, con disco) para que la versión defectuosa siga siendo **más nueva** que la
canónica (decisión D1 de las averías de disco, 08-12-2026): **deduplicación de eventos** cuya
tarea de purga duerme `DEDUP_SWEEP_EVERY.microseconds` (0 para 30 s exactos) en vez de
`total_seconds()`, así que gira sin pausa y quema CPU.

- Log de arranque: `event dedup enabled: window 60s, sweep every 30s`.
- `GET /admin/store` incluye `dedup`.
- Imagen: `192.168.0.65:5000/p0-http-workload-target:0.4.3` (sin construir todavía).
