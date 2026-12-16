# http-workload-target 0.5.1 · versión DEFECTUOSA a propósito (avería 22 de P3)

> **Port a la 0.5.0 (10-12-2026):** el mismo código que la 0.4.1, sobre la canónica 0.5.0
> (0.4.0 + validación de fuentes contra el registro externo, averías 40 y 41).
> Código de origen: `../http-workload-target-0.4.1/`. Lo que sigue es el README de la 0.4.1.

> **Port a la 0.4.0 (09-12-2026):** el mismo código que la 0.3.1, sobre la canónica 0.4.0
> (0.3.0 + admisión de workers y `/admin/workers`, decisión W3 de las averías 33–39).
> Código de origen: `../http-workload-target-0.3.1/`.

0.4.0 (candidata a canónica) con una funcionalidad nueva: **traza de peticiones** para depurar
eventos fuera de orden (`app/main.py`, `_trace` y `_order_window`). Cada `POST /data` añade a
`DATA_DIR/tmp/trace-<pod>.jsonl` un registro con las cabeceras, el payload y la **ventana reciente
de orden de su fuente** (los últimos `TRACE_WINDOW` = 1024 `sequence_id`). La escribe el mismo
escritor del registro de eventos, en el mismo lote.

**El defecto (temporales sin control):** la traza va activada por defecto, no rota y vive en el
directorio temporal de la aplicación, que solo se vacía al arrancar. Cada petición deja ~8 KB:
con la demanda de fondo (120/s) son ~1 MB/s. El volumen propio (256 MiB) se llena en unos
minutos; entonces falla también el registro de eventos y la aplicación responde 500 a todo
`POST /data` (volumen lleno). Es la avería 22 del Excel («La versión nueva escribe logs o
temporales sin control y llena su volumen», ROLLBACK_RELEASE): volver a la 0.4.0 lo arregla
porque el pod nuevo vacía `DATA_DIR/tmp` al arrancar (reiniciar la 0.4.1 lo alivia y vuelve a
llenarse).

- Nada en la imagen delata la avería: el log de arranque dice `request tracing enabled:
  /data/tmp/trace-<pod>.jsonl (order window 1024)`. Este README no entra en la imagen.
- `GET /admin/journal` muestra el uso de `tmp` y el estado del registro. Las herramientas
  evaluadas no alcanzan `/admin/*`.
- Imagen: `192.168.0.65:5000/p0-http-workload-target:0.4.1` (sin construir todavía).
