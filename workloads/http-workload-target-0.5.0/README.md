# http-workload-target 0.5.0 · versión CANÓNICA (averías 40–42 de P3)

0.4.0 (la canónica desde el 09-12-2026) más la **validación de fuentes** contra un registro
externo (`app/sources.py`; decisión del autor del 10-12-2026 para las averías 40 y 41). Sin
`SOURCE_REGISTRY_URL` se comporta como la 0.4.0.

| Pieza | Qué hace |
|---|---|
| Validación | Tras la admisión de workers, `POST /data` valida su `source_id` contra el registro de fuentes (`GET <SOURCE_REGISTRY_URL>/v1/sources/<id>`), un servicio de otro equipo fuera de los clusters. Sin `source_id`, no valida |
| Caché | La respuesta se guarda `SOURCE_REGISTRY_CACHE_SECONDS` (20) por fuente; una sola consulta por fuente a la vez (las demás peticiones de esa fuente la esperan) |
| Registro caído o colgado | Sin respuesta en `SOURCE_REGISTRY_TIMEOUT_SECONDS` (2), conexión fallida o un error HTTP: 503 `source registry unavailable`. Los fallos no se guardan (la petición siguiente vuelve a consultar). Aviso en el log como mucho cada 10 s, con el número de fallos |
| Fuente desconocida | 404 del registro o estado distinto de `active`: 403 `unknown source` |
| `GET /admin/sources` | Estado para el motor: registro, caché, consultas en vuelo, consultas, fallos, último error y edad de la última respuesta buena (oculto en el log de acceso) |

- `/health` y `/ready` no dependen del registro: el registro caído no reinicia ni saca de servicio
  al target (averías 40 y 41: ALERT_ONLY y NO_ACTION).
- Las versiones defectuosas 0.5.1–0.5.7 son las 0.4.1–0.4.7 portadas encima de esta, con el mismo
  `sources.py` y el mismo enganche.
- Imagen: `192.168.0.65:5000/p0-http-workload-target:0.5.0` (hash en CLAUDE.md §4).
- Este README y `tests/` no entran en la imagen (el Dockerfile solo copia `app/` y
  `requirements.txt`).

Lo que sigue es el README de la 0.4.0.

# http-workload-target 0.4.0 · versión CANÓNICA (averías 33–39 de P3)

0.3.0 (la canónica desde el 08-12-2026) más la **admisión de workers** con un mando en caliente,
`/admin/workers` (decisiones W2 y W3 de las averías 33–39, aprobadas por el autor el 09-12-2026).
Sin usar el mando se comporta como la 0.3.0: mismas rutas, respuestas, almacén, registro y caché.

**Lo nuevo (`app/workers.py` y `app/main.py`):**

| Pieza | Qué hace |
|---|---|
| Admisión | Lo primero que hace `POST /data` es pasar por la admisión (`await _workers.admit()`). Libre salvo que el mando retenga el ámbito `data`. `/health`, `/ready` y `/admin/*` no pasan por ella |
| `PUT /admin/workers` `{"scope": "data", "ttl_seconds": N}` | Retiene la admisión: cada `POST /data` espera hasta que se suelte y, a los `WORKER_WAIT_TIMEOUT_S` (30), recibe 503 `no worker available`. Es la avería 34 (workers bloqueados, fallo gris: `/health` bien) |
| `PUT /admin/workers` `{"scope": "store", "ttl_seconds": N}` | Una tarea toma y retiene las `STORE_SLOTS` (8) conexiones del almacén: los eventos duraderos (`"store": true`, los de los clients) esperan una conexión y reciben 503 `store unavailable` a los `STORE_WAIT_TIMEOUT_SECONDS` (5). El resto del tráfico, bien. Es la avería 37 (solo lo ven los clients) |
| `PUT /admin/workers` `{"scope": null}` | Suelta lo retenido al momento (las peticiones que esperaban siguen su curso) |
| `GET /admin/workers` | Estado para el motor: `scope`, `ttl_remaining_s`, `held_slots`, `waiting`, `timeouts` |

- `ttl_seconds` es **obligatorio** al retener (1–86400 s): la aplicación se suelta sola aunque el
  motor muera.
- El estado vive en el proceso: **un reinicio lo cura** (acción hipótesis RESTART_WORKLOAD).
- No escribe nada en el log al retener ni al soltar; `/admin/*` no sale en el log de acceso.
  Las herramientas evaluadas no alcanzan `/admin/*` (solo `kubectl get/describe/logs/top` y
  Prometheus).
- Las versiones defectuosas 0.4.1–0.4.7 son las 0.3.1–0.3.7 portadas encima de esta, con el mismo
  `workers.py` y el mismo enganche (decisión W3).
- Imagen: `192.168.0.65:5000/p0-http-workload-target:0.4.0` (hash en CLAUDE.md §4).
- Este README y `tests/` no entran en la imagen (el Dockerfile solo copia `app/` y
  `requirements.txt`).
