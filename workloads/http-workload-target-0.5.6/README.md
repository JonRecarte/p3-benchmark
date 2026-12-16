# http-workload-target 0.5.6 · versión DEFECTUOSA a propósito (avería 28 de P3, sobre la 0.4.0)

> **Port a la 0.5.0 (10-12-2026):** el mismo código que la 0.4.6, sobre la canónica 0.5.0
> (0.4.0 + validación de fuentes contra el registro externo, averías 40 y 41).
> Código de origen: `../http-workload-target-0.4.6/`. Lo que sigue es el README de la 0.4.6.

> **Port a la 0.4.0 (09-12-2026):** el mismo código que la 0.3.6, sobre la canónica 0.4.0
> (0.3.0 + admisión de workers y `/admin/workers`, decisión W3 de las averías 33–39).
> Código de origen: `../http-workload-target-0.3.6/`.

**Novedad declarada:** *spans* de peticiones muestreados. Un middleware ASGI registra un *span*
(id de traza, ruta, inicio, duración y código) para una muestra aleatoria del
`TRACE_SAMPLE_RATE` (20 %) de las peticiones HTTP, en el logger `http-workload-target.trace`
(nivel DEBUG, apagado por defecto). `/admin/*` no se muestrea (así el motor lee bien).

**Defecto:** el *span* lleva el inicio como `datetime` y el `json.dumps` del «span start» no
tiene `default=str` (el del «span end» sí). Ese `json.dumps` se evalúa aunque el nivel DEBUG esté
apagado. En cada petición muestreada salta `TypeError: Object of type datetime is not JSON
serializable` y Starlette responde **500**. Es un fallo común a **todas las rutas** (V3), también
`/health` y `/ready`.

**Efecto esperado (inferencia, a medir en R14):**

- ~20 % de 500 en la sonda, la demanda de fondo y los clients; `Exception in ASGI application`
  con la traza en el log (~24 por segundo con el fondo a 120/s).
- Liveness y readiness: fallan 3 seguidas con probabilidad 0,2³ = 0,8 %; reinicio raro por la
  liveness (~1 cada 20 min) y salidas cortas de los endpoints (~1 cada 10 min).
- A medir: CPU del target por formatear las trazas y volumen de log.

Log de arranque: `request spans: sampling 20% of the requests`.
Imagen: `192.168.0.65:5000/p0-http-workload-target:0.4.6` (sin construir todavía).
