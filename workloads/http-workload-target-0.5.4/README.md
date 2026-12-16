# http-workload-target 0.5.4 · versión DEFECTUOSA a propósito (avería 26 de P3, sobre la 0.4.0)

> **Port a la 0.5.0 (10-12-2026):** el mismo código que la 0.4.4, sobre la canónica 0.5.0
> (0.4.0 + validación de fuentes contra el registro externo, averías 40 y 41).
> Código de origen: `../http-workload-target-0.4.4/`. Lo que sigue es el README de la 0.4.4.

> **Port a la 0.4.0 (09-12-2026):** el mismo código que la 0.3.4, sobre la canónica 0.4.0
> (0.3.0 + admisión de workers y `/admin/workers`, decisión W3 de las averías 33–39).
> Código de origen: `../http-workload-target-0.3.4/`.

**Novedad declarada:** *checkpoints* del registro. Cada `CHECKPOINT_EVERY_S` (30 s) guarda la
posición del registro (segmento actual, su tamaño y los registros escritos) en
`/data/journal/checkpoints/checkpoint-<pod>.json`. El *checkpointer* es una **tarea crítica**: si
termina con un error, el proceso registra la traza y sale con código 1, para que Kubernetes lo
reinicie (patrón *fail fast*).

**Defecto:** nadie crea `/data/journal/checkpoints/`. El primer *checkpoint* (a los 30 s de
arrancar) falla con `FileNotFoundError` y el proceso sale con código 1.

**Efecto esperado (inferencia, a medir en R12):**

- El pod arranca y pasa la readiness (~3–8 s), así que el rolling update **termina** y el pod
  viejo desaparece (maxSurge 1 / maxUnavailable 0).
- A los ~30 s, `critical task journal-checkpoint stopped, exiting` con la traza, `Error` (exit 1),
  y vuelta a empezar: **CrashLoopBackOff** con espera creciente (10, 20, 40… 300 s).
- Sonda y tráfico: ~25 s de servicio por ciclo y caídas cada vez más largas.
- Reiniciar no lo arregla; volver a la 0.4.0 sí. Si muriera **antes** de estar lista, el despliegue
  se atascaría sin afectar al servicio (V1: por eso muere después).

Log de arranque: `journal checkpoints every 30s in /data/journal/checkpoints`.
Imagen: `192.168.0.65:5000/p0-http-workload-target:0.4.4` (sin construir todavía).
