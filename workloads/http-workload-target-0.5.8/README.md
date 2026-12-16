# http-workload-target 0.5.8 · versión que GASTA MÁS a propósito (avería 55 de P3)

La canónica 0.5.0 más un cambio que multiplica la CPU por petición sin cambiar nada de lo que ve
el usuario (diseño aprobado por el autor el 15-12-2026; `CLAUDE.md` §7.1, «Averías 53–57»).

**Novedad declarada:** informe de integridad de la ventana. Por cada evento, el target comprueba la
ventana entera del orden de llegada de su fuente (eventos que faltan, repetidos y tardíos, racha
más larga, percentiles del salto entre eventos). La ventana pasa de 6144 a 32768 eventos por fuente
(256 KiB) para cubrir varios minutos de tráfico.

**Defecto:** el informe se rehace **desde cero en cada petición** (ordena y recorre los 32768
elementos) en vez de actualizarse con el evento nuevo. Es un coste fijo por petición, no depende
de cuánto tráfico haya habido.

**Medido en local** (15-12-2026, Docker en management con 0,32 CPU y 80 MiB, 20 peticiones/s
durante 40 s, una versión cada vez):

| | 0.5.0 | 0.5.8 |
|---|---|---|
| CPU por petición | 5,0 ms | 11,4 ms |
| CPU con 20 peticiones/s | 0,108 núcleos | 0,234 núcleos |
| Respuestas 200 | 800 de 800 | 800 de 800 |
| Latencia mediana / p95 | 5 / 22 ms | 12 / 38 ms |
| Periodos estrangulados | 43 de 766 | 99 de 751 |
| Memoria máxima | 42,4 MiB | 42,7 MiB |

- Por qué 20 peticiones/s y no las 100 del fondo: con 100/s la 0.5.8 llegaría al límite de 320m y
  sería una avería de CPU y latencia (la 11), no de coste.
- Log de arranque: `window integrity report enabled: every event checks the window of its source`.
- Solo cambia `app/main.py`; `journal.py`, `sources.py`, `workers.py`, `requirements.txt` y el
  Dockerfile son los de la 0.5.0.
- Imagen: `192.168.0.65:5000/p0-http-workload-target:0.5.8`. Este README no entra en la imagen.
