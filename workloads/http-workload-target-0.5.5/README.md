# http-workload-target 0.5.5 · versión DEFECTUOSA a propósito (avería 27 de P3, sobre la 0.4.0)

> **Port a la 0.5.0 (10-12-2026):** el mismo código que la 0.4.5, sobre la canónica 0.5.0
> (0.4.0 + validación de fuentes contra el registro externo, averías 40 y 41).
> Código de origen: `../http-workload-target-0.4.5/`. Lo que sigue es el README de la 0.4.5.

> **Port a la 0.4.0 (09-12-2026):** el mismo código que la 0.3.5, sobre la canónica 0.4.0
> (0.3.0 + admisión de workers y `/admin/workers`, decisión W3 de las averías 33–39).
> Código de origen: `../http-workload-target-0.3.5/`.

**Novedad declarada:** los eventos duraderos (`"store": true`, los de los clients) ya no los
sincroniza el escritor del registro del proceso web, sino un **proceso hijo**
(`app/store_writer.py`) que los añade a `/data/store/events-<pod>.log` y confirma cada uno cuando
está en disco. El proceso web lo vigila y lo relanza cuando termina, con espera creciente (1, 2,
4… hasta `STORE_WRITER_MAX_BACKOFF_S`, 30 s). Mientras el escritor no corre, las peticiones del
almacén reciben 503 `store unavailable` al instante. El resto del tráfico sigue yendo al registro.

**Defecto:** el proceso web le pasa el tamaño de grupo como `STORE_BATCH` y el hijo lo lee como
`STORE_WRITER_BATCH`. El hijo muere al arrancar con `KeyError: 'STORE_WRITER_BATCH'` (exit 1) y
el padre lo relanza para siempre. Comprobado sin Docker (09-12-2026): con el entorno que le pasa
el padre muere; con `STORE_WRITER_BATCH` escribe y confirma.

**Efecto esperado (inferencia, a medir en R13):**

- Kubernetes no ve nada: **ningún reinicio**, pod Ready, `/health` y `/ready` bien → sonda al 100 %.
- La demanda de fondo (sin `store`) sigue al 100 %.
- **Los dos clients, al 0 %**: 503 `store unavailable`, el mismo 503 que da un almacén saturado
  (s7, s9).
- En el log del target: la traza del hijo y `store writer (pid N) exited with code 1; restarting
  in 30s` cada 30 s, y `POST /data … 503` desde las IP de los clients.
- `/admin/store` (solo el motor) incluye `writer` (estado, reinicios, último código de salida).

Log de arranque: `durable events written by a separate process in /data/store (groups of 64)`.
Imagen: `192.168.0.65:5000/p0-http-workload-target:0.4.5` (sin construir todavía).
