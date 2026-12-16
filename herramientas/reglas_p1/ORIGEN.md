# Copia congelada de las reglas de P1

- **Origen:** `p0-testbed/p0-controller-auto/`, copiado el 15-12-2026 sin cambiar ni un byte. Huellas en `SHA256SUMS`.
- **Configuración:** `config.k8s.yaml`, la del orquestador desplegado. El fichero dice `actuation_enabled: true`; `herramientas/evaluar_reglas.py` lo pone siempre a `false` y además quita a estos módulos el acceso a comandos y a la red.
- **No se edita.** Los cambios de la versión «adaptada a P3» están en `herramientas/evaluar_reglas.py` (`adaptar_reglas` y `adaptar_filas`), no aquí.
- Si cambian las reglas de P1, se hace otra copia con otro nombre: las respuestas guardadas dicen con qué huellas se calcularon.
