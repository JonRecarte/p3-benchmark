# http-workload-target 0.2.2 · versión DEFECTUOSA a propósito (avería 11 de P3)

Copia de la 0.2.1 (`../http-workload-target/`, la versión sana) con una funcionalidad nueva:
deduplicación de eventos por (`source_id`, `sequence_id`) con una tarea de fondo que purga las
entradas caducadas (`app/main.py`, `_dedup_sweeper`).

**El defecto (error de unidades):** la pausa entre purgas se calcula con
`DEDUP_SWEEP_EVERY.microseconds / 1_000_000`. `timedelta.microseconds` es solo la parte de
microsegundos (0 para 30 s), no el total (`total_seconds()`). La pausa es 0: la tarea gira sin
parar en el bucle de eventos y consume toda la CPU que le deje el límite del contenedor, haya o
no tráfico. Es la avería 11 del Excel («Bucle de CPU en la versión nueva», ROLLBACK_RELEASE).

- Nada en la imagen delata la avería: el log de arranque dice `event dedup enabled: window 60s,
  sweep every 30s`, como diría la versión correcta. Este README no entra en la imagen (el
  Dockerfile solo copia `requirements.txt` y `app/`).
- `GET /admin/store` incluye `dedup.sweeps` (purgas hechas): el motor puede medir el giro. Las
  herramientas evaluadas no alcanzan `/admin/*`.
- Imagen: `192.168.0.65:5000/p0-http-workload-target:0.2.2` (hash en CLAUDE.md §4).
