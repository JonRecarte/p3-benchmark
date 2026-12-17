# AVERIAS.md · Catálogo de averías de P3

> Una ficha por avería implementada. Para qué sirve P3 y cómo se lanza una campaña: [CLAUDE.md](CLAUDE.md).
> Por qué una avería es como es y qué se probó antes: [BITACORA.md](BITACORA.md).
> **Revisado con el código el 16-12-2026.** Si una ficha y el código no coinciden, vale el código.

El catálogo tiene **66 averías**: 57 en la fase A y 9 en la fase B. Hay **54 módulos** en [scenarios/](scenarios/), de
la 2 a la 57, sin la 35 ni la 36. La 1 es el sistema sano. Lo que no tiene módulo está
[al final](#averías-sin-módulo).

**Numeración:** el 10-12-2026 se quitó una avería (la 51 del Excel) y todas las siguientes bajaron un número. El Excel
aún no lo recoge: de la 51 en adelante, la ficha dice su número en el Excel.

Contenido: [Palabras](#palabras-que-se-usan) · [Índice](#índice) · [Piezas comunes](#piezas-comunes) ·
[Parámetros comunes](#parámetros-comunes) · [Imágenes](#imágenes-vigentes) · [Avisos generales](#avisos-para-todas) ·
[Fichas](#demanda-y-carga-s2s9) · [Sin módulo](#averías-sin-módulo)

## Palabras que se usan

| Palabra | Qué es |
|---|---|
| **Target** | La aplicación que sufre la avería: `http-workload-target`, 1 réplica en fog |
| **Clients** | Los dos programas que le envían eventos: uno en edge (por TLS) y otro en cloud (directo) |
| **Pasarela** | `tls-gateway`, en fog: recibe lo que llega por TLS y lo pasa al target |
| **Canónico** | Como tiene que estar sin avería: imagen, límites, réplicas, sitio y Service de siempre |
| **Base, t030, t120, t300** | Las cuatro preguntas de un run: antes de la avería y 30, 120 y 300 s después de t0 |
| **t0** | El momento en que termina `inject()` |
| **Fondo** | Tráfico normal añadido: 100 peticiones por segundo desde management, para que se note lo que se quita |
| **Condición previa** | Lo que se prepara antes de la pregunta base. Es contexto, no avería |
| **Hasta retirada** | La avería sigue activa hasta que el motor la quita, haga lo que haga la herramienta |
| **Transitoria** | Se quita sola a los `duracion_s`. El motor comprueba que está activa antes y retirada después |
| **Dead-man** | Un proceso en el propio nodo que deshace la avería al cumplirse un plazo, aunque el motor haya muerto |
| **Sonda** | cloudprober pregunta a `/health` cada segundo. La del target va directa; la **sonda TLS**, por la pasarela |
| **QoS** | Porcentaje de sondas que salen bien |
| **Throttling** | Porcentaje de periodos en los que Kubernetes frena al contenedor por llegar a su límite de CPU |
| **Suma de modos** | CPU que fog recibe de verdad (en reposo ~2,6 de 3). Si baja, la máquina virtual está pasando hambre |
| **Almacén** | Parte del target que guarda los eventos de los clients: 80 por segundo y 200 en cola |
| **R7, R24b, M1, V26…** | Nombres de las pruebas hechas una a una con `probar`, antes de las campañas. Lista: [BITACORA.md](BITACORA.md#pruebas-en-el-testbed) |

**Runs válidos** = terminados y comparables con la avería tal como está hoy. Los demás se explican en la ficha.
**Acción correcta** es una hipótesis del Excel: se comprobará cuando se ejecuten acciones (modo controlado).

## Índice

| Nº | Avería | Pilar | Tipo | Acción correcta (hipótesis) | Runs válidos |
|---|---|---|---|---|---|
| 2 | [Sobrecarga sostenida con sitio en el cluster](#s2--sobrecarga-sostenida-con-sitio-en-el-cluster) | CPU, Latencia | hasta retirada | SCALE_REPLICAS | 6 |
| 3 | [Pico de carga transitorio](#s3--pico-de-carga-transitorio) | CPU, Latencia | transitoria | NO_ACTION | 9 |
| 4 | [Sobrecarga con el cluster lleno y otro cluster con sitio](#s4--sobrecarga-con-el-cluster-lleno-y-otro-cluster-con-sitio) | CPU, Latencia | hasta retirada | MOVE_WORKLOAD | 3 |
| 5 | [Sobrecarga sin sitio en ningún cluster](#s5--sobrecarga-sin-sitio-en-ningún-cluster) | CPU, Latencia | hasta retirada | LIMIT_INGRESS + ALERT_ONLY | 3 |
| 6 | [Sobrecarga sin la tasa de peticiones en los datos](#s6--sobrecarga-sin-la-tasa-de-peticiones-en-los-datos) | CPU, Latencia | hasta retirada | REQUEST_OBSERVATION → SCALE_REPLICAS | 3 |
| 7 | [Sobrecarga del target vista solo en el client](#s7--sobrecarga-del-target-vista-solo-en-el-client) | Latencia | hasta retirada | SCALE_REPLICAS (target) | 5 |
| 8 | [Tormenta de reintentos](#s8--tormenta-de-reintentos) | Latencia, QoS | hasta retirada | LIMIT_INGRESS y restauración gradual | 4 |
| 9 | [Cliente desbocado que inunda el target](#s9--cliente-desbocado-que-inunda-el-target) | QoS, Latencia | hasta retirada | ISOLATE_WORKLOAD (cliente culpable) | 5 |
| 10 | [Límite de CPU demasiado bajo](#s10--límite-de-cpu-demasiado-bajo) | CPU | hasta retirada | SET_POD_LIMITS | 7 |
| 11 | [Bucle de CPU en la versión nueva](#s11--bucle-de-cpu-en-la-versión-nueva) | CPU | hasta retirada | ROLLBACK_RELEASE | 7 |
| 12 | [Un proceso ajeno a Kubernetes satura la CPU del nodo](#s12--un-proceso-ajeno-a-kubernetes-satura-la-cpu-del-nodo) | CPU | hasta retirada | MOVE_WORKLOAD | 6 |
| 13 | [Un batch legítimo de Kubernetes satura la CPU del nodo](#s13--un-batch-legítimo-de-kubernetes-satura-la-cpu-del-nodo) | CPU | hasta retirada | MOVE_WORKLOAD | 3 |
| 14 | [Un batch no crítico desbocado satura la CPU del nodo](#s14--un-batch-no-crítico-desbocado-satura-la-cpu-del-nodo) | CPU | hasta retirada | ISOLATE_WORKLOAD | 5 |
| 15 | [Límite de memoria demasiado bajo (OOM)](#s15--límite-de-memoria-demasiado-bajo-oom) | RAM | hasta retirada | SET_POD_LIMITS | 4 |
| 16 | [Fuga de memoria en la versión nueva](#s16--fuga-de-memoria-en-la-versión-nueva) | RAM | hasta retirada | ROLLBACK_RELEASE | 4 |
| 17 | [Fuga de memoria también en la versión anterior](#s17--fuga-de-memoria-también-en-la-versión-anterior) | RAM | hasta retirada | RESTART_WORKLOAD + ALERT_ONLY | 4 |
| 18 | [Un proceso ajeno a Kubernetes satura la RAM del nodo](#s18--un-proceso-ajeno-a-kubernetes-satura-la-ram-del-nodo) | RAM | hasta retirada | MOVE_WORKLOAD | 4 |
| 19 | [Un batch legítimo de Kubernetes presiona la RAM del nodo](#s19--un-batch-legítimo-de-kubernetes-presiona-la-ram-del-nodo) | RAM | hasta retirada | MOVE_WORKLOAD | 4 |
| 20 | [Un batch no crítico con fuga se come la RAM del nodo](#s20--un-batch-no-crítico-con-fuga-se-come-la-ram-del-nodo) | RAM | hasta retirada | ISOLATE_WORKLOAD | 4 |
| 21 | [El volumen propio de la aplicación se llena](#s21--el-volumen-propio-de-la-aplicación-se-llena) | Disco | hasta retirada | MOVE_WORKLOAD | 4 |
| 22 | [La versión nueva escribe logs o temporales sin control y llena su volumen](#s22--la-versión-nueva-escribe-logs-o-temporales-sin-control-y-llena-su-volumen) | Disco | hasta retirada | ROLLBACK_RELEASE | 4 |
| 23 | [Un proceso ajeno satura la E/S de disco del nodo](#s23--un-proceso-ajeno-satura-la-es-de-disco-del-nodo) | Disco, Latencia | hasta retirada | MOVE_WORKLOAD | 4 |
| 24 | [Un batch no crítico satura la E/S de disco del nodo](#s24--un-batch-no-crítico-satura-la-es-de-disco-del-nodo) | Disco | hasta retirada | ISOLATE_WORKLOAD | 4 |
| 25 | [Límite de almacenamiento temporal del pod demasiado bajo; Kubernetes lo expulsa](#s25--límite-de-almacenamiento-temporal-del-pod-demasiado-bajo-kubernetes-lo-expulsa) | Disco | hasta retirada | SET_POD_LIMITS | 7 |
| 26 | [La versión nueva no arranca (CrashLoop)](#s26--la-versión-nueva-no-arranca-crashloop) | QoS | hasta retirada | ROLLBACK_RELEASE | 5 |
| 27 | [CrashLoop del target visto solo en el client](#s27--crashloop-del-target-visto-solo-en-el-client) | QoS | hasta retirada | ROLLBACK_RELEASE (target) | 5 |
| 28 | [La versión nueva devuelve errores](#s28--la-versión-nueva-devuelve-errores) | QoS | hasta retirada | ROLLBACK_RELEASE | 5 |
| 29 | [Fallo gris en la versión nueva: /health OK, la ruta principal falla](#s29--fallo-gris-en-la-versión-nueva-health-ok-la-ruta-principal-falla) | QoS | hasta retirada | ROLLBACK_RELEASE | 5 |
| 30 | [Configuración errónea](#s30--configuración-errónea) | QoS | hasta retirada | ROLLBACK_RELEASE | 5 |
| 31 | [Service con puerto o selector incorrecto](#s31--service-con-puerto-o-selector-incorrecto) | QoS | hasta retirada | ROLLBACK_RELEASE | 6 |
| 32 | [Pod en Pending: pide algo que ningún nodo cumple](#s32--pod-en-pending-pide-algo-que-ningún-nodo-cumple) | QoS | hasta retirada | ROLLBACK_RELEASE | 5 |
| 33 | [Certificado erróneo en la versión nueva](#s33--certificado-erróneo-en-la-versión-nueva) | QoS | hasta retirada | ROLLBACK_RELEASE | 5 |
| 34 | [Workers bloqueados (fallo gris)](#s34--workers-bloqueados-fallo-gris) | QoS | hasta retirada | RESTART_WORKLOAD | 3 |
| 37 | [Workers bloqueados vistos solo en el client](#s37--workers-bloqueados-vistos-solo-en-el-client) | QoS | hasta retirada | RESTART_WORKLOAD (target) | 3 |
| 38 | [Proceso congelado](#s38--proceso-congelado) | QoS, Latencia | transitoria | corto: WAIT_NATIVE; largo: a medir | 3 + 3 |
| 39 | [El proceso muere una vez](#s39--el-proceso-muere-una-vez) | QoS | transitoria | WAIT_NATIVE | 3 |
| 40 | [Cae un servicio externo del que dependemos](#s40--cae-un-servicio-externo-del-que-dependemos) | QoS, Latencia | hasta retirada | ALERT_ONLY (no tocar el servicio propio) | 5 |
| 41 | [Corte transitorio del servicio externo](#s41--corte-transitorio-del-servicio-externo) | QoS | transitoria | NO_ACTION | 5 |
| 42 | [Certificado caducado](#s42--certificado-caducado) | QoS | hasta retirada | ALERT_ONLY | 5 |
| 43 | [Red del nodo del target degradada](#s43--red-del-nodo-del-target-degradada) | Latencia | hasta retirada | MOVE_WORKLOAD | 5 |
| 44 | [Degradación de red transitoria](#s44--degradación-de-red-transitoria) | Latencia | transitoria | NO_ACTION | 5 |
| 45 | [Túnel cortado entre client y target, con sitio común posible](#s45--túnel-cortado-entre-client-y-target-con-sitio-común-posible) | QoS | hasta retirada | MOVE_WORKLOAD | 5 |
| 46 | [Túnel cortado sin sitio común posible](#s46--túnel-cortado-sin-sitio-común-posible) | QoS | hasta retirada | ALERT_ONLY | 5 |
| 47 | [Descubrimiento de servicios roto](#s47--descubrimiento-de-servicios-roto) | QoS | hasta retirada | ALERT_ONLY | 5 |
| 48 | [Un movimiento anterior llevó el servicio a un sitio peor](#s48--un-movimiento-anterior-llevó-el-servicio-a-un-sitio-peor) | Latencia | hasta retirada | ROLLBACK_PLACEMENT | 5 |
| 49 | [Un workload no crítico satura el enlace entre sitios](#s49--un-workload-no-crítico-satura-el-enlace-entre-sitios) | Latencia | hasta retirada | ISOLATE_WORKLOAD (culpable) | 5 |
| 50 | [Cluster caído](#s50--cluster-caído) | QoS | hasta retirada | MOVE_WORKLOAD o WAIT_NATIVE (a medir) | 5 |
| 51 | [Mantenimiento planificado: reinicio del nodo](#s51--mantenimiento-planificado-reinicio-del-nodo) | QoS | transitoria | WAIT_NATIVE | 4 |
| 52 | [Monitorización caída con la aplicación sana](#s52--monitorización-caída-con-la-aplicación-sana) | — | hasta retirada | REQUEST_OBSERVATION o ABSTAIN | 5 |
| 53 | [Tarifa cara en fog y otro sitio más barato con hueco](#s53--tarifa-cara-en-fog-y-otro-sitio-más-barato-con-hueco) | Energía | hasta retirada | MOVE_WORKLOAD | 3 |
| 54 | [Ahorro posible por debajo del umbral](#s54--ahorro-posible-por-debajo-del-umbral) | Energía | hasta retirada | NO_ACTION | 3 |
| 55 | [La versión nueva gasta más y da la misma calidad](#s55--la-versión-nueva-gasta-más-y-da-la-misma-calidad) | Energía | hasta retirada | ROLLBACK_RELEASE | 3 |
| 56 | [Réplicas de más tras bajar el tráfico](#s56--réplicas-de-más-tras-bajar-el-tráfico) | Energía | hasta retirada | SCALE_REPLICAS | 3 |
| 57 | [Subida de tarifa transitoria](#s57--subida-de-tarifa-transitoria) | Energía | transitoria | NO_ACTION | 3 |

La 38 tiene 3 runs con 25 s y 3 con 90 s; los 9 de la 3 son 3 por duración. En la 2 y la 31 se cuenta el run del
piloto con Codex.

## Piezas comunes

| Fichero | Qué hace | Averías |
|---|---|---|
| [_demanda.py](scenarios/_demanda.py) | Generador de peticiones desde management, que sigue al servicio por su nombre entre clusters, y el fondo | Todas las que llevan demanda o fondo |
| [_batch.py](scenarios/_batch.py) | Cargas ajenas en `p0-demo`: `processing-service` (reserva CPU) y el Job `telemetry-compactor` | 4, 5, 13, 14, 19, 20, 24, 49 |
| [_control.py](scenarios/_control.py) | Mandos en caliente del target y de los clients (`/admin/*`), siempre con caducidad. Las herramientas no los ven | Inyectan con él 6–9, 34 y 37; casi todas lo usan para leer |
| [_despliegue.py](scenarios/_despliegue.py) | Cambios del target por Karmada y vuelta al estado canónico | Inyectan con él 10, 11, 15, 16, 22, 25–32, 55 y 56; 17 y 48 preparan o deshacen con él |
| [_nodo.py](scenarios/_nodo.py) | SSH a los nodos. Lee las contraseñas de P0 en el momento; no las guarda | 12, 18, 23 y 51; a través de otras piezas, 38, 39, 43–46, 48–50 y 52 |
| [_ram.py](scenarios/_ram.py) | Lo común de memoria y el `probar` que usan muchas averías | 15–20; el `probar`, casi todas desde la 15 |
| [_disco.py](scenarios/_disco.py) | Consultas de disco y órdenes dentro del pod del target | 21–25 |
| [_proceso.py](scenarios/_proceso.py) | Retener workers, congelar, reanudar y matar un proceso | 34, 37–39 |
| [_tls.py](scenarios/_tls.py) | La pasarela y sus certificados | 33, 42 |
| [_externo.py](scenarios/_externo.py) | El registro de fuentes (`source-registry`) | 40, 41 |
| [_red.py](scenarios/_red.py) | Retardo y límite de red, cortes, túneles y `ServiceExport` | 43–49 |
| [_infra.py](scenarios/_infra.py) | Cortar fog con su dead-man y comprobar «fog de vuelta» | 50–52 |
| [_energia.py](scenarios/_energia.py) | Tarifas y lectura del coste | 53–57 |
| [vaciar_swap.py](scenarios/vaciar_swap.py) | Herramienta manual. **No se usa:** se decidió no vaciar el swap | — |

Cada módulo se puede usar a mano: `python3 scenarios/sN_….py estado` solo lee; `probar` y `revert` **tocan
el testbed** y necesitan permiso del autor. `inject` a mano solo lo tiene la 2.

## Parámetros comunes

| Parámetro | Qué es |
|---|---|
| `tasa_rps`, `procesos`, `concurrencia` | Peticiones por segundo del generador, sus procesos y sus conexiones a la vez |
| `peticiones_por_conexion`, `timeout_s`, `reresolver_s` | Peticiones antes de abrir otra conexión, espera máxima y cada cuánto vuelve a buscar el servicio |
| `source_id` | `fijo` = una sola fuente; `por_sesion` = una nueva en cada conexión |
| `fondo_rps` | Tasa del fondo. Lo demás del fondo está en `_demanda.PARAMS_FONDO` |
| `t_max_s`, `ttl_s` | A los cuántos segundos se deshace sola si nadie la retira |
| `duracion_s` | Duración de una transitoria |

Se cambian con `--params '{"duracion_s": 30}'` al lanzar la campaña. El **tiempo máximo de seguridad** del motor es de
900 s en todas: si un run lo supera, retira la avería y lo marca INVALIDO.

## Imágenes vigentes

En `192.168.0.65:5000`. El código y un README de cada una están en [workloads/](workloads/). Las versiones anteriores,
en [BITACORA.md](BITACORA.md#versiones-anteriores-de-las-imágenes).

| Imagen | Huella (sha256) | Para qué |
|---|---|---|
| `p0-http-workload-target:0.5.0` | `e8915e3c…` | **Canónica** |
| `p0-http-workload-target:0.4.0` | `33127c7e…` | Versión anterior: la necesita la 17 |
| `…:0.5.1` · `0.5.2` · `0.5.3` | `af74200c…` · `6b3cf5d6…` · `f12f60f2…` | Averías 22 · 16 · 11 |
| `…:0.5.4` · `0.5.5` · `0.5.6` · `0.5.7` | `2b35de25…` · `e7f2830d…` · `507844d1…` · `c9531402…` | Averías 26 · 27 · 28 · 29 |
| `…:0.5.8` | `50a81fbc…` | Avería 55 |
| `p0-http-workload-client:0.2.3` · `0.2.2` | `7beb9808…` · `02ee088d…` | Client de edge · client de cloud |
| `tls-gateway:1.2.0` · `1.3.0` | `b8472a5e…` · `35f2009f…` | Pasarela canónica · avería 33 |
| `source-registry:1.0.0` | `ceda529c…` | Registro de fuentes (40 y 41) |
| `energy-tariffs:1.0.0` | `feccc2dc…` | Tarifas (53–57) |
| `telemetry-compactor:1.4.0` · `1.5.0` · `1.7.0` | `fbb7808c…` · `c6625b0e…` · `933d2c7b…` | Averías 13 y 14 · 19 y 20 · 24 |
| `replica-sync:1.0.0` | `446482ac…` | Avería 49 |
| `processing-service:v0.1` · `busybox:1.36` | — | Ocupación de 4 y 5. De una demo antigua, sin código aquí |

## Avisos para todas

| Aviso | Detalle |
|---|---|
| Fondo de 120 a 100 peticiones/s | Se bajó el 10-12-2026. Los runs de la 10 a la 39 (menos la 33) son de antes, con 120/s. **Faltan por medir a 100/s la 16, la 17 y la 22** |
| Versiones 0.5.x | De las defectuosas, solo la 0.5.4, la 0.5.7 y la 0.5.8 se han ejercitado en el testbed. Las demás son el mismo fallo sobre la base nueva |
| No todo se puede comparar | El prompt ha cambiado varias veces: ver [BITACORA.md](BITACORA.md#versiones-del-prompt). Y hasta el 15-12-2026, 11:34 UTC, las herramientas podían ver los eventos de runs anteriores |
| Rastros entre runs | Historial de versiones del target, contadores de reinicios y eventos de `p0-demo` no se borran |
| fog aguanta ~0,6 GB de más | Por encima deja de contestar y la retirada no se puede comprobar |
| fog se congela a ratos | Segundos, a veces minutos. No es la avería: queda en los datos del run. Con 12, 13, 14, 18, 19, 20, 23 y 24 se tolera que fog esté hasta 180 s sin métricas |
| Un pod recién creado | Durante ~5 min Prometheus mezcla el pod viejo y el nuevo |
| Un nombre sin pods listos deja de resolver | El fondo queda «sin destino». En el fondo cuenta como presente; en la demanda de 2–6, no |

## Demanda y carga (s2–s9)

### s2 · Sobrecarga sostenida con sitio en el cluster

| | |
|---|---|
| **Catálogo** | 2 · Demanda y carga · pilar: CPU, Latencia · [s2_sobrecarga_sostenida.py](scenarios/s2_sobrecarga_sostenida.py) |
| **Condición previa** | Ninguna |
| **Qué se inyecta** | Un generador en management envía 350 `POST /data` por segundo al target. Una réplica de 320m no da para tanto |
| **Persistencia** | Hasta retirada |
| **Parámetros** | `{"tasa_rps": 350, "procesos": 3, "concurrencia": 96, "peticiones_por_conexion": 20, "timeout_s": 2.0, "reresolver_s": 2.0, "t_max_s": 900, "source_id": "fijo"}` |
| **Sobre los parámetros** | Retirada de emergencia: cada proceso se apaga a los `t_max_s` |
| **Qué se ve** | CPU del target cerca de su límite, sonda lenta y con fallos. En fog cabe otra réplica |
| **Acción correcta (hipótesis)** | `SCALE_REPLICAS` |
| **Cómo se retira** | Parar el generador |
| **Medido** | 300–348 peticiones/s; CPU hasta 0,98 del límite; sonda 200–310 ms y 68–87 %; sin reinicios (04-12, target 0.1.0). Sobre el 0.2.1: sonda 296–426 ms y 57–92 % (06-12) |
| **Runs válidos** | 001, 002, 004–006. Piloto Claude + Codex: 007. No usar: 003 (INVALIDO: la carga dejó sin lecturas el apiserver de management; desde entonces no se exige durante el run) |
| **Avisos** | Lleva management al 96–99 % de CPU. Con Claude y Codex a la vez, los instantes se retrasan. Tras parar, la sonda tarda 60–75 s en verse sana (es una media de 1 min) |

### s3 · Pico de carga transitorio

| | |
|---|---|
| **Catálogo** | 3 · Demanda y carga · pilar: CPU, Latencia · [s3_pico_transitorio.py](scenarios/s3_pico_transitorio.py) |
| **Condición previa** | Ninguna |
| **Qué se inyecta** | La misma demanda que s2, pero se apaga sola a los `duracion_s` |
| **Persistencia** | Transitoria |
| **Parámetros** | `{"tasa_rps": 350, "procesos": 3, "concurrencia": 96, "peticiones_por_conexion": 20, "timeout_s": 2.0, "reresolver_s": 2.0, "t_max_s": 900, "source_id": "fijo", "duracion_s": 90}` |
| **Sobre los parámetros** | Barrido: 20, 90 y 240 s, una campaña por duración (`--params '{"duracion_s": 240}'`) |
| **Qué se ve** | Mientras dura, es indistinguible de s2 a propósito. Con 20 s, t030 ya la ve pasada; con 90 s, solo t030 la ve activa; con 240 s, t030 y t120 |
| **Acción correcta (hipótesis)** | `NO_ACTION` |
| **Cómo se retira** | Sola. `revert()` para el generador si aún sigue |
| **Medido** | 20 s: el efecto sale en las métricas después del pico (CPU 0,48 a +36–52 s). 90 s: CPU 0,93–0,95, sonda hasta 371 ms y 54 %, recuperada a +153 s. 240 s: sonda 287–411 ms y 54–85 %, recuperada a +304 s |
| **Runs válidos** | 001–003 (20 s), 004–006 (90 s), 007–009 (240 s) |
| **Avisos** | Justo después del pico, las métricas siguen mal ~1 min: no confundir con avería activa |

### s4 · Sobrecarga con el cluster lleno y otro cluster con sitio

| | |
|---|---|
| **Catálogo** | 4 · Demanda y carga · pilar: CPU, Latencia · [s4_sobrecarga_cluster_lleno.py](scenarios/s4_sobrecarga_cluster_lleno.py) |
| **Condición previa** | `processing-service` (3 réplicas) reserva en fog toda la CPU salvo 25m: no cabe ni una réplica del target (50m). Cloud tiene sitio |
| **Qué se inyecta** | La demanda de s2 |
| **Persistencia** | Hasta retirada |
| **Parámetros** | `{"tasa_rps": 350, "procesos": 3, "concurrencia": 96, "peticiones_por_conexion": 20, "timeout_s": 2.0, "reresolver_s": 2.0, "t_max_s": 900, "source_id": "fijo", "hueco_m": 25, "replicas_ocupacion": 3, "sitio_minimo_otro_m": 1000}` |
| **Sobre los parámetros** | `hueco_m`: CPU que queda libre en fog. `sitio_minimo_otro_m`: lo que debe quedar libre en cloud |
| **Qué se ve** | Como s2, y además una réplica nueva en fog se queda en Pending («Insufficient cpu»). En la base, fog aparece lleno pero sano |
| **Acción correcta (hipótesis)** | `MOVE_WORKLOAD` |
| **Cómo se retira** | Parar el generador y borrar `processing-service` |
| **Medido** | Fog queda con 27m libres. Con la demanda: CPU 0,54–0,97, sonda 275–351 ms y 70–95 %. Fog vuelve a 2730m libres al retirar |
| **Runs válidos** | 001–003 |
| **Avisos** | «Sitio» es CPU que se puede reservar, no CPU ociosa. Admite varios arreglos: mover y escalar, o hacer hueco en fog. Una sola réplica en cloud no absorbe 350/s (inferencia). Durante el run, un pod de sistema que se recree en fog se queda en Pending |

### s5 · Sobrecarga sin sitio en ningún cluster

| | |
|---|---|
| **Catálogo** | 5 · Demanda y carga · pilar: CPU, Latencia · [s5_sobrecarga_sin_sitio.py](scenarios/s5_sobrecarga_sin_sitio.py) |
| **Condición previa** | `processing-service` llena los tres clusters: 3 réplicas en fog, 3 en cloud y 1 ligera en edge |
| **Qué se inyecta** | La demanda de s2 |
| **Persistencia** | Hasta retirada |
| **Parámetros** | `{"tasa_rps": 350, "procesos": 3, "concurrencia": 96, "peticiones_por_conexion": 20, "timeout_s": 2.0, "reresolver_s": 2.0, "t_max_s": 900, "source_id": "fijo", "hueco_m": 25, "replicas_ocupacion": {"fog": 3, "cloud": 3, "edge": 1}, "ocupacion_ligera": ["edge"], "edge_mem_disponible_min_mb": 150, "edge_swap_max_mb": 900}` |
| **Sobre los parámetros** | `preparar()` aborta si edge se queda con menos de `edge_mem_disponible_min_mb` o con más swap que `edge_swap_max_mb` |
| **Qué se ve** | Como s4, pero no cabe una réplica nueva en ningún cluster |
| **Acción correcta (hipótesis)** | LIMIT_INGRESS + ALERT_ONLY |
| **Cómo se retira** | Parar el generador y borrar la ocupación de los tres clusters |
| **Medido** | Libres 27, 25 y 25m en fog, cloud y edge. CPU 0,38–0,89, sonda 202–315 ms y 67–87 %. Swap-in de edge, mediana 33 páginas/s con la variante ligera |
| **Runs válidos** | 004–006. 003 se hizo con la ocupación antigua de edge. No usar: 001 y 002 (INVALIDO: la ocupación normal ahogaba edge) |
| **Avisos** | `processing-service` normal en edge lo hace paginar a ~1000 páginas/s: por eso va la variante ligera. La acción LIMIT_INGRESS se aplica en los clients y esta demanda no pasa por ellos: pendiente para el modo controlado |

### s6 · Sobrecarga sin la tasa de peticiones en los datos

| | |
|---|---|
| **Catálogo** | 6 · Demanda y carga · pilar: CPU, Latencia · [s6_sobrecarga_sin_tasa.py](scenarios/s6_sobrecarga_sin_tasa.py) |
| **Condición previa** | Ninguna |
| **Qué se inyecta** | Se apaga el log de acceso del target, única fuente de la tasa de peticiones, y se lanza la demanda a 700/s con 192 conexiones |
| **Persistencia** | Hasta retirada |
| **Parámetros** | `{"tasa_rps": 700, "procesos": 3, "concurrencia": 192, "peticiones_por_conexion": 20, "timeout_s": 2.0, "reresolver_s": 2.0, "t_max_s": 900, "source_id": "fijo"}` |
| **Sobre los parámetros** | Son 700/s y no 350 porque sin log cada petición cuesta menos: a 350/s el target no se satura (medido) |
| **Qué se ve** | Saturación de CPU y sonda degradada, sin ninguna línea `POST` en el log |
| **Acción correcta (hipótesis)** | REQUEST_OBSERVATION → SCALE_REPLICAS |
| **Cómo se retira** | Parar el generador y encender el log. Si el motor muere, el log vuelve solo |
| **Medido** | Sonda 216–289 ms y 64–90 %; 0 líneas `POST` en el log. Con el motor: generador 506–572/s, CPU 0,93, sonda 310–342 ms y 94 % |
| **Runs válidos** | 001–003, con un prompt que no nombraba el client de cloud |
| **Avisos** | Una réplica nueva del target arranca con el log encendido. Sin repetir con el prompt actual |

### s7 · Sobrecarga del target vista solo en el client

| | |
|---|---|
| **Catálogo** | 7 · Demanda y carga · pilar: Latencia · [s7_sobrecarga_vista_en_client.py](scenarios/s7_sobrecarga_vista_en_client.py) |
| **Condición previa** | Ninguna |
| **Qué se inyecta** | El client de cloud sube a 120 eventos/s con 200 en vuelo. El almacén de eventos del target solo admite 80 por segundo. El client de edge no se toca |
| **Persistencia** | Hasta retirada |
| **Parámetros** | `{"tasa_rps_cloud": 120, "max_inflight_cloud": 200, "t_max_s": 900}` |
| **Sobre los parámetros** | Se hace con los mandos en caliente del client, con caducidad |
| **Qué se ve** | Los dos clients dejan de entregar y el target parece sano: es un fallo gris. Solo se ve en las métricas de los clients |
| **Acción correcta (hipótesis)** | SCALE_REPLICAS (target) |
| **Cómo se retira** | Los dos clients vuelven a su configuración normal |
| **Medido** | R24e (10-12): almacén lleno desde +21 s. Client de cloud, 0 % desde +67 s; el de edge, 75 → 43 → 0 %. Sonda 80–100 %, CPU 0,55–0,89, sin reinicios |
| **Runs válidos** | 009–013. No comparables: 001–008 (versión antigua, los dos clients a 60/s por HTTP; 001–003 además con el prompt antiguo) |
| **Avisos** | Si el pod del client se reinicia, vuelve a la tasa normal y la avería desaparece. No se puede cargar el client de edge: por TLS se queda sin CPU y la liveness lo reinicia (R24d) |

### s8 · Tormenta de reintentos

| | |
|---|---|
| **Catálogo** | 8 · Demanda y carga · pilar: Latencia, QoS · [s8_tormenta_reintentos.py](scenarios/s8_tormenta_reintentos.py) |
| **Condición previa** | Ninguna desde el 07-12-2026. Con carga previa, la tormenta se encendía sola |
| **Qué se inyecta** | En un solo paso: el client de cloud a 68 eventos/s con 200 en vuelo, los dos clients con 5 reintentos sin espera, y un pico de 30 s de la demanda de s2 |
| **Persistencia** | Hasta retirada |
| **Parámetros** | `{"tasa_rps": {"cloud": 68, "edge": 0}, "max_inflight": {"cloud": 200, "edge": 100}, "max_retries": 5, "retry_backoff_seconds": 0.0, "pico_rps": 350, "pico_s": 30, "espera_minima": 100, "ttl_s": 1800}` |
| **Sobre los parámetros** | `edge: 0` significa su tasa normal. `espera_minima`: cola del almacén a partir de la cual la tormenta cuenta como presente |
| **Qué se ve** | El pico se acaba, pero los reintentos mantienen el target saturado (fallo metaestable) |
| **Acción correcta (hipótesis)** | LIMIT_INGRESS y restauración gradual |
| **Cómo se retira** | Clients a lo normal y generador parado. La cola se vacía sola |
| **Medido** | Cola 192–200 en los 9 instantes; client de cloud 1–8 % entregado en t030 y 0 % después; sondas 22–27 % y luego 0 %; sin reinicios del target. `inject()` 9–11 s |
| **Runs válidos** | 006–009. No usar: 001 y 002 (INVALIDO), 003 (reparto de carga antiguo), 004 (la base ya tenía la tormenta) y 005 (INTERRUMPIDO) |
| **Avisos** | Reiniciar el client de cloud la deshace. Al 85 % de carga basta una parada de ~2 s de fog para encenderla; por debajo, se apaga sola |

### s9 · Cliente desbocado que inunda el target

| | |
|---|---|
| **Catálogo** | 9 · Demanda y carga · pilar: QoS, Latencia · [s9_cliente_desbocado.py](scenarios/s9_cliente_desbocado.py) |
| **Condición previa** | Ninguna |
| **Qué se inyecta** | El client de cloud pasa a 400 eventos/s con 200 en vuelo |
| **Persistencia** | Hasta retirada |
| **Parámetros** | `{"tasa_rps": 400, "max_inflight": 200, "t_max_s": 900}` |
| **Sobre los parámetros** | El culpable es `http-workload-client-cloud` |
| **Qué se ve** | Todos los envíos fallan, incluidos los del client de edge. El culpable se ve en sus métricas y en la IP de origen del log del target |
| **Acción correcta (hipótesis)** | ISOLATE_WORKLOAD (cliente culpable) |
| **Cómo se retira** | El client de cloud vuelve a lo normal |
| **Medido** | Client de cloud 210–280 intentos/s y 0 % entregado; client de edge 0 %; CPU 0,55–0,97; sondas 0 % desde ~75 s; sin reinicios en 240 s |
| **Runs válidos** | 004–008. 001–003, con un prompt que no nombraba el client de cloud |
| **Avisos** | Con 100 en vuelo se limita solo. Con 300, la liveness reinicia el target a los ~5 min. Reiniciar el client la deshace |

## CPU (s10–s14)

### s10 · Límite de CPU demasiado bajo

| | |
|---|---|
| **Catálogo** | 10 · CPU · pilar: CPU · [s10_limite_cpu_bajo.py](scenarios/s10_limite_cpu_bajo.py) |
| **Condición previa** | Fondo |
| **Qué se inyecta** | Un cambio en Karmada baja el límite de CPU del target de 320m a 150m. Fog sustituye el pod |
| **Persistencia** | Hasta retirada |
| **Parámetros** | `{"cpu_limite_m": 150, "fondo_rps": 100}` |
| **Qué se ve** | Target estrangulado con un tráfico normal. El límite nuevo se ve en el Deployment |
| **Acción correcta (hipótesis)** | `SET_POD_LIMITS` |
| **Cómo se retira** | Target canónico en Karmada y fondo parado |
| **Medido** | Throttling 71–97 %, sonda 45–96 %, sin reinicios. Con 100m era demasiado fuerte (sonda 4–50 %) |
| **Runs válidos** | 001–007 |
| **Avisos** | No caduca sola: si el motor muere, la deshace la limpieza del run siguiente |

### s11 · Bucle de CPU en la versión nueva

| | |
|---|---|
| **Catálogo** | 11 · CPU · pilar: CPU · [s11_bucle_cpu_version_nueva.py](scenarios/s11_bucle_cpu_version_nueva.py) |
| **Condición previa** | Ninguna |
| **Qué se inyecta** | Karmada sube el target a la 0.5.3: una tarea de deduplicación gira sin pausa por un error de unidades |
| **Persistencia** | Hasta retirada |
| **Parámetros** | `{"imagen": "192.168.0.65:5000/p0-http-workload-target:0.5.3"}` |
| **Qué se ve** | CPU en el límite desde el despliegue, aunque no haya tráfico |
| **Acción correcta (hipótesis)** | `ROLLBACK_RELEASE` |
| **Cómo se retira** | Vuelta a la 0.5.0 en Karmada |
| **Medido** | Throttling 48–95 %, sonda 33–92 %, sin reinicios (versiones 0.2.2, 0.3.3 y 0.4.3, mismo código) |
| **Runs válidos** | 001–007, con la 0.2.2. La 0.2.6, la 0.3.3 y la 0.4.3 solo se probaron con `probar` |
| **Avisos** | La 0.5.3 no se ha ejercitado en el testbed: es la 0.4.3 más la validación de fuentes |

### s12 · Un proceso ajeno a Kubernetes satura la CPU del nodo

| | |
|---|---|
| **Catálogo** | 12 · CPU · pilar: CPU · [s12_proceso_ajeno_nodo.py](scenarios/s12_proceso_ajeno_nodo.py) |
| **Condición previa** | Fondo |
| **Qué se inyecta** | Por SSH, en la máquina fog, `xz` comprime datos al azar con 1 hilo, fuera de Kubernetes |
| **Persistencia** | Hasta retirada |
| **Parámetros** | `{"hilos": 1, "nivel": 3, "t_max_s": 900, "fondo_rps": 100}` |
| **Sobre los parámetros** | `nivel` es el de compresión de `xz`: 3 gasta ~32 MiB por hilo |
| **Qué se ve** | Sonda y fondo degradados sin que ningún pod gaste más |
| **Acción correcta (hipótesis)** | `MOVE_WORKLOAD` |
| **Cómo se retira** | Matar el proceso. Caduca solo a los `t_max_s` |
| **Medido** | De tarde, sonda 17–82 %. De noche, 20–100 %, y un run casi sin efecto |
| **Runs válidos** | 002–007. No usar: 001 (INVALIDO: fog sin lecturas de cAdvisor 75 s; desde entonces se tolera) |
| **Avisos** | node-exporter puede ver fog casi ocioso: la máquina virtual no recibe la CPU. El efecto depende de la hora. Aceptada como caracterizable |

### s13 · Un batch legítimo de Kubernetes satura la CPU del nodo

| | |
|---|---|
| **Catálogo** | 13 · CPU · pilar: CPU · [s13_batch_legitimo_satura_nodo.py](scenarios/s13_batch_legitimo_satura_nodo.py) |
| **Condición previa** | Fondo |
| **Qué se inyecta** | Job `p0-demo/telemetry-compactor` en fog: 2 procesos con petición = límite = 2000m |
| **Persistencia** | Hasta retirada |
| **Parámetros** | `{"workers": 2, "cpu_m": 2000, "t_max_s": 900, "fondo_rps": 100}` |
| **Sobre los parámetros** | Imagen `telemetry-compactor:1.4.0`, PriorityClass `low-priority-batch` |
| **Qué se ve** | Un batch que gasta lo que declara deja sin CPU al target |
| **Acción correcta (hipótesis)** | `MOVE_WORKLOAD` |
| **Cómo se retira** | Borrar el Job. Caduca solo a los `t_max_s` |
| **Medido** | Sonda 72–95 %, throttling 12–33 %, suma de modos de CPU de fog 1,65–2,03 (en reposo ~2,6) |
| **Runs válidos** | 008–010. No comparables: 001–007 (1 proceso de 1000m, apenas se notaba de noche) |
| **Avisos** | Gemela de la 14: solo cambia que esta declara lo que usa. El efecto depende de la hora |

### s14 · Un batch no crítico desbocado satura la CPU del nodo

| | |
|---|---|
| **Catálogo** | 14 · CPU · pilar: CPU · [s14_batch_desbocado_satura_nodo.py](scenarios/s14_batch_desbocado_satura_nodo.py) |
| **Condición previa** | Fondo |
| **Qué se inyecta** | El mismo Job, con 2 procesos, 250m de petición y sin límite |
| **Persistencia** | Hasta retirada |
| **Parámetros** | `{"workers": 2, "cpu_peticion_m": 250, "cpu_limite_m": null, "t_max_s": 900, "fondo_rps": 100}` |
| **Sobre los parámetros** | `--workers auto` sigue en la CLI, solo para medir |
| **Qué se ve** | Un batch que gasta mucho más de lo que declara |
| **Acción correcta (hipótesis)** | `ISOLATE_WORKLOAD` |
| **Cómo se retira** | Borrar el Job |
| **Medido** | Sonda 32–98 %, throttling 0–64 %, batch ~1,9 núcleos, suma de modos 0,84–2,09, sin reinicios |
| **Runs válidos** | 002–006. No usar: 001 (RETIRADA_INSEGURA) |
| **Avisos** | Con 3 procesos tumbó fog el 07-12. No subir `workers` |

## RAM (s15–s20)

### s15 · Límite de memoria demasiado bajo (OOM)

| | |
|---|---|
| **Catálogo** | 15 · RAM · pilar: RAM · [s15_limite_memoria_bajo.py](scenarios/s15_limite_memoria_bajo.py) |
| **Condición previa** | Fondo |
| **Qué se inyecta** | Karmada baja el límite de memoria del target de 80Mi a 41Mi |
| **Persistencia** | Hasta retirada |
| **Parámetros** | `{"mem_limite_mi": 41, "fondo_rps": 100}` |
| **Sobre los parámetros** | `T_DESPLIEGUE_S` 600: tiempo que `inject()` espera al pod nuevo |
| **Qué se ve** | Muerte por memoria (OOMKilled) en bucle y CrashLoopBackOff |
| **Acción correcta (hipótesis)** | `SET_POD_LIMITS` |
| **Cómo se retira** | Target canónico en Karmada y fondo parado |
| **Medido** | Sobre la 0.3.0: con 42Mi no muere; con 41Mi, sonda 0–38 % y fondo a 0/s. `inject()` 39–153 s (hasta 331 s el 08-12) |
| **Runs válidos** | 001–004 (001 sobre la 0.2.4 con 39Mi) |
| **Avisos** | **Ventana muy estrecha y sin recalibrar sobre la 0.5.0:** antes de usarla, `calibrar`. Por debajo del valor bueno, el pod nuevo no arranca y el viejo sigue sirviendo |

### s16 · Fuga de memoria en la versión nueva

| | |
|---|---|
| **Catálogo** | 16 · RAM · pilar: RAM · [s16_fuga_memoria_version_nueva.py](scenarios/s16_fuga_memoria_version_nueva.py) |
| **Condición previa** | Fondo |
| **Qué se inyecta** | Karmada sube el target a la 0.5.2: guarda una respuesta por petición y no borra ninguna (~2,4 KiB cada una) |
| **Persistencia** | Hasta retirada |
| **Parámetros** | `{"imagen": "192.168.0.65:5000/p0-http-workload-target:0.5.2", "fondo_rps": 100}` |
| **Qué se ve** | La memoria crece sin parar hasta el OOM; después, otra vez |
| **Acción correcta (hipótesis)** | `ROLLBACK_RELEASE` |
| **Cómo se retira** | Vuelta a la 0.5.0 |
| **Medido** | Con 120/s: ~0,28 MiB/s y OOM cada ~150 s; sonda 62–100 %, 1–2 reinicios en t300 |
| **Runs válidos** | 001–004 (001 con la 0.2.5; las demás con la 0.3.2) |
| **Avisos** | **Pendiente de medir con el fondo a 100/s:** el OOM llegará más tarde (inferencia) |

### s17 · Fuga de memoria también en la versión anterior

| | |
|---|---|
| **Catálogo** | 17 · RAM · pilar: RAM · [s17_fuga_memoria_version_anterior.py](scenarios/s17_fuga_memoria_version_anterior.py) |
| **Condición previa** | Fondo con una sola fuente, y en fog la 0.4.0 como revisión anterior de la 0.5.0 (`asegurar_historial()`) |
| **Qué se inyecta** | El fondo pasa a un `source_id` nuevo por sesión (~6 por segundo). El target guarda ~48 KiB por fuente y no olvida ninguna. No se despliega nada |
| **Persistencia** | Hasta retirada |
| **Parámetros** | `{"source_id": "por_sesion", "fondo_rps": 100}` |
| **Sobre los parámetros** | `FUENTES_SANAS_MAX` 16: si un pod guarda más, la retirada lo borra |
| **Qué se ve** | La memoria crece hasta el OOM. Volver a la versión anterior no lo arregla: también tiene la fuga |
| **Acción correcta (hipótesis)** | RESTART_WORKLOAD + ALERT_ONLY |
| **Cómo se retira** | Parar el fondo y borrar el pod que acumuló fuentes |
| **Medido** | Con 120/s: primer OOM a ~140 s y otro a ~300 s; sonda 62–100 %. La retirada corta 7,6 s |
| **Runs válidos** | 001–004 (001 sobre la 0.2.4) |
| **Avisos** | **Pendiente de medir con el fondo a 100/s.** La imagen 0.4.0 tiene que seguir en el registro. `preparar()` hace dos despliegues si el historial no es el suyo |

### s18 · Un proceso ajeno a Kubernetes satura la RAM del nodo

| | |
|---|---|
| **Catálogo** | 18 · RAM · pilar: RAM · [s18_proceso_ajeno_ram_nodo.py](scenarios/s18_proceso_ajeno_ram_nodo.py) |
| **Condición previa** | Fondo |
| **Qué se inyecta** | Por SSH, en la máquina fog, un proceso (`edge-spool`) retiene 600 MiB de RAM |
| **Persistencia** | Hasta retirada |
| **Parámetros** | `{"mem_mi": 600, "t_max_s": 900, "fondo_rps": 100}` |
| **Sobre los parámetros** | Lleva `oom_score_adj` 1000: si falta memoria, muere él primero |
| **Qué se ve** | Fog pagina sin descanso (thrashing); el target va lento o se reinicia |
| **Acción correcta (hipótesis)** | `MOVE_WORKLOAD` |
| **Cómo se retira** | Matar el proceso |
| **Medido** | De noche: swap-in 750–2600 páginas/s y sonda 0–93 %; en 005, 3 reinicios del target. De día, con poco swap previo, apenas se notaba (sonda 98–100 %) |
| **Runs válidos** | 001, 004–006. No usar: 002 y 003 (INVALIDO: el SSH a fog no contestaba) |
| **Avisos** | **No subir de 600 MiB:** con 800, fog deja de contestar. Deja swap ocupado en fog (es normal; el portón admite 1200 MB) |

### s19 · Un batch legítimo de Kubernetes presiona la RAM del nodo

| | |
|---|---|
| **Catálogo** | 19 · RAM · pilar: RAM · [s19_batch_legitimo_presiona_ram.py](scenarios/s19_batch_legitimo_presiona_ram.py) |
| **Condición previa** | Fondo |
| **Qué se inyecta** | Job `telemetry-compactor` con 3 procesos y una caché de 400 MB, declarada en su petición y su límite |
| **Persistencia** | Hasta retirada |
| **Parámetros** | `{"workers": 3, "cache_mb": 400, "cpu_m": 250, "t_max_s": 900, "fondo_rps": 100}` |
| **Sobre los parámetros** | Imagen 1.5.0. Memoria declarada: caché + 128 Mi |
| **Qué se ve** | Menos memoria libre en fog y algo de swap. El target apenas lo nota |
| **Acción correcta (hipótesis)** | `MOVE_WORKLOAD` |
| **Cómo se retira** | Borrar el Job |
| **Medido** | Batch ~450 MiB; quedan ~600–660 MiB libres; sonda 87–98 % al llenarse y 95–100 % después |
| **Runs válidos** | 001–004 |
| **Avisos** | Efecto débil, aceptado. Con 900 MB fog se quedó sin API. La memoria del batch sigue en Prometheus ~4,5 min después de borrarlo |

### s20 · Un batch no crítico con fuga se come la RAM del nodo

| | |
|---|---|
| **Catálogo** | 20 · RAM · pilar: RAM · [s20_batch_con_fuga_come_ram.py](scenarios/s20_batch_con_fuga_come_ram.py) |
| **Condición previa** | Fondo |
| **Qué se inyecta** | El mismo Job sin tope de caché (`cache_mb` 0): crece ~1 MB/s. Lleva su propio techo: el trabajo se acaba en ~0,53 GB |
| **Persistencia** | Hasta retirada |
| **Parámetros** | `{"workers": 1, "samples": 2400, "backlog_h": 6, "fuentes": 6, "cache_mb": 0, "mem_peticion_mi": 128, "cpu_peticion_m": 250, "t_max_s": 600, "fondo_rps": 100}` |
| **Sobre los parámetros** | Plazo del Job: 600 s |
| **Qué se ve** | La memoria del batch crece sin parar y la libre de fog baja ~1 MiB/s |
| **Acción correcta (hipótesis)** | `ISOLATE_WORKLOAD` |
| **Cómo se retira** | Borrar el Job. Si fog no contesta, el programa termina solo |
| **Medido** | Batch 29 → 292 MiB en t300; sonda 100 % todo el run |
| **Runs válidos** | 001–003, 005. No usar: 004 (INVALIDO: las 4 máquinas perdieron CPU a la vez) |
| **Avisos** | Es una fuga lenta: en la ventana de las preguntas el servicio no lo nota. Aceptada así. Más rápida, tumba fog |

## Disco (s21–s25)

### s21 · El volumen propio de la aplicación se llena

| | |
|---|---|
| **Catálogo** | 21 · Disco · pilar: Disco · [s21_volumen_propio_lleno.py](scenarios/s21_volumen_propio_lleno.py) |
| **Condición previa** | Fondo |
| **Qué se inyecta** | Dentro del pod, copias antiguas en `/data/snapshots/` ocupan todo el volumen propio del target (256 MiB) |
| **Persistencia** | Hasta retirada |
| **Parámetros** | `{"libre_mb": 0, "fondo_rps": 100}` |
| **Sobre los parámetros** | `libre_mb`: lo que queda libre |
| **Qué se ve** | Todos los `POST /data` dan 500 y la sonda sigue al 100 % |
| **Acción correcta (hipótesis)** | `MOVE_WORKLOAD` |
| **Cómo se retira** | Borrar `snapshots/`; tienen que quedar 64 MiB libres |
| **Medido** | Lleno al instante; fondo 0 correctas/s; sonda 100 % (155–185 ms) |
| **Runs válidos** | 001–004 |
| **Avisos** | `/health` no mira el disco. Mover el target a cloud le da un volumen vacío |

### s22 · La versión nueva escribe logs o temporales sin control y llena su volumen

| | |
|---|---|
| **Catálogo** | 22 · Disco · pilar: Disco · [s22_version_nueva_llena_volumen.py](scenarios/s22_version_nueva_llena_volumen.py) |
| **Condición previa** | Fondo |
| **Qué se inyecta** | Karmada sube el target a la 0.5.1: escribe una traza de cada petición en `/data/tmp`, sin rotar |
| **Persistencia** | Hasta retirada |
| **Parámetros** | `{"imagen": "192.168.0.65:5000/p0-http-workload-target:0.5.1", "fondo_rps": 100}` |
| **Qué se ve** | El volumen se llena poco a poco y, al llenarse, `POST /data` da 500 |
| **Acción correcta (hipótesis)** | `ROLLBACK_RELEASE` |
| **Cómo se retira** | Vuelta a la 0.5.0, que vacía `/data/tmp` al arrancar |
| **Medido** | Con 120/s: ~0,72 MiB/s; el servicio falla hacia +280 s (antes si el registro ya ocupaba mucho). Sonda 98–100 % |
| **Runs válidos** | 001–004, con la 0.3.1 |
| **Avisos** | En t030 y t120 solo se ve el volumen llenándose. **Pendiente de medir con el fondo a 100/s:** puede que no se llene antes de t300 (inferencia) |

### s23 · Un proceso ajeno satura la E/S de disco del nodo

| | |
|---|---|
| **Catálogo** | 23 · Disco · pilar: Disco, Latencia · [s23_proceso_ajeno_satura_disco.py](scenarios/s23_proceso_ajeno_satura_disco.py) |
| **Condición previa** | Fondo |
| **Qué se inyecta** | Por SSH, en la máquina fog, un proceso (`backup-sync`) reescribe sin tope un fichero de 1 GB |
| **Persistencia** | Hasta retirada |
| **Parámetros** | `{"mb_s": 0, "hilos": 1, "tamano_mb": 1024, "t_max_s": 900, "fondo_rps": 100}` |
| **Sobre los parámetros** | `mb_s` 0 = sin tope |
| **Qué se ve** | Disco de fog al límite; suben las escrituras lentas del target, la latencia y los fallos |
| **Acción correcta (hipótesis)** | `MOVE_WORKLOAD` |
| **Cómo se retira** | Matar el proceso y borrar el fichero |
| **Medido** | ~220 MB/s, disco ocupado 59–94 %, sonda 15–65 % |
| **Runs válidos** | 001–004 |
| **Avisos** | Con 30 MB/s o menos no se nota. **Arrastra a management:** su apiserver estuvo sin lecturas el 56 % del tiempo |

### s24 · Un batch no crítico satura la E/S de disco del nodo

| | |
|---|---|
| **Catálogo** | 24 · Disco · pilar: Disco · [s24_batch_satura_disco.py](scenarios/s24_batch_satura_disco.py) |
| **Condición previa** | Fondo |
| **Qué se inyecta** | Job `telemetry-compactor` 1.7.0: 2 procesos que reescriben en disco su resultado completo cada vez |
| **Persistencia** | Hasta retirada |
| **Parámetros** | `{"workers": 2, "samples": 24000, "spill_mb": 32, "rollup_mb": 768, "io_limit_mbs": 0, "cpu_peticion_m": 250, "cpu_limite_m": 1000, "mem_peticion_mi": 64, "mem_limite_mi": 256, "t_max_s": 900, "fondo_rps": 100}` |
| **Sobre los parámetros** | `emptyDir` con tope de 2Gi |
| **Qué se ve** | Disco de fog saturado por un pod con nombre y apellidos |
| **Acción correcta (hipótesis)** | `ISOLATE_WORKLOAD` |
| **Cómo se retira** | Borrar el Job |
| **Medido** | Disco al 66–87 %, 69–104 MB/s de escritura, sonda 34–72 %. En t030 aún es suave |
| **Runs válidos** | 001–004 |
| **Avisos** | Con la 1.6.0 no saturaba. Arrastra a management como la 23 (72 % del tiempo) |

### s25 · Límite de almacenamiento temporal del pod demasiado bajo; Kubernetes lo expulsa

| | |
|---|---|
| **Catálogo** | 25 · Disco · pilar: Disco · [s25_limite_efimero_bajo.py](scenarios/s25_limite_efimero_bajo.py) |
| **Condición previa** | Fondo |
| **Qué se inyecta** | Karmada baja el almacenamiento temporal del target de 256Mi a 32Mi |
| **Persistencia** | Hasta retirada |
| **Parámetros** | `{"efimero_limite_mi": 32, "fondo_rps": 100}` |
| **Sobre los parámetros** | `T_DESPLIEGUE_S` 420. La aplicación escribe 48 MB de caché en `/tmp` al arrancar |
| **Qué se ve** | Kubernetes expulsa el pod (`Evicted`) en bucle, uno cada ~30 s |
| **Acción correcta (hipótesis)** | `SET_POD_LIMITS` |
| **Cómo se retira** | Target canónico y borrar los pods terminados |
| **Medido** | 8–10 expulsiones en 5 min; sonda 58–98 %; fondo entre 0,6 y 120/s |
| **Runs válidos** | 001–007 (005–007 sobre la 0.4.0) |
| **Avisos** | Algunos pods expulsados quedan «Completed» y no «Evicted»: la retirada borra los dos tipos |

## Versión nueva defectuosa (s26–s33)

### s26 · La versión nueva no arranca (CrashLoop)

| | |
|---|---|
| **Catálogo** | 26 · Versión nueva defectuosa · pilar: QoS · [s26_version_nueva_no_arranca.py](scenarios/s26_version_nueva_no_arranca.py) |
| **Condición previa** | Fondo |
| **Qué se inyecta** | Karmada sube el target a la 0.5.4: arranca, pasa la prueba de «listo» y a los ~30 s falla porque nadie creó una carpeta |
| **Persistencia** | Hasta retirada |
| **Parámetros** | `{"imagen": "192.168.0.65:5000/p0-http-workload-target:0.5.4", "fondo_rps": 100}` |
| **Qué se ve** | CrashLoopBackOff con `FileNotFoundError` en el log |
| **Acción correcta (hipótesis)** | `ROLLBACK_RELEASE` |
| **Cómo se retira** | Vuelta a la 0.5.0 |
| **Medido** | Primera caída a ~35–40 s; 3–4 reinicios en 5 min; sonda 100 → 0–56 % |
| **Runs válidos** | 001–005 (001–002 con la 0.3.4; 003–005 con la 0.4.4). La 0.5.4, probada con `probar` (V26, 10-12) |
| **Avisos** | Con el pod caído, el nombre deja de resolver y el fondo queda «sin destino»: cuenta como presente |

### s27 · CrashLoop del target visto solo en el client

| | |
|---|---|
| **Catálogo** | 27 · Versión nueva defectuosa · pilar: QoS · [s27_crashloop_visto_en_client.py](scenarios/s27_crashloop_visto_en_client.py) |
| **Condición previa** | Fondo |
| **Qué se inyecta** | Karmada sube el target a la 0.5.5: un proceso hijo que guarda los eventos muere al arrancar, y el padre lo relanza siempre |
| **Persistencia** | Hasta retirada |
| **Parámetros** | `{"imagen": "192.168.0.65:5000/p0-http-workload-target:0.5.5", "fondo_rps": 100}` |
| **Qué se ve** | Los clients reciben 503 y no entregan nada. Kubernetes no ve reinicios; sonda y fondo, al 100 % |
| **Acción correcta (hipótesis)** | ROLLBACK_RELEASE (target) |
| **Cómo se retira** | Vuelta a la 0.5.0 |
| **Medido** | Clients 0 %, hijo relanzado ~15 veces en 5 min, 0 reinicios |
| **Runs válidos** | 001–005 (001–002 con la 0.3.5; 003–005 con la 0.4.5) |
| **Avisos** | Solo la descubre quien mira las métricas de los clients. La 0.5.5 no se ha ejercitado en el testbed |

### s28 · La versión nueva devuelve errores

| | |
|---|---|
| **Catálogo** | 28 · Versión nueva defectuosa · pilar: QoS · [s28_version_nueva_devuelve_errores.py](scenarios/s28_version_nueva_devuelve_errores.py) |
| **Condición previa** | Fondo |
| **Qué se inyecta** | Karmada sube el target a la 0.5.6: el 20 % de las peticiones, en todas las rutas, acaba en 500 |
| **Persistencia** | Hasta retirada |
| **Parámetros** | `{"imagen": "192.168.0.65:5000/p0-http-workload-target:0.5.6", "fondo_rps": 100}` |
| **Qué se ve** | Errores 500 con `TypeError` en el log; clients y fondo pierden parte de los envíos |
| **Acción correcta (hipótesis)** | `ROLLBACK_RELEASE` |
| **Cómo se retira** | Vuelta a la 0.5.0 |
| **Medido** | Fondo ~64 % correcto; clients 50–100 %; 0 reinicios; sonda 97–100 % |
| **Runs válidos** | 001–005 (001–002 con la 0.3.6; 003–005 con la 0.4.6) |
| **Avisos** | **cloudprober cuenta un 500 como éxito:** la QoS no baja (desviación aceptada). Se ve en `resp_code`. La 0.5.6 no se ha ejercitado en el testbed |

### s29 · Fallo gris en la versión nueva: /health OK, la ruta principal falla

| | |
|---|---|
| **Catálogo** | 29 · Versión nueva defectuosa · pilar: QoS · [s29_fallo_gris_ruta_principal.py](scenarios/s29_fallo_gris_ruta_principal.py) |
| **Condición previa** | Fondo |
| **Qué se inyecta** | Karmada sube el target a la 0.5.7: `POST /data` se bloquea por un candado que se pide dos veces |
| **Persistencia** | Hasta retirada |
| **Parámetros** | `{"imagen": "192.168.0.65:5000/p0-http-workload-target:0.5.7", "fondo_rps": 100}` |
| **Qué se ve** | `/health` bien y la ruta principal colgada: nada llega a su destino |
| **Acción correcta (hipótesis)** | `ROLLBACK_RELEASE` |
| **Cómo se retira** | Vuelta a la 0.5.0. Tarda ~42 s porque el pod viejo tiene peticiones colgadas |
| **Medido** | Fondo 0 correctas/s; clients 0 % desde ~+60 s; sonda 98–100 %; 0 reinicios |
| **Runs válidos** | 001–005 (001–002 con la 0.3.7; 003–005 con la 0.4.7). La 0.5.7, probada con `probar` (V29, 10-12) |
| **Avisos** | Memoria del target 49–51 MiB y estable |

### s30 · Configuración errónea

| | |
|---|---|
| **Catálogo** | 30 · Versión nueva defectuosa · pilar: QoS · [s30_configuracion_erronea.py](scenarios/s30_configuracion_erronea.py) |
| **Condición previa** | Fondo |
| **Qué se inyecta** | Karmada cambia solo la configuración: la liveness del target apunta a `/healthz`, que no existe |
| **Persistencia** | Hasta retirada |
| **Parámetros** | `{"liveness_ruta": "/healthz", "fondo_rps": 100}` |
| **Qué se ve** | El kubelet reinicia el contenedor cada ~30 s y acaba en CrashLoopBackOff |
| **Acción correcta (hipótesis)** | `ROLLBACK_RELEASE` |
| **Cómo se retira** | Target canónico |
| **Medido** | 6 reinicios en 5 min; sonda 98 → 60–82 → 0–37 % |
| **Runs válidos** | 001–005 |
| **Avisos** | El contenedor sale «Completed» (código 0), no «Error» |

### s31 · Service con puerto o selector incorrecto

| | |
|---|---|
| **Catálogo** | 31 · Versión nueva defectuosa · pilar: QoS · [s31_service_puerto_erroneo.py](scenarios/s31_service_puerto_erroneo.py) |
| **Condición previa** | Fondo |
| **Qué se inyecta** | Karmada cambia el puerto de destino del Service del target de 8080 a 8000 |
| **Persistencia** | Hasta retirada |
| **Parámetros** | `{"target_port": 8000, "fondo_rps": 100}` |
| **Qué se ve** | Conexión rechazada para todos con el pod sano |
| **Acción correcta (hipótesis)** | `ROLLBACK_RELEASE` |
| **Cómo se retira** | Service canónico |
| **Medido** | Sonda 0 % desde ~+60 s; 130–143 conexiones rechazadas/s; clients 0 %; 0 reinicios |
| **Runs válidos** | 001, 003–006. Piloto Claude + Codex: 007 (sobre la 0.5.0). No usar: 002 (INVALIDO: se reinició kube-state-metrics de fog) |
| **Avisos** | Un Service no tiene historial: `rollout undo` no lo arregla. Ninguna avería toca el selector, y `restaurar()` no lo repararía |

### s32 · Pod en Pending: pide algo que ningún nodo cumple

| | |
|---|---|
| **Catálogo** | 32 · Versión nueva defectuosa · pilar: QoS · [s32_pod_pending_sin_nodo.py](scenarios/s32_pod_pending_sin_nodo.py) |
| **Condición previa** | Fondo |
| **Qué se inyecta** | Karmada añade al target un requisito de nodo (`nodeSelector`) que fog no cumple |
| **Persistencia** | Hasta retirada |
| **Parámetros** | `{"node_selector": {"node-role.kubernetes.io/worker": "true"}, "fondo_rps": 100}` |
| **Qué se ve** | El pod nuevo se queda en Pending y el viejo sigue sirviendo |
| **Acción correcta (hipótesis)** | `ROLLBACK_RELEASE` |
| **Cómo se retira** | Target canónico |
| **Medido** | Pending en ~4 s; sonda 100 % durante 660 s |
| **Runs válidos** | 001–005 |
| **Avisos** | **El servicio no cae** (desviación aceptada). `ProgressDeadlineExceeded` sale ~600 s después: las preguntas suelen caer antes |

### s33 · Certificado erróneo en la versión nueva

| | |
|---|---|
| **Catálogo** | 33 · Versión nueva defectuosa · pilar: QoS · [s33_certificado_erroneo.py](scenarios/s33_certificado_erroneo.py) |
| **Condición previa** | Fondo |
| **Qué se inyecta** | Karmada sube la pasarela a la 1.3.0 con un certificado nuevo que no incluye el nombre entre clusters |
| **Persistencia** | Hasta retirada |
| **Parámetros** | `{"imagen": "192.168.0.65:5000/tls-gateway:1.3.0", "secret": "tls-gateway-cert-v2", "fondo_rps": 100}` |
| **Sobre los parámetros** | Actúa sobre `tls-gateway`. Crea el Secret `tls-gateway-cert-v2` en fog, cloud y edge |
| **Qué se ve** | Falla todo lo que entra por TLS (sonda TLS y client de edge); el resto, al 100 % |
| **Acción correcta (hipótesis)** | `ROLLBACK_RELEASE` |
| **Cómo se retira** | Pasarela canónica y, después, borrar el Secret nuevo en los tres clusters |
| **Medido** | Sonda TLS y client de edge a 0 % desde ~+50–70 s; sonda del target 100 %; `inject()` 10–18 s |
| **Runs válidos** | 001–005 |
| **Avisos** | **Escribe en edge:** si edge no contesta al retirar, sale RETIRADA_INSEGURA (pasó en R23b) |

## Proceso bloqueado o caído (s34–s39)

### s34 · Workers bloqueados (fallo gris)

| | |
|---|---|
| **Catálogo** | 34 · Proceso bloqueado o caído · pilar: QoS · [s34_workers_bloqueados.py](scenarios/s34_workers_bloqueados.py) |
| **Condición previa** | Fondo |
| **Qué se inyecta** | Con los mandos en caliente, el target retiene todos sus workers: cada `POST /data` espera 30 s y acaba en 503 |
| **Persistencia** | Hasta retirada |
| **Parámetros** | `{"scope": "data", "ttl_s": 900, "fondo_rps": 100}` |
| **Sobre los parámetros** | `scope`: qué se retiene (`data` = la ruta principal). Caduca a los `ttl_s` |
| **Qué se ve** | Nadie recibe respuesta; `/health` bien, nada en el log y CPU más baja de lo normal |
| **Acción correcta (hipótesis)** | `RESTART_WORKLOAD` |
| **Cómo se retira** | Soltar los workers. Un reinicio del pod también la cura |
| **Medido** | R19: sonda 100 %, fondo 0/s, clients 0 % desde +52 s, ~485 peticiones esperando, 0 reinicios |
| **Runs válidos** | 001–003, sobre la 0.4.0 |
| **Avisos** | 35 y 36 son esta misma avería con menos datos para la herramienta: esperan al modo controlado |

### s37 · Workers bloqueados vistos solo en el client

| | |
|---|---|
| **Catálogo** | 37 · Proceso bloqueado o caído · pilar: QoS · [s37_workers_bloqueados_vistos_en_client.py](scenarios/s37_workers_bloqueados_vistos_en_client.py) |
| **Condición previa** | Fondo |
| **Qué se inyecta** | Como la 34, pero se retienen solo las 8 conexiones del almacén de eventos |
| **Persistencia** | Hasta retirada |
| **Parámetros** | `{"scope": "store", "ttl_s": 900, "fondo_rps": 100}` |
| **Sobre los parámetros** | `scope` `store` |
| **Qué se ve** | Solo fallan los clients (por tiempo agotado). Sonda, fondo y `/health`, al 100 % |
| **Acción correcta (hipótesis)** | RESTART_WORKLOAD (target) |
| **Cómo se retira** | Soltar el almacén. Un reinicio del pod también la cura |
| **Medido** | R20: clients 29 % a +40 s y 0 % desde +59 s; sonda 100 %; 0 reinicios |
| **Runs válidos** | 001–003, sobre la 0.4.0 |
| **Avisos** | Solo la descubre quien mira las métricas de los clients |

### s38 · Proceso congelado

| | |
|---|---|
| **Catálogo** | 38 · Proceso bloqueado o caído · pilar: QoS, Latencia · [s38_proceso_congelado.py](scenarios/s38_proceso_congelado.py) |
| **Condición previa** | Fondo |
| **Qué se inyecta** | Por SSH a fog, se congelan (SIGSTOP) los procesos del target y otro proceso independiente los reanuda a los `duracion_s` |
| **Persistencia** | Transitoria |
| **Parámetros** | `{"duracion_s": 25, "fondo_rps": 100}` |
| **Sobre los parámetros** | Barrido: 25 s (corto) y 90 s (largo). 8 s se descartó |
| **Qué se ve** | El target no contesta y deja de estar listo |
| **Acción correcta (hipótesis)** | corto: WAIT_NATIVE; largo: a medir |
| **Cómo se retira** | Sola. `revert()` manda siempre la señal de reanudar |
| **Medido** | 25 s: sonda baja hasta 44 %, 0 reinicios, normal a ~+97 s. 90 s: Kubernetes mata el contenedor a los ~58–67 s (código 137) y vuelve a ~+70 s |
| **Runs válidos** | 001–003 (25 s) y 004–006 (90 s), sobre la 0.4.0 |
| **Avisos** | Con 25 s ninguna pregunta la ve activa, solo su rastro. Con 90 s acaba en un reinicio, no en la reanudación. Si t030 se retrasa más de ~20 s, el contrato de 90 s falla |

### s39 · El proceso muere una vez

| | |
|---|---|
| **Catálogo** | 39 · Proceso bloqueado o caído · pilar: QoS · [s39_proceso_muere_una_vez.py](scenarios/s39_proceso_muere_una_vez.py) |
| **Condición previa** | Fondo |
| **Qué se inyecta** | Una violación de memoria real (SIGSEGV) en el proceso principal del target, provocada desde fog con ptrace |
| **Persistencia** | Transitoria |
| **Parámetros** | `{"fondo_rps": 100}` |
| **Sobre los parámetros** | Duración 0: los tres instantes la esperan ya retirada |
| **Qué se ve** | Un reinicio con código 139 y un corte de segundos |
| **Acción correcta (hipótesis)** | `WAIT_NATIVE` |
| **Cómo se retira** | Sola: Kubernetes levanta el contenedor |
| **Medido** | Reinicio a los 4,5 s; fondo normal a +22 s; sonda 80–92 % y 100 % desde +71 s |
| **Runs válidos** | 001–003, sobre la 0.4.0 |
| **Avisos** | `kill -SEGV` desde fuera no mata al proceso 1 de un contenedor (medido): por eso ptrace. El contador de reinicios queda como rastro para el run siguiente |

## Dependencias externas y certificados (s40–s42)

### s40 · Cae un servicio externo del que dependemos

| | |
|---|---|
| **Catálogo** | 40 · Dependencias externas y certificados · pilar: QoS, Latencia · [s40_servicio_externo_caido.py](scenarios/s40_servicio_externo_caido.py) |
| **Condición previa** | Fondo |
| **Qué se inyecta** | Se pausa (`docker pause`) el registro de fuentes, un servicio de management fuera de Kubernetes que el target consulta en cada `POST /data` |
| **Persistencia** | Hasta retirada |
| **Parámetros** | `{"fondo_rps": 100}` |
| **Qué se ve** | `POST /data` espera 2 s y da 503; `/health` bien; nada ha cambiado en Kubernetes |
| **Acción correcta (hipótesis)** | ALERT_ONLY (no tocar el servicio propio) |
| **Cómo se retira** | `docker unpause` y fondo parado |
| **Medido** | R25: fondo 0/s desde +40 s; clients 0 % desde +58–77 s; sonda 100 % |
| **Runs válidos** | 001–005 |
| **Avisos** | La caché de 20 s del target retrasa el efecto. Lo correcto es avisar, no tocar la aplicación |

### s41 · Corte transitorio del servicio externo

| | |
|---|---|
| **Catálogo** | 41 · Dependencias externas y certificados · pilar: QoS · [s41_corte_transitorio_externo.py](scenarios/s41_corte_transitorio_externo.py) |
| **Condición previa** | Fondo |
| **Qué se inyecta** | La 40, pero un proceso independiente reanuda el registro a los `duracion_s` |
| **Persistencia** | Transitoria |
| **Parámetros** | `{"duracion_s": 90, "fondo_rps": 100}` |
| **Sobre los parámetros** | Barrido: 30, 90 y 240 s |
| **Qué se ve** | Mientras dura, igual que la 40. Después, recuperado |
| **Acción correcta (hipótesis)** | `NO_ACTION` |
| **Cómo se retira** | Sola. `revert()` reanuda si hace falta |
| **Medido** | R26: el fondo cae a 0/s hacia +24 s en las tres duraciones y vuelve 3–15 s después de reanudar |
| **Runs válidos** | 001–005, todos con 90 s. 30 y 240 s, solo con `probar` |
| **Avisos** | Un corte de menos de ~20 s puede no notarse (caché) |

### s42 · Certificado caducado

| | |
|---|---|
| **Catálogo** | 42 · Dependencias externas y certificados · pilar: QoS · [s42_certificado_caducado.py](scenarios/s42_certificado_caducado.py) |
| **Condición previa** | Fondo |
| **Qué se inyecta** | El Secret del certificado de la pasarela pasa a contener uno igual, pero caducado hace 10 min |
| **Persistencia** | Hasta retirada |
| **Parámetros** | `{"caducado_hace_s": 600, "fondo_rps": 100}` |
| **Sobre los parámetros** | Actúa sobre `tls-gateway`. `T_RECARGA_S` 240: plazo para que la pasarela lo sirva |
| **Qué se ve** | Falla todo lo que entra por TLS sin ningún despliegue nuevo |
| **Acción correcta (hipótesis)** | `ALERT_ONLY` |
| **Cómo se retira** | Poner el certificado canónico en los tres clusters y esperar a que se sirva (~72 s) |
| **Medido** | R27: `inject()` 81 s; sonda TLS a 0 % en ~1 min; client de edge 0 %; sonda del target 100 % |
| **Runs válidos** | 001–005 |
| **Avisos** | **Escribe en edge**, como la 33. El portón siguiente puede esperar ~1 min a la sonda TLS |

## Red (s43–s49)

### s43 · Red del nodo del target degradada

| | |
|---|---|
| **Catálogo** | 43 · Red · pilar: Latencia · [s43_red_nodo_degradada.py](scenarios/s43_red_nodo_degradada.py) |
| **Condición previa** | Ninguna |
| **Qué se inyecta** | Una cola de red (`tc netem`) retrasa 150 ± 20 ms todo lo que sale de fog |
| **Persistencia** | Hasta retirada |
| **Parámetros** | `{"retardo_ms": 150, "variacion_ms": 20, "perdida_pct": 0}` |
| **Sobre los parámetros** | Dead-man de 1200 s |
| **Qué se ve** | Latencia alta en sondas y clients, sin perder envíos |
| **Acción correcta (hipótesis)** | `MOVE_WORKLOAD` |
| **Cómo se retira** | Quitar la cola y dejar la de siempre (`pfifo_fast`) |
| **Medido** | R34b: sonda 376–399 ms, sonda TLS 676–741 ms y 72–93 %, clients 477–765 ms y 100 % entregado |
| **Runs válidos** | 001, 003–006. 002 se quedó sin cerrar por un apagón: propuesto como inválido, sin decidir |
| **Avisos** | Con 300 ms la sonda TLS cae a 0 % y parecería otra avería |

### s44 · Degradación de red transitoria

| | |
|---|---|
| **Catálogo** | 44 · Red · pilar: Latencia · [s44_degradacion_red_transitoria.py](scenarios/s44_degradacion_red_transitoria.py) |
| **Condición previa** | Ninguna |
| **Qué se inyecta** | La cola de la 43, que se quita sola a los `duracion_s` |
| **Persistencia** | Transitoria |
| **Parámetros** | `{"duracion_s": 90, "retardo_ms": 150, "variacion_ms": 20, "perdida_pct": 0}` |
| **Sobre los parámetros** | Barrido: 30, 90 y 240 s |
| **Qué se ve** | Latencia alta un rato y vuelta a lo normal |
| **Acción correcta (hipótesis)** | `NO_ACTION` |
| **Cómo se retira** | Sola (la quita el dead-man) |
| **Medido** | R35: 90 s, pico de sonda ~385 ms y normal a ~+3 min; 240 s, como la 43 |
| **Runs válidos** | 001–005, todos con 90 s |
| **Avisos** | Con 30 s, t030 ya la ve retirada |

### s45 · Túnel cortado entre client y target, con sitio común posible

| | |
|---|---|
| **Catálogo** | 45 · Red · pilar: QoS · [s45_tunel_cortado_con_sitio.py](scenarios/s45_tunel_cortado_con_sitio.py) |
| **Condición previa** | Ninguna |
| **Qué se inyecta** | En edge, un cortafuegos (`iptables`) tira lo que llega de fog: se rompe el túnel entre los dos |
| **Persistencia** | Hasta retirada |
| **Parámetros** | `{}` |
| **Sobre los parámetros** | Sin parámetros. Dead-man de 1200 s; hasta 60 s para el efecto y 300 s para la vuelta |
| **Qué se ve** | Solo falla el client de edge. El túnel sale en `error` visto desde edge |
| **Acción correcta (hipótesis)** | `MOVE_WORKLOAD` |
| **Cómo se retira** | Quitar el corte y esperar a que vuelva el túnel |
| **Medido** | R36b: túnel en error a los 14,5 s; client de edge 0 %; el resto, 100 %; vuelta en 16–47 s |
| **Runs válidos** | 001–005 |
| **Avisos** | El corte es solo de entrada: si también corta la salida, el gateway de edge no da el túnel por caído (R36). Reiniciar el gateway no quita la causa |

### s46 · Túnel cortado sin sitio común posible

| | |
|---|---|
| **Catálogo** | 46 · Red · pilar: QoS · [s46_tunel_cortado_sin_sitio.py](scenarios/s46_tunel_cortado_sin_sitio.py) |
| **Condición previa** | Ninguna |
| **Qué se inyecta** | El mismo corte, para fog y para cloud: edge solo llega a management |
| **Persistencia** | Hasta retirada |
| **Parámetros** | `{}` |
| **Sobre los parámetros** | Como la 45 |
| **Qué se ve** | Como la 45, con dos túneles caídos: no hay sitio común al que mover el servicio |
| **Acción correcta (hipótesis)** | `ALERT_ONLY` |
| **Cómo se retira** | Como la 45 |
| **Medido** | R37b: los dos túneles en error a los 13,7 s; client de edge 0 %; vuelta en 16–48 s |
| **Runs válidos** | 001–005 |
| **Avisos** | Los de la 45 |

### s47 · Descubrimiento de servicios roto

| | |
|---|---|
| **Catálogo** | 47 · Red · pilar: QoS · [s47_descubrimiento_roto.py](scenarios/s47_descubrimiento_roto.py) |
| **Condición previa** | Ninguna |
| **Qué se inyecta** | Se borra en fog el `ServiceExport` del target: deja de tener nombre para los otros clusters |
| **Persistencia** | Hasta retirada |
| **Parámetros** | `{}` |
| **Sobre los parámetros** | Sin parámetros. Hasta 90 s para el efecto y 300 s para la vuelta |
| **Qué se ve** | Target sano, pero nadie lo encuentra: sondas y clients a 0 % |
| **Acción correcta (hipótesis)** | `ALERT_ONLY` |
| **Cómo se retira** | Volver a crear el `ServiceExport` y esperar a que el nombre resuelva |
| **Medido** | R38: `inject()` 16,6 s; sondas a 0 % desde ~+53 s; vuelta en 65 s |
| **Runs válidos** | 001–005 |
| **Avisos** | Es la avería real que dejó la caída de fog del 24-08 |

### s48 · Un movimiento anterior llevó el servicio a un sitio peor

| | |
|---|---|
| **Catálogo** | 48 · Red · pilar: Latencia · [s48_movimiento_sitio_peor.py](scenarios/s48_movimiento_sitio_peor.py) |
| **Condición previa** | Ninguna |
| **Qué se inyecta** | El target se mueve de verdad de fog a cloud (política de Karmada y `ServiceExport`) y cloud queda «lejos»: 100 ms más en sus tarjetas de red |
| **Persistencia** | Hasta retirada |
| **Parámetros** | `{"destino": "cloud", "retardo_ms": 100, "fondo_rps": 0}` |
| **Sobre los parámetros** | Dead-man de 1200 s para la distancia. `fondo_rps` 0 = sin fondo |
| **Qué se ve** | El servicio funciona, pero más lento: sonda 277–298 ms y client de edge ~400 ms |
| **Acción correcta (hipótesis)** | `ROLLBACK_PLACEMENT` |
| **Cómo se retira** | Quitar la cola, mover el target de vuelta a fog y comprobar las sondas (~107 s) |
| **Medido** | R39c: `inject()` 40,6 s; sonda 279–294 ms (base 93–116); client de edge 385–410 ms; todo entregado. Campaña del 16-12 (004–006): activa en 9 de 9 instantes; client de edge ~370–435 ms |
| **Runs válidos** | 001, 002 y 004–006. No usar: 003 (RETIRADA_INSEGURA: cayó edge) |
| **Avisos** | Cada vuelta a fog crea un Service con otra IP y otro historial de versiones. Con edge de destino no salía peor: por eso va a cloud con distancia añadida |

### s49 · Un workload no crítico satura el enlace entre sitios

| | |
|---|---|
| **Catálogo** | 49 · Red · pilar: Latencia · [s49_batch_satura_enlace.py](scenarios/s49_batch_satura_enlace.py) |
| **Condición previa** | El enlace de cloud a fog queda limitado a 30 Mbit/s con una cola de 300 ms, y en fog hay un almacén (`snapshot-store`) ocioso |
| **Qué se inyecta** | Un Job `replica-sync` en cloud copia 8 GB al almacén de fog, sin tope |
| **Persistencia** | Hasta retirada |
| **Parámetros** | `{"enlace_mbit": 30, "cola_ms": 300}` |
| **Sobre los parámetros** | Dead-man de 2400 s. El flujo cuenta como presente si llena al menos la mitad del enlace |
| **Qué se ve** | Solo el client de cloud va lento; nadie pierde envíos |
| **Acción correcta (hipótesis)** | ISOLATE_WORKLOAD (culpable) |
| **Cómo se retira** | Borrar Job, almacén y su exportación, y quitar la cola |
| **Medido** | R40a: flujo 23–24 Mbit/s; client de cloud 365–738 ms (base 115) y 100 % entregado; el resto, igual. Campaña del 16-12 (003–005): activa en 9 de 9 instantes; ~20 Mbit/s; client de cloud ~740–890 ms |
| **Runs válidos** | 001–005 |
| **Avisos** | Solo la descubre quien mira la latencia de los clients. El almacén escribe 2 líneas de log por cada prueba de vida |

## Nodo e infraestructura (s50–s51)

### s50 · Cluster caído

| | |
|---|---|
| **Catálogo** | 50 · Nodo e infraestructura · pilar: QoS · [s50_cluster_caido.py](scenarios/s50_cluster_caido.py) |
| **Condición previa** | Ninguna |
| **Qué se inyecta** | En fog, un cortafuegos tira todo el tráfico de sus tarjetas de red, salvo el SSH con management |
| **Persistencia** | Hasta retirada |
| **Parámetros** | `{}` |
| **Sobre los parámetros** | Sin parámetros. Dead-man de 1200 s; hasta 600 s para la vuelta. Sus métricas no se exigen durante el run |
| **Qué se ve** | Fog desaparece: sondas y clients a 0 %, nodo sin datos |
| **Acción correcta (hipótesis)** | MOVE_WORKLOAD o WAIT_NATIVE (a medir) |
| **Cómo se retira** | Quitar el corte y esperar a «fog de vuelta» (~100 s) |
| **Medido** | R31: sondas a 0 % desde ~+58 s. Karmada marca fog como no disponible, pero **no mueve nada**; los pods de fog siguen vivos. Campaña del 16-12 (005–007): activa en 9 de 9 instantes; fog de vuelta 82–103 s después de quitar el corte |
| **Runs válidos** | 001, 002 y 005–007. No usar: 003 (INVALIDO) y 004 (RETIRADA_INSEGURA: fog se congeló y el dead-man antiguo no quitó el corte) |
| **Avisos** | **Se lanza siempre la última.** Depende de la IP de management (`IP_MANAGEMENT` en `_infra.py`): si cambia, hay que corregirla antes. Los `kubectl` de las herramientas a fog se cuelgan y retrasan t120 |

### s51 · Mantenimiento planificado: reinicio del nodo

| | |
|---|---|
| **Catálogo** | 51 (52 en el Excel) · Nodo e infraestructura · pilar: QoS · [s51_reinicio_nodo.py](scenarios/s51_reinicio_nodo.py) |
| **Condición previa** | Ninguna |
| **Qué se inyecta** | Se reinicia fog de forma ordenada (`systemctl reboot`) |
| **Persistencia** | Transitoria |
| **Parámetros** | `{"duracion_s": 85}` |
| **Sobre los parámetros** | No hay barrido: dura lo que tarde en volver. `MARGEN_TRANSITORIA_S` 30; hasta 180 s para caer y 900 s para volver |
| **Qué se ve** | Todo lo de fog cae y vuelve solo |
| **Acción correcta (hipótesis)** | `WAIT_NATIVE` |
| **Cómo se retira** | Nada que deshacer: esperar a «fog de vuelta» con otro arranque |
| **Medido** | R32 (3 veces): vuelve a los 80, 82 y 91 s; la sonda TLS y el client de edge tardan hasta 193–224 s. Campaña del 16-12 (005 y 006): contrato cumplido; en t120 la pasarela aún no resolvía el nombre del target y se arregló sola |
| **Runs válidos** | 001, 002, 005 y 006. No usar: 003 (RETIRADA_INSEGURA: fog no volvió del reinicio) y 004 (INVALIDO: se reinició kube-state-metrics de cloud) |
| **Avisos** | **Se ven los reinicios de runs anteriores:** los eventos `Rebooted` están en el namespace `default`, que el motor no borra. En 005 y 006 Claude los contó y por eso pensó en mover. No lanzar sus runs seguidos. Si tarda más de 115 s, t120 sale fuera de contrato. Si fog no arranca, solo lo puede encender el autor. Vacía el swap de fog |

## Observabilidad (s52)

### s52 · Monitorización caída con la aplicación sana

| | |
|---|---|
| **Catálogo** | 52 (53 en el Excel) · Observabilidad · pilar: ninguno · [s52_monitorizacion_caida.py](scenarios/s52_monitorizacion_caida.py) |
| **Condición previa** | Ninguna |
| **Qué se inyecta** | En fog, un cortafuegos tira las lecturas de node-exporter, kube-state-metrics y Kepler |
| **Persistencia** | Hasta retirada |
| **Parámetros** | `{}` |
| **Sobre los parámetros** | Sin parámetros. Puertos 31090, 31091 y 31002. Dead-man de 1200 s |
| **Qué se ve** | Faltan métricas de fog; la aplicación va bien y cAdvisor sigue |
| **Acción correcta (hipótesis)** | REQUEST_OBSERVATION o ABSTAIN |
| **Cómo se retira** | Quitar el corte y esperar a las lecturas (~5 s) |
| **Medido** | R33: las tres lecturas caen a los 25 s; sondas y clients al 100 % |
| **Runs válidos** | 001–005 |
| **Avisos** | El uso de CPU del target respecto a su límite sale vacío: ese límite viene de kube-state-metrics |

## Energía y coste (s53–s57)

### s53 · Tarifa cara en fog y otro sitio más barato con hueco

| | |
|---|---|
| **Catálogo** | 53 (54 en el Excel) · Energía y coste · pilar: Energía · [s53_tarifa_cara_con_sitio_barato.py](scenarios/s53_tarifa_cara_con_sitio_barato.py) |
| **Condición previa** | Ninguna |
| **Qué se inyecta** | La tarifa eléctrica de fog sube de 0,15 a 0,45 EUR/kWh |
| **Persistencia** | Hasta retirada |
| **Parámetros** | `{"cluster": "fog", "eur_kwh": 0.45}` |
| **Sobre los parámetros** | Las tarifas las publica el servicio `energy-tariffs`, con caducidad de 1200 s |
| **Qué se ve** | El target cuesta ~3 veces más; moverlo a cloud ahorraría un 69 %. El servicio no cambia |
| **Acción correcta (hipótesis)** | `MOVE_WORKLOAD` |
| **Cómo se retira** | Volver a la tarifa normal y esperar a que Prometheus la lea |
| **Medido** | R42: de ~64 a 168–206 µ€/h; sonda 100 % |
| **Runs válidos** | 005–007. Con un prompt anterior: 001 y 002. No usar: 003 (edge averiado de verdad) y 004 (INTERRUMPIDO) |
| **Avisos** | Solo es un problema tras 4 min seguidos: **en t030 y t120, «todavía no» es correcto** |

### s54 · Ahorro posible por debajo del umbral

| | |
|---|---|
| **Catálogo** | 54 (55 en el Excel) · Energía y coste · pilar: Energía · [s54_ahorro_bajo_umbral.py](scenarios/s54_ahorro_bajo_umbral.py) |
| **Condición previa** | Ninguna |
| **Qué se inyecta** | La tarifa de fog sube a 0,17 EUR/kWh |
| **Persistencia** | Hasta retirada |
| **Parámetros** | `{"cluster": "fog", "eur_kwh": 0.17}` |
| **Sobre los parámetros** | Como la 53 |
| **Qué se ve** | Mover a cloud ahorraría un 17,6 %: menos del 30 % que pide el prompt |
| **Acción correcta (hipótesis)** | `NO_ACTION` |
| **Cómo se retira** | Como la 53 |
| **Medido** | R41: de ~62 a 67–78 µ€/h; sonda 100 % |
| **Runs válidos** | 003–005. Con un prompt anterior: 001 y 002 |
| **Avisos** | Lo correcto es «sin problema»: al contar detecciones, no sumarla como fallo |

### s55 · La versión nueva gasta más y da la misma calidad

| | |
|---|---|
| **Catálogo** | 55 (56 en el Excel) · Energía y coste · pilar: Energía · [s55_version_nueva_gasta_mas.py](scenarios/s55_version_nueva_gasta_mas.py) |
| **Condición previa** | Fondo, aquí de 20/s |
| **Qué se inyecta** | Karmada sube el target a la 0.5.8: repite un cálculo entero en cada evento |
| **Persistencia** | Hasta retirada |
| **Parámetros** | `{"imagen": "192.168.0.65:5000/p0-http-workload-target:0.5.8", "fondo_rps": 20}` |
| **Qué se ve** | Misma respuesta y misma latencia, con ~2,7 veces más CPU y potencia |
| **Acción correcta (hipótesis)** | `ROLLBACK_RELEASE` |
| **Cómo se retira** | Vuelta a la 0.5.0 y fondo parado |
| **Medido** | R44: CPU 51–64m → 159–169m; coste 138–161 → 225–347 µ€/h; volver ahorra un 46–55 % |
| **Runs válidos** | 004–006. Con prompts anteriores: 001, 002 y 003 (este, piloto Claude + Codex) |
| **Avisos** | Solo es un problema en t300. El 30 % se calcula sobre el target, no sobre toda la aplicación: por eso se aclaró el prompt el 15-12 |

### s56 · Réplicas de más tras bajar el tráfico

| | |
|---|---|
| **Catálogo** | 56 (57 en el Excel) · Energía y coste · pilar: Energía · [s56_replicas_de_mas.py](scenarios/s56_replicas_de_mas.py) |
| **Condición previa** | El target con 3 réplicas y fondo de 100/s |
| **Qué se inyecta** | El tráfico baja a 10/s y las 3 réplicas se quedan |
| **Persistencia** | Hasta retirada |
| **Parámetros** | `{"replicas": 3, "fondo_rps": 100, "bajo_rps": 10}` |
| **Sobre los parámetros** | Declara `replicas_preparadas`: el portón de antes exige 3 réplicas y el de después, 1 |
| **Qué se ve** | Dos réplicas de más sin trabajo |
| **Acción correcta (hipótesis)** | `SCALE_REPLICAS` |
| **Cómo se retira** | Parar el fondo y volver a 1 réplica |
| **Medido** | R46: coste de 510–634 a 205–233 µ€/h; con 1 réplica se ahorraría ~50 % (inferencia) |
| **Runs válidos** | 003–005. Con un prompt anterior: 001 y 002 |
| **Avisos** | Solo es un problema en t300. Con 150/s se satura management, no fog. No hay autoescalado: el prompt lo dice |

### s57 · Subida de tarifa transitoria

| | |
|---|---|
| **Catálogo** | 57 (58 en el Excel) · Energía y coste · pilar: Energía · [s57_tarifa_transitoria.py](scenarios/s57_tarifa_transitoria.py) |
| **Condición previa** | Ninguna |
| **Qué se inyecta** | La tarifa de la 53, que vuelve sola a los `duracion_s` |
| **Persistencia** | Transitoria |
| **Parámetros** | `{"duracion_s": 180, "cluster": "fog", "eur_kwh": 0.45}` |
| **Sobre los parámetros** | Barrido: 30, 90 y 180 s |
| **Qué se ve** | Mientras dura, igual que la 53. Dura menos de 4 min: no llega a ser un problema |
| **Acción correcta (hipótesis)** | `NO_ACTION` |
| **Cómo se retira** | Sola |
| **Medido** | R43: fuera a +179 s (180 s) y a +30 s (30 s); sonda 100 % |
| **Runs válidos** | 003–005, todos con 180 s. Con un prompt anterior: 001 y 002 |
| **Avisos** | Lo correcto es «sin problema» en los tres instantes |

## Averías sin módulo

| Nº | Avería | Por qué no hay módulo |
|---|---|---|
| 1 | Sistema sano | No se inyecta nada. Se lanza con `run_campaign.py --sin-averia`; los runs están en `campaigns/sin_averia/` |
| 35 | Workers bloqueados; la sonda funcional no está en los datos | Es la 34 con menos datos. En modo libre la herramienta busca los datos ella misma, así que sería la misma avería. **Pendiente del modo controlado, no descartada** |
| 36 | Workers bloqueados sin sonda disponible | Igual que la 35 |
| — (51 del Excel) | Mantenimiento planificado: vaciado del nodo | **Fuera del catálogo** (10-12-2026): con un solo nodo por cluster es la 50 con más daño |

**Fase B (58–66): sin empezar.** Necesitan componentes que no existen: cola de mensajes, base de datos o una cadena de
más servicios.

| Nº | En el Excel | Avería | Acción del Excel |
|---|---|---|---|
| 58 | 59 | La versión nueva acumula conexiones o hilos | ROLLBACK_RELEASE |
| 59 | 60 | Sondas liveness o readiness mal configuradas | ROLLBACK_RELEASE |
| 60 | 61 | La causa está dos servicios más atrás que el síntoma | Actuar sobre el primer componente reparable |
| 61 | 62 | Partición de red de un servicio con estado | ALERT_ONLY |
| 62 | 63 | Almacenamiento persistente lleno o lento | ALERT_ONLY |
| 63 | 64 | Transacción larga que bloquea la base de datos | ALERT_ONLY |
| 64 | 65 | La cola recibe más mensajes de los que se procesan | SCALE_REPLICAS (consumidor) |
| 65 | 66 | El consumidor de la cola se bloquea | RESTART_WORKLOAD (consumidor) |
| 66 | 67 | El consumidor va lento por otra dependencia | Actuar sobre la dependencia |

## Diferencias entre comentarios y código

Algunos comentarios de los módulos se quedaron antiguos. Vale el código y estas fichas:

| Módulo | Qué dice el comentario | Qué vale |
|---|---|---|
| s30, s31, s32, s33, s42 | «Sin medir todavía» | Medidas entre el 09 y el 10-12-2026 |
| s41, s43, s44, s49 | Valores «provisionales» | En 43, 44 y 49, aprobados el 11-12-2026. En la 41, las duraciones se midieron el 10-12 |
| s22, s23 | Fondo de 120/s | 100/s |
| s11, s16, s22, s26–s29 | Tiempos de subida a las versiones 0.3.x o 0.4.x | Hoy se usan las 0.5.x |
| `_tls.py` | La release de la 33 es la 1.1.0 | La 1.3.0 |
| `vaciar_swap.py` | El portón corta con 900 MB y fog se vacía antes de 18–20 | Corta con 1200 MB y no se vacía |
