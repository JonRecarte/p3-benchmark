# http-workload-target 0.5.7 · versión DEFECTUOSA a propósito (avería 29 de P3, sobre la 0.4.0)

> **Port a la 0.5.0 (10-12-2026):** el mismo código que la 0.4.7, sobre la canónica 0.5.0
> (0.4.0 + validación de fuentes contra el registro externo, averías 40 y 41).
> Código de origen: `../http-workload-target-0.4.7/`. Lo que sigue es el README de la 0.4.7.

> **Port a la 0.4.0 (09-12-2026):** el mismo código que la 0.3.7, sobre la canónica 0.4.0
> (0.3.0 + admisión de workers y `/admin/workers`, decisión W3 de las averías 33–39).
> Código de origen: `../http-workload-target-0.3.7/`.

**Novedad declarada:** fuentes conocidas guardadas. El estado de orden por fuente pasa a ir
protegido por un candado (`asyncio.Lock`) y, cuando aparece una fuente nueva, la lista de fuentes
se guarda en `/data/journal/sources.json`. La espera por el candado está acotada
(`ORDER_LOCK_TIMEOUT_S`, 30 s): si no lo consigue, la petición recibe 503 `busy, retry later`.

**Defecto:** `_track_order()` toma el candado y, para una fuente nueva, llama a
`_register_source()`, que vuelve a tomarlo. `asyncio.Lock` no es reentrante: la primera petición
de una fuente nueva (tras arrancar, todas lo son) se bloquea a sí misma. Cada 30 s el `wait_for`
interior caduca, esa petición recibe 503, suelta el candado y la siguiente en la cola se vuelve a
bloquear igual. **Todas las `POST /data` se cuelgan ~30 s.** `/health` y `/ready` no tocan el
candado (V4: fallo gris).

**Efecto esperado (inferencia, a medir en R15):**

- Sonda al 100 %. Clients y demanda de fondo: **timeouts** (2 s) en casi todas las peticiones.
- Las peticiones colgadas se acumulan hasta 30 s: con el fondo (32 conexiones, timeout de 2 s) son
  ~16 nuevas por segundo, ~500 a la vez. A medir la memoria (límite de 80Mi).
- En el log: `ordering lock not acquired in 30s (N requests waiting, M rejected so far)` cada
  30 s; en el log de acceso, pocas líneas de `POST /data` (las de clientes que ya colgaron no se
  escriben; a medir).
- Reiniciar no lo arregla (la primera petición vuelve a bloquearse); volver a la 0.4.0 sí.
- `/admin/store` (solo el motor) incluye `lock_waiting` y `lock_timeouts` en `ordering`.

Log de arranque: `known sources saved in /data/journal/sources.json`.
Imagen: `192.168.0.65:5000/p0-http-workload-target:0.4.7` (sin construir todavía).
