# telemetry-compactor 1.6.0 · batch de la avería 24 de P3

1.5.0 (averías 19 y 20) con la **caché de segmentos en disco** (`SPILL_DIR`): cada segmento
descomprimido se añade al fichero de volcado del proceso (`spill-<i>.seg`) y, cuando llega a su
parte de `SPILL_MB`, el proceso lo **fusiona** en su fichero de agregados (`rollup-<i>.seg`):
lectura secuencial del volcado y reescritura completa. La E/S es ~3 veces lo procesado (medido en
local el 08-12-2026: 1,2 MB procesados → 3,5 MB de E/S). Disco ocupado < 2 × `SPILL_MB`.

- **E/S directa** (`O_DIRECT`) si el sistema de ficheros la admite (la de un `emptyDir` en el
  ext4 del nodo, sí): no llena la caché de página del nodo. Si no, E/S normal con `fdatasync` y
  las páginas soltadas.
- `IO_LIMIT_MBS`: tope de E/S (volcado + fusión) por proceso en MB/s; **0 = sin tope**. La
  avería 24 (batch no crítico desbocado) lo deja sin tope y con varios procesos: satura el disco
  del nodo. Kubernetes no limita la E/S de disco de un pod.
- Sin `SPILL_DIR` se comporta como la 1.5.0 (caché en memoria, `CACHE_MB`).
- El progreso cada `REPORT_EVERY_S` incluye `spill I/O … MB (… MB/s, direct), N merges`.
- Imagen: `192.168.0.65:5000/telemetry-compactor:1.6.0` (sin construir todavía). Base
  `python:3.11-slim`; corre como usuario 65534 (el `emptyDir` es escribible por todos).
- Este README no entra en la imagen (el Dockerfile solo copia `app/`).
