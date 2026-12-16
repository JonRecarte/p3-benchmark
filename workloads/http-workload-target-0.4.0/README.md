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
