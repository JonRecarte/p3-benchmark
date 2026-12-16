# http-workload-target 0.2.4 · versión CANÓNICA del target desde el 08-12-2026

0.2.3 (`../http-workload-target-0.2.3/`) + un cambio trivial: el log de arranque registra la
configuración efectiva (versión, pod y parámetros del almacén). Hereda de la 0.2.3 la ruta latente
de la avería 17 (orden de llegada por fuente sin límite de fuentes; ver el README de la 0.2.3): con
los `source_id` fijos del testbed no se activa nunca.

Por qué existe: la avería 17 necesita que la versión anterior a la canónica tenga el mismo camino.
La canónica pasa de la 0.2.1 a la 0.2.4 y la revisión anterior del Deployment en fog es la 0.2.3.
Las versiones defectuosas 0.2.5 (avería 16) y 0.2.6 (avería 11) se construyen sobre la 0.2.4.

- Imagen: `192.168.0.65:5000/p0-http-workload-target:0.2.4` (hash en CLAUDE.md §4).
- Este README no entra en la imagen.
