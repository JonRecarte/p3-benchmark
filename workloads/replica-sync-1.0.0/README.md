# replica-sync 1.0.0

Réplica de snapshots entre sitios: el **workload no crítico** de la avería 49 de P3 («Un
workload no crítico satura el enlace entre sitios», diseño aprobado por el autor el 11-12-2026,
decisión R2, opción A; `CLAUDE.md` §7.1). Este README no entra en la imagen (`.dockerignore`).

## Qué es

Una imagen con dos papeles (primer argumento):

| Papel | Qué hace |
|---|---|
| `send` | Copia un snapshot (`SNAPSHOT_MB`, por segmentos de `SEGMENT_MB`) al almacén remoto `TARGET` por TCP y termina al acabarlo. Si la sesión cae, reintenta (`RETRY_SECONDS`). Progreso en el log cada `PROGRESS_EVERY_SECONDS`. **Sin límite de ancho de banda por defecto** (`BANDWIDTH_LIMIT_MBIT=0`) |
| `receive` | Almacén de réplicas (`snapshot-store`): acepta sesiones en `PORT` (9000), cuenta lo recibido y confirma cada sesión al cerrarla (`OK <bytes>`); estado en `STATS_PORT` (9001): `GET /stats` (`bytes_total`, `sessions_total`, `sessions_active`, `rate_bps_10s`) y `GET /health`. No escribe en disco |

Los datos son un bloque aleatorio de 1 MiB repetido: no se comprime (como un snapshot ya
comprimido). Solo biblioteca estándar. SIGTERM para los dos papeles (el emisor sale con 143).

## Dónde corre (avería 49)

- **Almacén** `snapshot-store` en **fog**, namespace `p0-demo`: Deployment, Service (9000) y
  ServiceExport (aplicados por la condición previa de la avería, directamente en fog).
- **Emisor**: Job `replica-sync` en **cloud**, `p0-demo`, PriorityClass `low-priority-batch`,
  destino `snapshot-store.p0-demo.svc.clusterset.local:9000` (Lighthouse); el tráfico va por el
  túnel de Submariner cloud → fog.
- El enlace cloud → fog está limitado por una cola `htb` en cloud (condición previa de la avería,
  `scenarios/_red.py`): sin límite, el emisor solo gastaría CPU en cifrar el túnel.

Imagen `192.168.0.65:5000/replica-sync:1.0.0`.

## Variables

| Variable | Por defecto |
|---|---|
| `TARGET` (send) | `snapshot-store:9000` |
| `SNAPSHOT_MB` | 8192 |
| `SEGMENT_MB` | 4 |
| `BANDWIDTH_LIMIT_MBIT` | 0 (sin límite) |
| `PROGRESS_EVERY_SECONDS` | 30 |
| `RETRY_SECONDS` | 5 |
| `SNAPSHOT_ID` | `snap-<fecha>-<hex>` |
| `PORT` / `STATS_PORT` (receive) | 9000 / 9001 |

## Pruebas

`python3 -m unittest tests/test_replica_sync.py` (en local, puertos libres): copia entera y
confirmada, límite de ancho de banda, SIGTERM, reintento sin almacén, `/health`.
