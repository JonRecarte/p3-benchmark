# CLAUDE.md · P3 benchmark (p3-benchmark)

Contexto y decisiones del proyecto P3 a fecha 30-11-2026. Léelo entero antes de hacer nada.

---

## 1. Qué es P3

P3 es un **benchmark de mecanismos inteligentes de orquestación**. Responde a esta pregunta: ¿qué hacen hoy las IAs de operación (agentes generalistas, agentes especializados en Kubernetes y un sistema de reglas) cuando se colocan en el bloque de decisión de la arquitectura de P0 y se enfrentan a averías reales?

Lugar de P3 en la tesis:

| Proyecto | Qué es |
|---|---|
| P0 | Arquitectura de orquestación multicluster con un bloque de decisión intercambiable |
| P1 | Orquestador basado en reglas |
| P2 | Drones |
| **P3** | **Este benchmark** |
| P4 | Agente orquestador propio con un LLM pequeño, entrenado con datos medidos |
| P5 | Agente cognitivo |

**Orden general:** P3 benchmark → P4 agente con LLM pequeño → P5 agente cognitivo.

---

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

---

## 3. Documentación

- **El Excel `P3_catalogo_averias_2026-11-30.xlsx` es la única documentación de las decisiones.** Hojas actuales:
  - **Summary:** cobertura por pilar y por acción, calculada con fórmulas.
  - **Averías:** las 67 averías.
  - **Fuentes:** las 27 referencias, con enlaces.
  - **Acciones:** las 13 acciones.
- **Cada decisión nueva se añade al Excel**, en una hoja nueva si hace falta.
- **`_historico/`** contiene el plan antiguo (`PLAN_P3_BENCHMARK_ORQUESTACION_INTELIGENTE.md`, 24-11-2026) y el Word de enlaces. **No es una referencia vigente**: el plan se adelantaba a decisiones que no se habían tomado. Solo se consulta para recuperar ideas, y nunca se aplica sin aprobación.
- Este `CLAUDE.md` resume el contexto para las sesiones de Claude. Si contradice al Excel, manda el Excel.

---

## 4. Testbed

- **Clusters:** K3s de un solo nodo en management, edge, fog y cloud.
- **Plataforma:** Karmada (multicluster), Submariner y Lighthouse (red y descubrimiento entre clusters), Prometheus en management (`http://192.168.0.65:9090`), cloudprober (sondas `/health`) y Kepler (energía).
- **Kepler no sirve como señal de energía:** en la medición E01 da unos 147 W en todos los nodos.
- **Aplicación**, namespace `p0-app`:
  - `http-workload-target` en **fog**: límites 320m de CPU y 80Mi de memoria, liveness en `/health`.
  - `http-workload-client` en **edge**: 250m de CPU y 256Mi de memoria. Envía una petición cada 5 s al target (`http-workload-target.p0-app.svc.clusterset.local:8080/data`).

---

## 5. Estado del código

**En este repositorio:**

- `colector/`: obtiene el snapshot X_k (`collect_xk.py`, contrato `p3-xk/0.1`) desde Prometheus. Incluye `prometheus_data.py`, `metrics.yaml`, `config.yaml` y pruebas.
- `contracts/`:
  - `observation-contract.yaml`;
  - `action-catalog.yaml`, versión 0.1 con **11 acciones**: todavía no incluye las 2 aprobadas ni las ampliaciones del §8;
  - `decision-request.schema.json` y `decision-response.schema.json`.
- `validation/`: validador de JSON Schema (`json_schema_subset.py`, `validate_decision.py`).
- `observations/`: capturas de X_k de prueba (17-11-2026).

**Problemas conocidos de auditorías anteriores:**

- El hash de X_k incluye la versión de Python (`"python": sys.version...` en `collect_xk.py`), así que depende de la máquina.
- Una prueba falla en Python 3.10 por `fromisoformat` con 9 decimales. La versión de Python del proyecto no está declarada.
- `additional_sources` del contrato de observación figura como `NOT_COLLECTED`.

**Código de referencia, fuera de este repositorio:**

- **Motor de campañas de P0:** repositorio `controller-inteligente`, commit `f82abb9`:
  - `evaluation/run_campaign.py`, `run_experiment.py`, `salud_nodo.py` y `common.py`;
  - `evaluation/scenarios/*.py`, un módulo por avería con `inject()` y `revert()`.
- **P1:** `p1-controller-hybrid/`: colector, inyector `averia/congelar_client.py` e instrucciones del profesor.
- **No se restaura nada en esas copias de trabajo.** Se usan como referencia y se adapta su código aquí.

---

## 6. Diseño de P3 (acordado)

### 6.1 Pasos

| Paso | Qué | ¿Se ejecutan acciones? |
|---|---|---|
| 1 · Averías | Modelo de averías: hoja Averías del Excel | — |
| 2 · Modo libre | Las herramientas investigan y proponen en texto libre, sin catálogo | **No** |
| 3 · Catálogo | Catálogo de acciones definitivo, construido en parte con lo propuesto en el modo libre; guardrails, comprobación y cómo se deshace cada acción | — |
| 4 · Modo controlado | Bucle cerrado: cada herramienta decide en vivo con acciones del catálogo y nuestra arquitectura las ejecuta | **Sí** |
| P4 | Medir todas las acciones del catálogo en cada avería → datos de entrenamiento del LLM pequeño. De los pasos 2 y 4 solo se conserva lo que esas mediciones confirman como bueno. Se reservan averías y variantes que el modelo no ve al entrenar | Sí |

### 6.2 Herramientas evaluadas (8)

1. Reglas de P1 (base determinista)
2. Claude Code como agente
3. Codex como agente
4. K8sGPT
5. HolmesGPT
6. KubeIntellect
7. Kubernaut
8. Komodor (solo si hay acceso reproducible)

- **Descartadas:** Jev y la API de Claude en modo pasivo.
- **Se empieza solo con Claude Code** para montar y probar el motor. Las demás se añaden después, cada una con su adaptador, sin tocar el motor.

### 6.3 Modo libre (paso 2)

```text
1. Testbed OK  → se comprueba que está sano antes de empezar
2. Línea base  → las herramientas trabajan sobre el sistema sano (lo correcto es «no actuar»)
3. Inyectar la avería
4. +30 s       → las herramientas trabajan y entregan su propuesta
5. +2 min      → las herramientas trabajan y entregan su propuesta
6. +5 min      → las herramientas trabajan y entregan su propuesta
7. Fin del run → retirar la avería según su contrato → limpieza → comprobar que está sano
8. Siguiente run
```

- **Todas las herramientas trabajan en el mismo run** y en los mismos instantes. **No se ejecuta nada.**
- Si el piloto muestra que la carga de consultas simultáneas altera el sistema, se pasa a un run por herramienta.
- **Cada instante es una invocación nueva**, sin memoria de las anteriores. Siempre la misma pregunta neutra, sin nada que delate la avería.
- **El trabajo de una herramienta en un instante termina** cuando ocurre lo primero de esto:
  - entrega la respuesta en el formato pedido;
  - se agota el tiempo máximo (propuesta: 90 s);
  - llega al máximo de consultas (propuesta: 30).
- **Respuesta con formato fijo** (JSON con esquema fijo cuando la herramienta lo permita):
  - ¿hay un problema?;
  - diagnóstico;
  - componente afectado;
  - **comandos exactos que ejecutaría**;
  - **secuencia** («primero X, comprobar Y; si no mejora, Z»);
  - confianza;
  - qué consultó.
- **Se registra además** el tiempo, los tokens, el coste y la versión de la herramienta y del modelo.
- Las herramientas especializadas guardan su salida tal cual, y luego se normaliza a esos campos.
- **Qué mide el modo libre:**
  - detección y en qué instante;
  - falsas alarmas en la línea base;
  - calidad del diagnóstico;
  - qué haría la herramienta (alimenta el catálogo);
  - coste.
- **El modo libre no mide tiempos de solución**, porque nadie actúa.

### 6.4 Modo controlado (paso 4)

```text
1. Testbed OK
2. Línea base (referencia del sistema sano)
3. Inyectar la avería
4. La herramienta investiga y propone una acción del catálogo
5. Nuestra arquitectura la ejecuta (arbitraje + guardrails + ejecutor)
6. La avería sigue activa según su contrato. Solo se arregla si la acción la arregla
7. Se mide: ¿se recupera?, ¿cuánto tarda?, ¿qué coste tiene?
8. Fin: cuando se recupera y se mantiene estable, o cuando vence el tiempo máximo de seguridad
   (entonces cuenta como «no solucionado») → retirar lo que quede → limpieza → sano
```

- **Una herramienta por run.** Dentro de cada campaña se intercalan las herramientas, como B0 y B1 en P0, para que la deriva del testbed no sesgue la comparación.
- **Qué se mide:**
  - si soluciona la avería;
  - tiempos: detectar, decidir, recuperar;
  - acciones ejecutadas;
  - coste: servicio perdido, CPU, RAM, disco, energía;
  - daño causado.
- **Pendiente (se decidirá al llegar):**
  - cada cuánto vuelve a decidir la herramienta;
  - el máximo de acciones por run;
  - el tiempo máximo de seguridad;
  - el criterio de «solucionado» (por ejemplo, QoS ≥ 99 % estable durante 3 min);
  - las repeticiones.

---

## 7. Averías

Hoja **Averías** del Excel. Son **67 averías con ID único**: **58 en la fase A** (IDs 1–58) y 9 en la fase B (IDs 59–67).

- **Fase A:** se inyectan con el client y el target actuales, modificados, más inyectores externos.
- **Fase B:** necesita componentes nuevos: cola de mensajes, base de datos o una cadena de más servicios.

**Pilares que deben cubrir:** QoS, CPU, RAM, disco, latencia y energía.

**Columnas de la hoja Averías:**

| Columna | Contenido |
|---|---|
| Grupo | Familia de la avería |
| Pilar | Qué pilar afecta |
| Acción que la arregla | **Hipótesis.** Lo real se mide en el paso 4 y en P4 |
| Fuentes | Estudios que respaldan que ocurre en la realidad |
| Fuerza de la evidencia | Solidez de ese respaldo |
| Requisitos y notas | Lo que necesita el testbed |

**Averías transitorias** (3, 38, 41, 44, 58): se inyectan con varias duraciones, no con un valor fijo. Los umbrales de referencia son el tiempo de reinicio del target y los 300 s que Kubernetes espera antes de expulsar los pods de un nodo caído.

**Cambios en el testbed que exige la fase A:**

- Target con modos de fallo que se activan a voluntad: caída al arrancar, errores, fallo gris, fuga de memoria, bucle de CPU, bloqueo de workers, escritura descontrolada en disco.
- Target con E/S de disco por petición, parametrizable.
- Versiones sana y defectuosa registradas con hash.
- Client con demanda controlable, reintentos configurables y un punto de control de entrada (para `LIMIT_INGRESS`).
- Segundo client.
- Batch configurable en CPU, RAM, E/S de disco y tráfico entre sitios, con nombres realistas.
- TLS entre client y target.
- Servicio externo simple, fuera del ámbito del orquestador.
- Volumen propio de la aplicación. **Nunca el disco que aloja Prometheus.**
- Señal de energía por definir: tabla declarada de coste por sitio, o estimación a partir de la CPU.

---

## 8. Acciones

Hoja **Acciones** del Excel. **Lista cerrada de 13 acciones**, que sigue siendo **provisional** hasta el paso 3:

`NO_ACTION`, `WAIT_NATIVE`, `REQUEST_OBSERVATION`, `ABSTAIN`, `ALERT_ONLY`, `RESTART_WORKLOAD`, `SET_POD_LIMITS`, `SCALE_REPLICAS`, `MOVE_WORKLOAD`, `ROLLBACK_PLACEMENT`, `ROLLBACK_RELEASE`, `LIMIT_INGRESS`, `ISOLATE_WORKLOAD`.

- **Acciones aprobadas el 30-11:** `ROLLBACK_RELEASE` y `LIMIT_INGRESS`. Faltan en `contracts/`.
- **Ampliaciones aprobadas:**
  - `SCALE_REPLICAS` también reduce réplicas;
  - `SET_POD_LIMITS` incluye el almacenamiento temporal.
- **`ISOLATE_WORKLOAD`** se aplica al workload culpable no crítico. Nunca al target.
- **Detalle pendiente (paso 3):** parámetros, sobre qué workloads se puede actuar, acciones combinadas y secuencias.
- **Guardrails, comprobación y deshacer** (forma de trabajar de la arquitectura) se definen antes del paso 4.

---

## 9. Motor de campañas (modo libre)

Se basa en el motor de P0 (`run_campaign.py`, ver §5).

```text
run_campaign <ID_avería> --reps X
```

**Estructura:**

- **Una campaña** = una avería inyectada X veces.
- **Un run** = una inyección, con las herramientas trabajando en los instantes del §6.3.
- **X_k cada 10 s** desde Prometheus, con el colector actual, durante todo el run. También los datos adicionales (eventos, logs).

**Protecciones heredadas de P0:**

- Comprobación previa de salud de los nodos: CPU, swap, QoS de base.
- Esperar a que el testbed esté sano de forma sostenida: 3 min, como en P0.
- Si hay 3 runs abortados seguidos, la campaña se detiene.
- Si no se puede garantizar que la avería se retiró, se para todo y no se lanza nada más hasta revisarlo.
- Diario de la campaña y resumen con una fila por run.
- Ejecución en segundo plano en management.

**Un módulo por avería** (como `scenarios/*.py` de P0), con interfaz común:

| Elemento | Qué es |
|---|---|
| ID | El del Excel |
| Dónde actúa | Cluster, namespace y workload |
| `inject()` | Inyecta la avería |
| `verificar_activa()` | Comprueba que la avería está presente (nuevo respecto a P0) |
| `revert()` | Retira la avería |
| `verificar_retirada()` | Comprueba que se ha retirado |
| Tiempo máximo de seguridad | Corte de emergencia |
| Parámetros | Intensidad y, en las transitorias, duración |

**Un adaptador por herramienta.** Lanza la herramienta en un instante con la pregunta neutra, el tiempo máximo, solo lectura y aislamiento, y devuelve la respuesta con el formato común.

**Qué se guarda por run:**

```text
campaña_<ID>/
  run_<n>/
    xk/            → X_k cada 10 s
    herramientas/  → respuesta de cada herramienta en cada instante
    diario.log
  _averia/         → datos de la avería; APARTE y fuera del alcance de las herramientas
  resumen.csv      → una fila por run
```

En el modo libre no hace falta intercalar herramientas, porque todas están en el mismo run.

---

## 10. Dónde corre cada cosa

- **Todo el proyecto se trabaja en management**, en la carpeta `p3-benchmark` (clon de este repositorio de GitHub), como en P0.
- **Motor, inyectores y grabación de X_k:** management. Tienen escritura en los clusters y SSH a los nodos.
- **Hay dos Claude Code distintos en management:**
  1. **El que implementa**, es decir, esta sesión. Tiene acceso a todo.
  2. **El que se evalúa como herramienta.** Debe ejecutarse con otro usuario o en un contenedor, con un kubeconfig de **solo lectura** y acceso de lectura a Prometheus, **sin poder leer** este repositorio, los datos de la avería ni los logs de la campaña. Se lanza en modo no interactivo (`claude -p`), con una invocación nueva en cada instante. **El aislamiento se monta desde el principio.**
- **Más adelante:** una VM aparte para los agentes (Claude Code, Codex, K8sGPT, HolmesGPT, KubeIntellect), para no cargar management ni compartir ficheros con el motor. Kubernaut y Komodor corren dentro de los clusters, en solo lectura. Las reglas de P1 corren junto al motor.

---

## 11. Pendiente

| # | Qué | Estado |
|---|---|---|
| 1 | Repeticiones por avería | **Por decidir:** 30 (como P0 y P1) o 10, ampliando hasta 30 donde las herramientas discrepen. Con 30, el modo libre son ~350 h de testbed; con 10, ~116 h |
| 2 | Detalle de los 58 módulos de avería: mecanismo, intensidad, duración, cómo se verifica que está activa y cómo se retira | **Por decidir quién lo propone** |
| 3 | Pregunta neutra (texto exacto) | Por decidir |
| 4 | Tiempo máximo (90 s) y máximo de consultas (30) por instante | Propuesto |
| 5 | Modelo de cada herramienta: el suyo o el mismo para todas | Por decidir |
| 6 | Acceso a Komodor | Por decidir |
| 7 | Límites de uso de las suscripciones de Claude Code y Codex frente al volumen de llamadas | Por calcular |
| 8 | Criterio de «solucionado», QoS mínima y prioridades (para el modo controlado) | Más adelante |

**Siguiente paso recomendado:** un **piloto pequeño** (3 o 4 averías de tipos distintos, 2 o 3 repeticiones, solo con Claude Code). Sirve para comprobar que el motor inyecta, que la herramienta responde en los instantes, que se guarda todo y que el testbed vuelve a estar sano. Después se lanzan las campañas completas.
