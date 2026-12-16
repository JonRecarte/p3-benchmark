# source-registry 1.0.0

Registro de fuentes de datos: el **servicio externo** de las averías 40 y 41 de P3 (decididas
por el autor el 10-12-2026; `CLAUDE.md` §7.1). Este README no entra en la imagen
(`.dockerignore`).

## Qué es

Un servicio HTTP pequeño «de otro equipo» del que depende el target canónico 0.5.0: el target
valida el `source_id` de cada `POST /data` contra él (`SOURCE_REGISTRY_URL`), con 20 s de caché
por fuente y fallo cerrado (503 si no puede validar).

| Ruta | Respuesta |
|---|---|
| `GET /v1/sources/<source_id>` | 200 `{"source_id", "status": "active", "tenant", …}` si el identificador tiene el formato de los gateways (`SOURCE_ID_PATTERN`); 404 si no |
| `GET /health` | 200 `{"status": "ok"}` |

Solo biblioteca estándar (`ThreadingHTTPServer`), sin estado y sin log de acceso. SIGTERM lo
para.

## Dónde corre

**Fuera de Kubernetes**, en el host de management: contenedor Docker `source-registry`, red del
host, puerto 8099, política de reinicio `unless-stopped` (`scenarios/_externo.py arrancar`).
Imagen `192.168.0.65:5000/source-registry:1.0.0`. Las herramientas evaluadas no tienen ningún
mando sobre él.

## Las averías

- **40:** `docker pause` (se cuelga: el núcleo sigue aceptando conexiones y nadie contesta).
- **41:** lo mismo, con un proceso desacoplado en management que hace `docker unpause` a los
  `duracion_s`.

## Variables

| Variable | Por defecto |
|---|---|
| `PORT` | 8099 |
| `LISTEN_HOST` | 0.0.0.0 |
| `SOURCE_ID_PATTERN` | `^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$` |
| `TENANT` | p0 |

## Pruebas

`python3 -m unittest discover -s tests` (4 pruebas).
