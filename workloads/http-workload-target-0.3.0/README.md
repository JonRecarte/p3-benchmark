# http-workload-target 0.3.0 · candidata a versión CANÓNICA (averías 21–25 de P3)

0.2.4 (la canónica hasta hoy) con **disco** (decisiones D1–D5 de las averías de disco, aprobadas
por el autor el 08-12-2026). Sin averías se comporta como la 0.2.4: mismas rutas y respuestas,
mismo almacén (80 escrituras/s por réplica), `/health` y `/ready` sin tocar el disco.

**Lo nuevo (`app/journal.py` y `app/main.py`):**

| Pieza | Dónde | Qué hace |
|---|---|---|
| Registro de eventos | `DATA_DIR/journal/` (`/data`, volumen propio) | Cada `POST /data` añade una línea JSON (~230 B). Ficheros de `JOURNAL_SEGMENT_MB` (4); al cambiar de fichero borra los más viejos mientras el registro pase de `JOURNAL_RETENTION_MB` (96). Un solo escritor agrupa los registros y escribe desde un hilo |
| Eventos de los clients (`store: true`) | — | Duraderos: esperan a su `fdatasync` dentro de una conexión del almacén. La escritura tarda máx(`STORE_WRITE_MS`, `fdatasync`): con el disco sano, 100 ms como en la 0.2.4 (D4) |
| Resto del tráfico | — | Se confirma al encolar; `fdatasync` cada `JOURNAL_SYNC_MS` (200). La cola es acotada (`JOURNAL_MAX_PENDING`, 1024): si el disco no da abasto, las peticiones esperan (latencia) |
| Registro fallando | — | Si una escritura falla (volumen lleno, error de E/S), cada petición espera a su propia escritura y recibe 500 mientras siga fallando. Log: `journal write failed in /data/journal: [Errno 28] No space left on device` (como mucho cada 30 s) y `journal recovered after …` |
| Temporales | `DATA_DIR/tmp/` | Directorio temporal de la aplicación; se vacía al arrancar |
| Caché de referencia | `CACHE_DIR` (`/tmp/refcache`, almacenamiento temporal del pod) | 5 s después de arrancar escribe `CACHE_MB` (48) a `CACHE_BUILD_MBS` (2 MB/s). Cuenta para el límite de `ephemeral-storage` (avería 25) |
| Caché de página | — | Tras cada `fdatasync` suelta las páginas (`posix_fadvise(DONTNEED)`) para que el disco no infle la memoria del contenedor (riesgo para 15–17) |
| `/admin/journal` | — | Para el motor: estado del registro, latencia de los lotes, volumen (tamaño, libre, uso de cada directorio de primer nivel) y caché. Oculto en el log de acceso; las herramientas no alcanzan `/admin/*` |

- Necesita el volumen montado en `/data` (manifests/target-data/). Sin volumen crea `/data` en
  la capa escribible del contenedor (almacenamiento temporal, sin tope): no debe desplegarse así.
- Corre como root (como la 0.2.4): puede escribir en el volumen local sin cambiar permisos.
- Imagen: `192.168.0.65:5000/p0-http-workload-target:0.3.0` (sin construir todavía; hash en
  CLAUDE.md §4 cuando se construya).
- Este README y `tests/` no entran en la imagen (el Dockerfile solo copia `app/`).
