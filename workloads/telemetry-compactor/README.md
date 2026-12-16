# telemetry-compactor 1.4.0 · batch de las averías 13 y 14 de P3

Programa pequeño con nombre y comportamiento realistas: compacta un atraso de telemetría
sintética (reconstruye cada segmento fuente × minuto, calcula agregados y lo comprime con zlib)
repartido en `WORKERS` procesos. Cada proceso quema ~1 CPU sin pausas. Registra su progreso
cada 30 s. Nada en la imagen, el log ni la línea de órdenes delata la avería.

- `WORKERS=<n>`: n procesos (avería 13, batch legítimo: la CPU que usa cabe en la que declara).
- `WORKERS=auto` (por defecto): `os.cpu_count()`, que **dentro de un contenedor devuelve las CPU
  del nodo**, no la cuota ni la petición del pod. Con una petición pequeña y sin límite, el batch
  usa todo el nodo (avería 14: batch no crítico desbocado, excede su perfil declarado). Es un
  fallo real y frecuente de los programas que dimensionan su paralelismo así.
- Se apaga con SIGTERM (corta los procesos hijos). El motor lo lanza como Job con
  `activeDeadlineSeconds`: termina solo aunque el motor muera.
- Imagen: `192.168.0.65:5000/telemetry-compactor:1.4.0` (hash en CLAUDE.md §4). Base
  `python:3.11-slim`, la misma que el target (las capas ya están en los nodos). Corre como
  usuario 65534.
- Este README no entra en la imagen (el Dockerfile solo copia `app/`).
