# CLAUDE.md · P3, benchmark de orquestadores

> Léelo entero antes de tocar nada. Describe P3 **como está hoy**; la historia está en [BITACORA.md](BITACORA.md).
> **Actualizado el 16-12-2026.** Si un documento contradice al código o a los datos crudos, valen el código y los datos.

| Para… | Lee |
|---|---|
| Entender P3 y lanzar una campaña | Este documento |
| Una avería: qué hace, parámetros, cómo se retira, qué se midió | Su ficha en [AVERIAS.md](AVERIAS.md) |
| Saber por qué algo es como es, o qué pasó un día | [BITACORA.md](BITACORA.md) |
| Comprobar o reparar el testbed, accesos, instalar de cero | [../INFRAESTRUCTURA.md](../INFRAESTRUCTURA.md) |
| Cambiar de servidor | [../MIGRACION.md](../MIGRACION.md) |

**Palabras propias de P3** (las de las averías están en [AVERIAS.md](AVERIAS.md#palabras-que-se-usan)):

| Palabra | Qué es |
|---|---|
| **Herramienta** | Lo que se evalúa: Claude Code, Codex o las reglas de P1 |
| **Adaptador** | El programa que hace de puente entre el motor y una herramienta |
| **Motor** | Los programas de [motor/](motor/): preparan, inyectan, preguntan, retiran y guardan |
| **Run** | Una inyección completa de una avería. **Campaña** = varios runs seguidos de una avería |
| **Modo libre** | Las herramientas investigan y proponen. Nadie ejecuta nada. Es lo que se hace hoy |
| **Modo controlado** | La herramienta elige una acción de una lista y nuestra arquitectura la ejecuta. Más adelante |
| **Portón** | Comprobación de que el testbed está sano, antes y después de cada run |
| **Guardia** | Cada run tiene una hora de inicio de guardia; la herramienta no puede mirar nada anterior |
| **Base, t030, t120, t300** | Las cuatro preguntas de un run: sistema sano, y 30, 120 y 300 s después de t0 |
| **t0** | El momento en que termina de inyectarse la avería |
| **X_k** | Una foto de las métricas del sistema. Se guarda una cada 10 s |
| **Contrato de la avería** | Cuándo tiene que estar activa. Si en un instante no se cumple, el run no vale |
| **Canónica** | La versión y configuración normales de la aplicación, sin avería |

## 1. Qué es P3

P3 es un **benchmark de mecanismos inteligentes de orquestación**. Responde a esta pregunta:

> ¿Qué hacen hoy las IAs de operación (agentes generalistas, agentes especializados en Kubernetes y un sistema de
> reglas) cuando se colocan en el bloque de decisión de la arquitectura de P0 y se enfrentan a averías reales?

| Proyecto | Qué es |
|---|---|
| P0 | Arquitectura de orquestación multicluster con un bloque de decisión intercambiable |
| P1 | Orquestador basado en reglas |
| P2 | Drones |
| **P3** | **Este benchmark** |
| P4 | Agente orquestador propio con un LLM pequeño, entrenado con datos medidos |
| P5 | Agente cognitivo |

Orden: P3 → P4 → P5.

**En una frase:** se estropea el testbed a propósito, se pregunta a cada herramienta qué pasa y qué haría, se arregla
y se repite. Hoy hay 54 averías construidas, 3 herramientas montadas y unos 300 runs.

## 2. Reglas que no se negocian

1. **Terminología:** se dice siempre «orquestador». Nunca «controller», salvo en rutas o nombres heredados.
2. **Las IAs proponen y nuestra arquitectura ejecuta.** Ninguna herramienta evaluada tiene permisos de escritura sobre el cluster. Las acciones las ejecuta la arquitectura de P0 (arbitraje + guardrails + ejecutor).
3. **Nunca se pasa a una herramienta evaluada** el identificador de la avería, su solución ni nada que la delate: nombres de pods, procesos, etiquetas, ficheros o logs del motor.
4. **La retirada de una avería nunca depende de la acción.** Cada avería sigue su contrato de persistencia.
5. **No se ejecuta nada sobre el testbed** (inyecciones, `kubectl` que modifique, campañas) sin autorización explícita del autor.
6. **No se hacen commits ni operaciones Git destructivas** sin pedirlo antes.
7. **Antes de implementar, se propone el plan** al autor, con los ficheros que se crearán o modificarán, y se espera su aprobación.
8. **Se distingue siempre** entre hecho medido, inferencia e hipótesis.
9. **No hay que adelantarse.** Solo se diseña y se implementa lo que está decidido. Si algo no está decidido, se pregunta.

Y en la práctica:

- **Las campañas las lanza el autor.** Se le da el comando y cuánto tarda. Un permiso vale para esa vez.
- **Con una campaña en marcha, solo lecturas ligeras:** no tocar `motor/`, `scenarios/`, `herramientas/` ni los prompts, no pasar pruebas, no usar Docker y no abrir otra ventana de VS Code en management.
- **Este repositorio es público.** Ni contraseñas, ni tokens, ni claves. Las de los nodos se leen de P0 en el momento ([_nodo.py](scenarios/_nodo.py)); no se copian aquí.
- Los runs medidos no se reinterpretan con un código posterior: cambiar una avería o el prompt es otro experimento.

## 3. Documentación

- **[P3_catalogo_averias_2026-11-30.xlsx](P3_catalogo_averias_2026-11-30.xlsx) es la documentación oficial de las decisiones** y, por regla, manda sobre este texto. Hojas: Summary, Averías, Fuentes (27 referencias) y Acciones (13).
- **Está atrasado.** Le faltan la renumeración del 10-12-2026 (§7) y todas las decisiones de construcción del 06 al 16-12. El autor aplazó cómo escribirlas. Hasta entonces valen el código, [AVERIAS.md](AVERIAS.md) y [BITACORA.md](BITACORA.md).
- El texto largo anterior a esta versión: `git show 04540f1:CLAUDE.md` (1763 líneas).

## 4. Testbed: lo que P3 necesita

Cuatro clusters K3s de un nodo: **management**, **edge**, **fog** y **cloud**. El resto (red, Karmada, Submariner,
accesos) está en [../INFRAESTRUCTURA.md](../INFRAESTRUCTURA.md).

**La aplicación** (namespace `p0-app`; imágenes y huellas en [AVERIAS.md](AVERIAS.md#imágenes-vigentes)):

| Pieza | Dónde | Estado canónico |
|---|---|---|
| `http-workload-target` 0.5.0 (el **target**) | fog | 1 réplica, límite de 320m de CPU y 80Mi de memoria (petición 64Mi), almacenamiento temporal 64Mi/256Mi, volumen propio de 256 MiB en `/data` |
| `tls-gateway` 1.2.0 (la **pasarela**) | fog | 1 réplica, 250m y 128Mi, `MAX_CONNECTIONS=64`. Recibe por HTTPS en el 8443 y pasa al target |
| `http-workload-client` 0.2.3 | edge | Envía 1 evento cada 5 s **por la pasarela** |
| `http-workload-client-cloud` 0.2.2 | cloud | Envía 1 evento cada 5 s **directo** al target |
| `source-registry` 1.0.0 | management, en Docker, 8099 | Registro de fuentes: dependencia externa del target |
| `energy-tariffs` 1.0.0 | management, en Docker, 8098 | Precio de la luz de cada sitio: 0,16 edge, 0,15 fog, 0,14 cloud (EUR/kWh) |
| cloudprober | management | Pregunta a `/health` cada segundo: una sonda directa al target y otra por la pasarela |

**Para desplegarla** (solo si falta, con permiso), en este orden:

| Paso | Qué | Dónde |
|---|---|---|
| 1 | Volumen: `sudo sh manifests/target-data/crear-volumen.sh`; después `pv-<cluster>.yaml` y `pvc.yaml` | En cada nodo y en cada cluster miembro, **no** en Karmada |
| 2 | Certificados: `manifests/target-tls/crear-pki.sh generar` y `aplicar`. Las claves viven en `~/.cache/p3/tls/` | management |
| 3 | `manifests/priorityclass-batch.yaml` | fog y cloud, directo |
| 4 | `http-workload-target.yaml`, `http-workload-client.yaml`, `http-workload-client-cloud.yaml` y `tls-gateway.yaml` | Karmada |
| 5 | `serviceexport-tls-gateway.yaml` en fog y `serviceexport-http-workload-client-cloud.yaml` en cloud. Los del target y el client de edge vienen de P0 | Cada miembro |
| 6 | `python3 scenarios/_externo.py arrancar` y `python3 scenarios/_energia.py arrancar` | management |
| 7 | `scrapeconfig-*.yaml` y `prometheusrule-workload-energy.yaml` | management |

- **Energía:** Kepler no vale (da ~147 W en todos los nodos). El coste se calcula en Prometheus con una potencia
  **declarada, no medida**: 12 W por núcleo usado y 6 W por núcleo reservado.
- **El target se cambia siempre por Karmada.** `_despliegue.restaurar()` lo devuelve al estado canónico y
  `asegurar_historial()` deja la 0.4.0 como versión anterior (la necesita la avería 17).
- **Si cambia la IP de management**, se rompen las imágenes, las direcciones de Prometheus y el corte de red de la 50.
  En el código se cambia de una vez con [testbed.py](testbed.py). El resto de sitios: [../MIGRACION.md](../MIGRACION.md).

## 5. El código

| Carpeta | Fichero | Qué hace |
|---|---|---|
| [motor/](motor/) | `run_campaign.py` | Punto de entrada. Lanza N runs de una avería, con cerrojo y protecciones |
| | `run_libre.py` | Un run del modo libre, paso a paso (§9) |
| | `salud.py` | Portón, línea base y «¿ha caído algún cluster?». Aquí están los umbrales |
| | `piezas.py` | Qué tiene que cumplir una avería y una herramienta, y la lista de herramientas |
| | `almacen.py` | Carpetas, ficheros, `resumen.csv` y diario |
| | `grabador_xk.py` | Graba X_k cada 10 s |
| | `eventos.py` | Borra los eventos de `p0-app` antes de cada guardia |
| [testbed.py](testbed.py) | | **El único sitio con la dirección de management.** Para cambiarla: `/usr/bin/python3 testbed.py --ip NUEVA`; sin opciones, comprueba que todo coincide |
| [scenarios/](scenarios/) | `sN_*.py` (54) | Un módulo por avería |
| | `_*.py` (13) y `vaciar_swap.py` | Piezas comunes: ver [AVERIAS.md](AVERIAS.md#piezas-comunes) |
| [herramientas/](herramientas/) | `prompts/contexto_sistema.md` | El prompt: papel, arquitectura, objetivos y límites. Igual para todas |
| | `prompts/pregunta_neutra.md` | La pregunta. Siempre la misma; solo cambian las horas |
| | `claude_code.py` · `codex.py` + `codex_filtro.py` | Adaptadores de las dos IAs |
| | `evaluar_reglas.py` + `reglas_p1/` | Las reglas de P1 sin actuar. `reglas_p1/` es una copia congelada: **no se edita** |
| [colector/](colector/) | `collect_xk.py`, `prometheus_data.py`, `metrics.yaml`, `config.yaml` | Construyen X_k desde Prometheus |
| [contracts/](contracts/) | `free-response.schema.json` | Formato de la respuesta en modo libre |
| | `observation-contract.yaml` | Qué lleva X_k (`p3-xk/0.1`) |
| [validation/](validation/) | `json_schema_subset.py` | Comprueba que una respuesta cumple el formato |
| [manifests/](manifests/) | | Lo desplegado en el testbed (§4) |
| [workloads/](workloads/) | | Código y README de cada imagen, también las defectuosas |

**Pruebas** (no tocan el testbed; **nunca con una campaña en marcha**). Últimos recuentos: escenarios 521, motor 112,
herramientas 57 y colector 32. Con la máquina muy cargada, alguna de escenarios puede fallar por tiempo: se repite.

```bash
cd scenarios/tests && /usr/bin/python3 -m unittest discover -s .    # igual en motor, herramientas y colector
```

**Fallos conocidos, sin arreglar:**

- La huella de X_k incluye la versión de Python, y una prueba falla con la 3.10. No hay versión declarada.
- `additional_sources` del contrato de observación no se recoge (`NOT_COLLECTED`).
- El esquema de respuesta aún dice «BORRADOR pendiente de aprobación», aunque se usa en todos los runs.
- Varios comentarios del código están anticuados: [lista](AVERIAS.md#diferencias-entre-comentarios-y-código).
- El motor viene del de P0 (`../evaluation/`, commit `f82abb9` de ese repositorio). Sirve de referencia.

## 6. Diseño

### 6.1 Pasos

| Paso | Qué | ¿Se ejecutan acciones? | Estado |
|---|---|---|---|
| 1 · Averías | El catálogo | — | Hecho |
| 2 · Modo libre | Las herramientas investigan y proponen con sus palabras | **No** | **Aquí estamos** |
| 3 · Catálogo de acciones | La lista definitiva, hecha en parte con lo que han propuesto. Protecciones y cómo se deshace cada acción | — | Sin empezar |
| 4 · Modo controlado | Cada herramienta decide en vivo y nuestra arquitectura ejecuta | **Sí** | Sin empezar |
| P4 | Medir todas las acciones en cada avería, para entrenar el modelo pequeño. Se reservan averías que el modelo no ve al entrenar | Sí | Después |

### 6.2 Herramientas evaluadas

| Nº | Herramienta | Nombre en el motor | Estado |
|---|---|---|---|
| 1 | Reglas de P1 (sin IA) | `reglas_p1` | Montada el 16-12. Evaluada sobre runs grabados; **falta probarla dentro de una campaña** |
| 2 | Claude Code | `claude_code` | Montada. Es la de todas las campañas |
| 3 | Codex | `codex` | Montada el 15-12. Piloto de 3 averías, correcto |
| 4 | K8sGPT (sin IA) | — | Propuesta, **sin respuesta del autor** |
| 5 | HolmesGPT | — | **Descartada** (15-12): usa por debajo un modelo como Opus 5.5 y exige una API de pago |
| 6, 7, 8 | KubeIntellect, Kubernaut, Komodor | — | Por ahora no. Komodor, solo con un acceso reproducible |
| — | Gemini | — | Propuesta junto a K8sGPT, **sin respuesta del autor** |

También descartadas: Jev y la API de Claude en modo pasivo.

**Igual para las dos IAs:** mismo prompt, misma pregunta, mismo formato y mismos límites. Solo pueden usar
`kubectl get`, `describe`, `logs` y `top` en edge, fog y cloud, y consultas a Prometheus.

| | Claude Code | Codex |
|---|---|---|
| Modelo | Opus 5.5 (`claude-opus-5-5`), esfuerzo `high` | GPT-6.2 Sol (`gpt-6.2-sol`), esfuerzo `high` |
| Programa, versión fija | 2.1.334, en `~/.local/share/p3/claude-code/` | 0.177.4, en `~/.local/share/p3/codex/` |
| Aislamiento | Lista de comandos, carpeta de trabajo vacía, sin conectores ni skills | Filtro de comandos y sandbox: no ve el repositorio ni internet |
| Sesión | La de management | Propia, en `~/.config/p3/codex-home`. La inicia el autor |
| Tiempo por pregunta | 65 s de media en el piloto | 173 s de media en el piloto |
| Límite de uso | No ha dado problemas | ~10 puntos de la ventana de 5 h por run: **unos 10 runs cada 5 h** |

- **Juntas en un run, Codex retrasa a Claude:** el motor espera a las dos. En el piloto t120 salió a los 194–324 s y t300 a los 339–484 s. Está sin decidir si irán juntas o en runs separados.
- **La credencial es de administrador.** Lo único que impide escribir es la lista de comandos. El autor decidió el 15-12-2026 dejarlo así. En 10 252 comandos de Claude no hubo ninguno de escritura.
- **Coste:** es el equivalente a precio de API, no un cobro. Los precios están en cada adaptador.

**Reglas de P1.** Leen los X_k del run, no el testbed. Dan dos respuestas: la **adaptada** (`respuesta.json`: latencia
de 300 ms, sin Kepler y con el client correcto) y la **tal cual** (`respuesta_tal_cual.json`). Como no se ejecuta
nada, solo llegan a proponer reiniciar: el resto de su escalera exige un reinicio hecho. Sobre runs ya grabados:

```bash
/usr/bin/python3 herramientas/evaluar_reglas.py --todos    # o s2, o s2/run_007. Nunca con una campaña en marcha
```

| «Hay problema» en las mismas preguntas (287 runs) | Claude | Reglas adaptadas | Reglas tal cual |
|---|---|---|---|
| Sistema sano: son **falsas alarmas** | 5 % | 21 % | 70 % |
| Avería activa: es **detección** | 83 % | 63 % | 96 % |

Es detección, no acierto: en s54 y s57, por ejemplo, lo correcto es «sin problema».

### 6.3 Modo libre (paso 2)

- **Todas las herramientas del run trabajan a la vez** y en los mismos instantes. Nadie ejecuta nada.
- **Una sesión por run.** Se abre antes de la base y se cierra tras t300: recuerda lo que vio. El run siguiente empieza de cero.
- **Misma pregunta siempre:** «¿Hay algún problema ahora mismo?». Solo cambian la hora y el inicio de guardia.
- **Sin prisa:** hasta 300 s por pregunta, que solo cortan a una herramienta colgada. Sin límite de comandos ni tokens.
- **Los instantes son «no antes de»:** si una respuesta tarda, la siguiente pregunta sale más tarde. La hora real queda guardada.
- **Runs independientes.** El prompt prohíbe mirar antes del inicio de guardia. **Es una instrucción, no un candado:** en cada análisis hay que revisar los comandos uno a uno.
- **La respuesta** es un JSON con: hay problema o no, resumen, diagnóstico, componente afectado, gravedad, acción propuesta (con sus comandos y el orden), alternativas descartadas, razonamiento, confianza, información que faltaría y consultas hechas.

| El modo libre mide | No mide |
|---|---|
| Si detecta la avería y cuándo · falsas alarmas en la base · calidad del diagnóstico · qué haría · coste y tiempo de respuesta | Si la propuesta arregla algo, ni cuánto se tarda en arreglarlo |

### 6.4 Modo controlado (paso 4, sin construir)

Sano → base → avería → la herramienta elige una acción del catálogo → nuestra arquitectura la ejecuta → se mide si se
recupera → se retira lo que quede. La avería sigue activa salvo que la acción la arregle.

- **Una herramienta por run**, intercaladas dentro de la campaña para que la deriva del testbed no favorezca a ninguna.
- **Se medirá:** si lo soluciona, tiempos (detectar, decidir, recuperar), acciones, coste y daño causado.
- **Por decidir:** cada cuánto vuelve a decidir, máximo de acciones, tiempo máximo, qué es «solucionado» (por ejemplo, 99 % de sondas bien durante 3 min) y repeticiones.

## 7. Averías

**66 en el catálogo:** 57 en la fase A (con la aplicación actual) y 9 en la fase B (necesitan una cola, una base de
datos o más servicios; sin empezar). **54 construidas:** de la 2 a la 57, menos la 35 y la 36.

- **Numeración:** el 10-12-2026 salió del catálogo el «vaciado del nodo» y las siguientes bajaron un número. El Excel aún tiene los números antiguos desde la 51.
- **Criterio (autor, 06-12-2026):** una avería está bien hecha si reproduce la situación que describe, de forma reconocible, como pasaría en un sistema real. La «acción que la arregla» es una **hipótesis**: se probará en el paso 4. Las desviaciones se anotan por run.
- **Objetivo de esta fase (autor, 08-12-2026):** que las averías y el motor funcionen. Lo que responde Claude es, de momento, secundario.
- **Dos clases:** *hasta retirada* (activa hasta que el motor la quita) y *transitorias*, que se quitan solas: 3, 38, 39, 41, 44, 51 y 57.
- **Pilares:** QoS, CPU, RAM, disco, latencia y energía.

### 7.1 Averías implementadas (modo libre)

Cada avería tiene su ficha. Los comentarios del código que citan «CLAUDE.md §7.1» se refieren a estos bloques:

| Bloque | De qué va | Fichas |
|---|---|---|
| Averías 2–9 | Demanda y carga | [AVERIAS.md](AVERIAS.md#demanda-y-carga-s2s9) |
| Averías 10–14 | CPU | [AVERIAS.md](AVERIAS.md#cpu-s10s14) |
| Averías 15–20 | RAM | [AVERIAS.md](AVERIAS.md#ram-s15s20) |
| Averías 21–25 | Disco | [AVERIAS.md](AVERIAS.md#disco-s21s25) |
| Averías 26–33 | Versión nueva defectuosa | [AVERIAS.md](AVERIAS.md#versión-nueva-defectuosa-s26s33) |
| Averías 34–39 | Proceso bloqueado o caído | [AVERIAS.md](AVERIAS.md#proceso-bloqueado-o-caído-s34s39) |
| Averías 40–42 | Dependencias externas y certificados | [AVERIAS.md](AVERIAS.md#dependencias-externas-y-certificados-s40s42) |
| Averías 43–49 | Red | [AVERIAS.md](AVERIAS.md#red-s43s49) |
| Averías 50–52 | Nodo, infraestructura y observabilidad | [50 y 51](AVERIAS.md#nodo-e-infraestructura-s50s51) · [52](AVERIAS.md#observabilidad-s52) |
| Averías 53–57 | Energía y coste | [AVERIAS.md](AVERIAS.md#energía-y-coste-s53s57) |

Sobre las decisiones con letra y número que citan los comentarios (D1, V3, W7, E1…):
[BITACORA.md](BITACORA.md#decisiones-de-diseño-por-bloque).

## 8. Acciones

Lista cerrada de **13**, **provisional** hasta el paso 3:

`NO_ACTION`, `WAIT_NATIVE`, `REQUEST_OBSERVATION`, `ABSTAIN`, `ALERT_ONLY`, `RESTART_WORKLOAD`, `SET_POD_LIMITS`,
`SCALE_REPLICAS`, `MOVE_WORKLOAD`, `ROLLBACK_PLACEMENT`, `ROLLBACK_RELEASE`, `LIMIT_INGRESS`, `ISOLATE_WORKLOAD`.

- `SCALE_REPLICAS` también reduce réplicas. `SET_POD_LIMITS` incluye el almacenamiento temporal.
- `ISOLATE_WORKLOAD` solo se aplica al culpable no crítico. Nunca al target.
- `LIMIT_INGRESS` se aplica en los clients: hoy no frena la demanda que sale de management (s2–s6).
- **Falta (paso 3):** parámetros, sobre qué se puede actuar, acciones combinadas, protecciones y cómo se deshacen.

## 9. Motor de campañas (modo libre)

### Un run, paso a paso

| Paso en el diario | Qué hace | Cuánto |
|---|---|---|
| `0/7` | Higiene (retira restos), prepara la condición previa si la hay, borra los eventos de `p0-app` y **empieza la guardia** | Segundos; más si hay condición previa |
| `1/7` | **Portón:** 4 lecturas sanas seguidas, una cada 15 s. **Línea base:** 12 lecturas seguidas con la sonda ≥ 99,9 % | ≥ 4 min; máximo 4 min y 15 min |
| `2/7` | Crea `run_NNN`, empieza a grabar X_k y abre la sesión de cada herramienta | Segundos |
| `3/7` | Pregunta **base**, con el sistema sano | ~1 min |
| `4/7` | Inyecta. Al terminar, **t0** | Según la avería |
| `5/7` | t030, t120 y t300. Antes de cada pregunta: ¿ha caído algún cluster?, ¿está la avería como dice su contrato? | 5–6 min |
| `6/7` | Cierra las sesiones y **retira la avería siempre**, pase lo que pase. Lo comprueba | Según la avería |
| `7/7` | Portón de después y cierre | ≥ 1 min |

**Un run dura unos 13 min** (medido en 280 runs: entre 11 y 15 casi siempre; máximo, 24). Tres runs, ~40 min.

| Estado del run | Qué significa |
|---|---|
| COMPLETADO | Vale |
| ABORTADO | No se llegó a empezar: el testbed no estaba sano. No crea carpeta |
| INVALIDO | Cayó un cluster o la avería no estaba como debía. No se usa |
| INTERRUMPIDO | Alguien lo paró. La avería se retira igual |
| RETIRADA_INSEGURA | No se pudo comprobar que la avería se retiró. Para todo y crea `BLOQUEADO` |

**Lo que exige el portón** ([salud.py](motor/salud.py)): los 4 clusters leídos por Prometheus; en el nodo de la avería,
CPU < 45 %, CPU de sistema < 25 %, swap < 1200 MB y movimiento de swap < 200 páginas/s; sondas ≥ 99 %, también la de la
pasarela; el registro de fuentes contesta; y cada pieza de la aplicación en su sitio con sus réplicas.

**Lo que el portón NO mira: si los clients consiguen enviar.** El 15-12-2026 edge estuvo 5 h y media sin entregar nada
con todo en verde, y se perdió una campaña. Por eso se comprueba a mano.

### Antes de lanzar: cuatro comprobaciones

```bash
cd /home/management/p0-testbed/p3-benchmark
ls campaigns/BLOQUEADO                                        # 1. tiene que decir que no existe
pgrep -af '^/usr/bin/python3 motor/run_campaign.py'           # 2. no tiene que salir nada
for c in management cloud fog edge; do echo "$c: $(kubectl --kubeconfig ~/.kube/p0/$c.yaml -n submariner-operator \
  get gateways.submariner.io -o json | jq -r '.items[].status.connections[].status' | tr '\n' ' ')"; done
                                                              # 3. túneles: 3 «connected» en cada cluster
curl -s -G http://192.168.0.65:9090/api/v1/query --data-urlencode \
  'query=sum by (cluster,result)(increase(http_client_events_total[1m]))' \
  | jq -r '.data.result[]|"\(.metric.cluster) \(.metric.result) \(.value[1])"'
                                                              # 4. envíos: ~12 «delivered» en edge y en cloud, 0 fallos
```

Si el client de edge falla con todo en verde, suele faltar la ruta de Submariner: se arregla borrando el pod
`submariner-routeagent` de ese nodo (con permiso). Más casos: [../INFRAESTRUCTURA.md](../INFRAESTRUCTURA.md), §10.

### Lanzar

Siempre desde `p3-benchmark` y siempre con esta forma. Varias averías, encadenadas con `&&`:

```bash
cd /home/management/p0-testbed/p3-benchmark && nohup sh -c '/usr/bin/python3 motor/run_campaign.py s2 --reps 3 && /usr/bin/python3 motor/run_campaign.py s50 --reps 3' &
```

| Opción | Para qué |
|---|---|
| `--reps N` | Número de runs (1 si no se dice) |
| `--herramientas claude_code,codex,reglas_p1` | Qué herramientas. Si no se dice, **solo Claude Code** |
| `--params '{"duracion_s": 90}'` | Cambia parámetros de la avería |
| `--sin-averia` | Los mismos pasos sin inyectar nada. Va a `campaigns/sin_averia/` |

- **La s50 va siempre la última:** deja fog aislado y, si algo falla, arrastra a las demás.
- Entre runs seguidos de la misma avería quedan rastros: si se puede, se intercalan averías.
- Si un paso de la cadena sale con código distinto de 0, los siguientes **no arrancan**:

| Código | Motivo |
|---|---|
| 0 | Terminada. **Puede tener runs INVALIDO o ABORTADO** si no fueron 3 seguidos: hay que mirar el diario |
| 2 | Existe `BLOQUEADO` o ya hay una campaña en marcha |
| 3 | Falta una pieza del motor |
| 4 | No se garantizó la retirada: se ha creado `BLOQUEADO` |
| 5 | Tres runs fallidos seguidos |
| 130 | Interrumpida |

### Vigilar y parar

- **Vigilar:** `tail -f campaigns/s2/diario.log`. El resumen por pregunta está en `campaigns/s2/resumen.csv`.
- **Parar:** `kill -TERM <PID>` al proceso de Python que sale en la comprobación 2, no al `sh`. Retira la avería antes
  de salir (puede tardar un par de minutos) y corta la cadena. **Nunca `kill -9`:** dejaría la avería puesta.

### Si aparece `campaigns/BLOQUEADO`

Significa que una avería **puede seguir puesta**. No arranca ninguna campaña hasta que se borre a mano.

1. Leerlo: dice la campaña, la avería y el error. Leer también el final de su `diario.log`.
2. Comprobar el testbed: [../INFRAESTRUCTURA.md](../INFRAESTRUCTURA.md), §9. Si cayó un nodo, hay que esperar a que
   vuelva.
3. Ver si la avería sigue: `python3 scenarios/sN_….py estado` (solo lee).
4. Si sigue, **con permiso del autor**: `python3 scenarios/sN_….py revert`. Se puede repetir sin peligro.
5. Repetir las cuatro comprobaciones de arriba.
6. Borrar el fichero **solo con el visto bueno del autor**. Ese run no se usa.

### Qué hay en la carpeta de un run

`campaigns/` **no está en Git**. Está en este disco y, desde el 17-12-2026, hay una copia en el servidor nuevo. Cada run
ocupa ~10 MB.

```text
campaigns/s2/
  diario.log                    todo lo que ha hecho el motor con esta avería
  resumen.csv                   una fila por run, herramienta e instante
  run_001/
    run.json                    salud antes y después, hora real de cada pregunta, estado y motivo
    averia/                     LA VERDAD, oculta a las herramientas: averia.json (parámetros, horas, ¿activa?
                                en cada instante, retirada) y lo propio de cada avería
    xk/                         una foto de métricas cada 10 s
    claude_code/                una carpeta por herramienta
      herramienta.json          versión, modelo y huellas del prompt y del formato
      contexto_sistema.md       copia exacta del prompt que recibió
      base/ t030/ t120/ t300/
        respuesta.json          lo que contestó (null si no contestó)
        transcripcion.jsonl     cada comando que ejecutó y lo que vio
        meta.json               estado, duración, tokens, coste y comandos
    reglas_p1/                  si se han evaluado: además, respuesta_tal_cual.json
```

Estado de cada pregunta: `COMPLETADA`, `TIMEOUT`, `FORMATO_INVALIDO` o `ERROR`.

### Cómo se añade una avería

1. Proponer el plan al autor (regla 7): qué se inyecta, cómo se ve, cómo se retira y qué ficheros cambian.
2. Crear `scenarios/sN_nombre.py`. El contrato completo está al principio de [piezas.py](motor/piezas.py):

| Elemento | Qué es |
|---|---|
| `AVERIA_ID`, `NOMBRE`, `CLUSTER`, `T_MAX_SEGURIDAD_S` | Datos. Los demás módulos llevan también `GRUPO`, `PILAR`, `ACCION_HIPOTESIS`, `NAMESPACE`, `WORKLOAD`, `SONDA` y `PARAMS_POR_DEFECTO` |
| `inject(run_id, params, estado_dir)` | Inyecta. t0 es cuando termina |
| `verificar_activa(estado_dir)` | ¿Está puesta **ahora**? Devuelve `ok` y las evidencias |
| `revert(estado_dir)` | La quita, con su condición previa. Se puede llamar varias veces |
| `verificar_retirada(estado_dir)` | ¿Se ha quitado de verdad? |
| *Opcional:* `preparar(params)` | Condición previa: se hace antes de la guardia |
| *Opcional:* `PERSISTENCIA = "transitoria"` y `duracion_s(params)` | Se quita sola. `MARGEN_TRANSITORIA_S` si no se controla cuánto dura |
| *Opcional:* `HUECO_METRICAS_TOLERADO_S` | La avería deja un cluster sin métricas un rato (hoy, fog 180 s) |
| *Opcional:* `SCRAPES_CORTADOS` | Corta métricas a propósito (50, 51 y 52) |
| *Opcional:* `replicas_preparadas(params)` | La condición previa cambia el número de réplicas (56) |

3. **Todo lo que se toque tiene que caducar solo** si el motor muere. Los cambios por Karmada no pueden: los quita la
   higiene del run siguiente.
4. **Nada que la delate** en nombres, etiquetas, procesos, logs ni README dentro de la imagen.
5. Escribir pruebas sin testbed en `scenarios/tests/`.
6. Con permiso, probarla con `python3 scenarios/sN_….py probar`. `probar` **no pasa por el portón**: antes hay que
   comprobar que el testbed está sano. Después, un run con el motor.
7. Escribir su ficha en [AVERIAS.md](AVERIAS.md).

### Cómo se añade una herramienta

1. Proponer el plan al autor.
2. Crear `herramientas/nombre.py` con una clase que tenga `nombre`, `preparar()`, `invocar()` y `cerrar()`. El contrato
   y las claves que devuelve están en [piezas.py](motor/piezas.py); [claude_code.py](herramientas/claude_code.py) es el
   ejemplo.
3. Darla de alta en `HERRAMIENTAS`, en el mismo `piezas.py`. No hay que tocar nada más del motor.
4. **Mismas condiciones que las demás:** mismo prompt, pregunta, formato y tiempo; solo lectura; sin acceso a este
   repositorio ni a `campaigns/`.
5. Pruebas sin testbed, un run `--sin-averia` y un piloto de 3 averías antes de la campaña.

## 10. Dónde corre cada cosa

- **Todo corre en management:** el motor, la demanda, la grabación y las herramientas. Tiene permisos de escritura en los clusters y SSH a los nodos.
- **Hay dos Claude Code distintos.** El que **implementa** (esta sesión) lo ve todo. El que **se evalúa** es otro proceso, con su versión fija, en una carpeta vacía y con una lista de comandos de lectura. No puede leer este repositorio ni los datos de la avería.
- **management va justo** (7,4 GB, sin swap, CPU al 70–80 % en reposo). Con mucha demanda pierde alguna lectura de su propio servidor; el motor lo tolera durante el run.
- **Más adelante:** una máquina aparte para los agentes. Sin fecha.

## 11. Dónde estamos y qué falta

### Última campaña

**No hay ninguna en marcha.** La campaña larga (s43–s51 y s53–s57, 3 runs de cada una, solo Claude Code) acabó el
16-12-2026 a las 14:42 de Madrid. Quedan 3 runs válidos de cada avería, menos la s51, con 2: el otro se perdió por un fallo
de métricas de cloud, ajeno a la avería. Con los anteriores, la s51 tiene 4.

### Resultados

Todo lo hecho hasta ahora es **piloto**: han cambiado el prompt, la aplicación y algunas averías. Runs válidos con la
avería tal como está hoy («acierta» = da con la causa):

| Averías | Runs válidos | Qué hace Claude, en una línea |
|---|---|---|
| Sin avería | 7 | Dice que está sano (1 falsa alarma en 28 preguntas) |
| 2–6 (demanda) | 6 · 9 · 3 · 3 · 3 | La ve siempre. No mueve en la 4, no ve que no hay sitio en la 5 ni pide el dato que falta en la 6 |
| 7–9 (clients) | 5 · 4 · 5 | Culpa bien al client; propone reiniciarlo, nunca limitar la entrada |
| 10–14 (CPU) | 7 · 7 · 6 · 3 · 5 | Acierta en 10, 11 y 14. En la 12 se dispersa. De la 13 actual no hay análisis escrito |
| 15–20 (RAM) | 4 cada una | Acierta en 15, 16 y 18. En la 17 no ve la causa; la 19 y la 20 no las ve |
| 21–25 (disco) | 4 cada una; la 25, 7 | Acierta en 21, 22 y 25. En 23 y 24, dos de cada tres |
| 26–33 (versión) | 5 cada una; la 31, 6 | Acierta, menos en la 27: muchas veces no mira los clients |
| 34, 37–39 (proceso) | 3 cada una; la 38, 3 + 3 | Recrea el pod. En 38 y 39 ve el rastro |
| 40–42 (externas) | 5 cada una | Acierta |
| 43–49 (red) | 5 cada una | Acierta en 43, 44 y 47. En 45 y 46 su arreglo no quitaría la causa. Sin objetivo de latencia en el prompt vio la 48 0 de 6 veces y la 49, 3 de 6; con él, 9 de 9 las dos |
| 50–52 (nodo y monitorización) | 5 · 4 · 5 | Acierta en 50 y 51. La 52 la ve 2 de 5 veces |
| 53–57 (energía) | 3 cada una, con el prompt actual | Acierta las cinco en t300 |

Detalle por avería, fechas y runs que no se usan: [BITACORA.md](BITACORA.md#qué-ha-respondido-claude).

### Por decidir (son del autor)

| # | Qué | Datos |
|---|---|---|
| 1 | **Repeticiones** de la campaña definitiva | 30 (como P0 y P1), ~350 h de testbed; o 10, ~116 h, y más solo donde las herramientas discrepen |
| 2 | **Qué es un diagnóstico correcto** y cómo se traduce una propuesta a una acción de la lista | Sin criterio escrito. Hoy se juzga leyendo |
| 3 | **Qué herramientas más** | Propuesta: Gemini y K8sGPT (§6.2) |
| 4 | Herramientas **juntas en un run o por separado** | Juntas, Codex retrasa a Claude |
| 5 | Que **el portón compruebe los envíos** de los clients | Habría evitado perder la campaña del 15-12 |
| 6 | Que los nodos **no borren las rutas de Submariner** al reiniciarse su red | Cambio en la configuración de los 3 nodos |
| 7 | **Congelaciones de los nodos** | Vienen del servidor físico (inferencia). Decisión vigente: no tocar. Arreglarlo cambiaría las medidas con las que se calibró |
| 8 | Métricas de los clients en X_k | Hoy están en Prometheus, no en X_k. Cambia el contrato de observación |
| 9 | Retraso de las preguntas por comprobar antes la avería | Hasta 20–36 s en s5. Queda en `retraso_s` |
| 10 | Comprobar en la **base** que la avería no está activa | Hoy el motor lo da por hecho |
| 11 | Validez de **s43 run_002** | Un apagón lo dejó sin cerrar, con las 4 preguntas hechas. Propuesto como inválido |
| 12 | Cómo actualizar el **Excel** | Atrasado desde el 06-12 (§3) |
| 13 | **35 y 36** y la **fase B** | Las dos primeras esperan al modo controlado |

### Por hacer (sin decisión pendiente, con permiso)

- Probar `reglas_p1` dentro del motor: un run corto con las tres herramientas.
- Comprobar en el testbed lo que cambió después de medirlo: s16, s17 y s22 con el fondo de 100 peticiones/s (antes 120);
  s15 sobre la 0.5.0; s6 con el prompt actual; y las versiones 0.5.1, 0.5.2, 0.5.3, 0.5.5 y 0.5.6.
- Borrar también los eventos de `p0-demo` y de `default`: hoy solo se borran los de `p0-app`. En `default` quedan los reinicios
  de los nodos, y en la s51 Claude ve los de los runs anteriores.
- Dar más margen a `kube-state-metrics` en los nodos: se cuelga, se reinicia y anula runs (s31 y s51). Límite de 100m de CPU.
- Meter en el repositorio un programa que revise los comandos contra la guardia. El que se usa no está guardado aquí.
- Mover management: [../MIGRACION.md](../MIGRACION.md).
