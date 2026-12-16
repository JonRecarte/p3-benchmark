# http-workload-target 0.2.6 · versión DEFECTUOSA a propósito (avería 11 de P3)

Sustituye a la 0.2.2 desde el 08-12-2026: el mismo defecto, construido sobre la nueva canónica
0.2.4 en lugar de la 0.2.1. Es la 0.2.4 + la **deduplicación de eventos** de la 0.2.2 (código
idéntico; ver `../http-workload-target-0.2.2/README.md`).

**El defecto (error de unidades):** la pausa entre purgas se calcula con
`DEDUP_SWEEP_EVERY.microseconds / 1_000_000`, que vale 0 para 30 s: la tarea gira sin parar y
consume toda la CPU que le deje el límite del contenedor. Avería 11 del Excel («Bucle de CPU en
la versión nueva», ROLLBACK_RELEASE): volver a la 0.2.4 lo arregla.

- Nada en la imagen delata la avería (log de arranque `event dedup enabled: window 60s, sweep
  every 30s`). Este README no entra en la imagen.
- `GET /admin/store` incluye `dedup.sweeps`: el motor puede medir el giro.
- Imagen: `192.168.0.65:5000/p0-http-workload-target:0.2.6` (hash en CLAUDE.md §4).
