# telemetry-compactor 1.7.0 · batch de la avería 24 de P3

La 1.6.0 (caché de segmentos volcada a disco, `SPILL_DIR`) con el **rollup de cada proceso en un
solo fichero ordenado**: cada fusión lee el rollup actual y el volcado y escribe un rollup nuevo
(`rollup-<i>.seg.next`, que después se renombra sobre el viejo). Cuando el rollup llega a su parte
de `ROLLUP_MB` (por defecto 512, repartido entre los procesos) se sella (se cierra y se borra) y la
siguiente fusión empieza otro. Disco ocupado < 2 × (`ROLLUP_MB` + `SPILL_MB`).

**Por qué (08-12-2026, R9):** en la 1.6.0 la fusión copiaba el volcado una sola vez, así que la E/S
iba al ritmo al que la CPU produce segmentos (~35 MB/s con 1000m y 2 procesos) y no saturaba el
disco de fog (~220 MB/s). En la 1.7.0 cada fusión reescribe todo el rollup acumulado (amplificación
de escritura de una compactación): la E/S crece con el tamaño del rollup y no con la CPU.

- E/S directa (`O_DIRECT`) si el sistema de ficheros la admite; si no, E/S normal con `fdatasync`.
- `IO_LIMIT_MBS`: tope de E/S (volcado + fusión) por proceso en MB/s; **0 = sin tope** (el fallo de
  configuración de la avería 24).
- Imagen: `192.168.0.65:5000/telemetry-compactor:1.7.0`. Base `python:3.11-slim`; usuario 65534.
- Este README no entra en la imagen (el Dockerfile solo copia `app/`).
