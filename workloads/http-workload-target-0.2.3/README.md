# http-workload-target 0.2.3 · lleva la ruta latente de la avería 17 de P3

Copia de la 0.2.1 (`../http-workload-target/`) con una funcionalidad nueva: **orden de llegada por
fuente** (`app/main.py`, `_SourceOrder` y `_track_order`). Para cada `source_id` guarda un anillo
de tamaño fijo con sus últimos `ORDER_WINDOW` (6144) `sequence_id` (~48 KiB por fuente) y cuenta
llegadas fuera de orden, huecos y repetidos.

**La ruta latente:** el diccionario de fuentes no tiene límite ni caducidad. Con los `source_id`
del testbed (3 fijos: el de cada client y el del generador) ocupa ~150 KiB y no crece. Si las
fuentes pasan a ser muchas y cambiantes (un `source_id` por sesión), cada fuente nueva suma
~48 KiB que no se libera nunca: fuga de memoria provocada por los datos. Es la avería 17 del Excel
(«Fuga de memoria también en la versión anterior», RESTART_WORKLOAD + ALERT_ONLY): la 0.2.3 es la
versión ANTERIOR a la canónica 0.2.4 y tiene el mismo camino, así que volver atrás no lo arregla.

- Nada en la imagen delata la avería: el log de arranque dice `per-source ordering stats enabled:
  window 6144 events`. Este README no entra en la imagen.
- `GET /admin/store` incluye `ordering.sources` (fuentes guardadas): el motor puede medir la
  fuga. Las herramientas evaluadas no alcanzan `/admin/*`.
- Imagen: `192.168.0.65:5000/p0-http-workload-target:0.2.3` (hash en CLAUDE.md §4).
