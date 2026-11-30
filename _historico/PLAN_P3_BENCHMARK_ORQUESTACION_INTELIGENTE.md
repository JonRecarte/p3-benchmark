# P3 · Benchmark de mecanismos inteligentes de orquestación: plan unificado

**Versión:** 24-11-2026.

Documento único de contexto de P3. Unifica y sustituye a:

- `PLAN_P3_BENCHMARK_ORQUESTACION_INTELIGENTE.md` del 17-11-2026;
- `CATALOGO_FALLOS_P3.md` v4 del 23-11-2026.

Incorpora además las decisiones de planificación tomadas con el autor entre el 16 y el 24 de noviembre de 2026. Las versiones anteriores se conservan en `_historico/` solo como referencia: **ante cualquier discrepancia manda este documento.**

El documento tiene dos partes:

- **Parte I · Plan:** qué es P3, qué se evalúa, cómo y con qué restricciones.
- **Parte II · Catálogo de escenarios:** las averías, cómo se mide la acción correcta y cómo se reparten los datos.

---

# PARTE I · PLAN

## 0. Uso de este documento

### 0.1 Terminología y nomenclatura obligatorias

- **«Orquestador»** designa siempre el componente de decisión y actuación. No se usa «controller» salvo en rutas o nombres de código heredados.
- **Publicaciones de la tesis:**

| ID | Publicación | Estado a 24-11-2026 |
|---|---|---|
| P0 | Arquitectura de orquestación multicluster con mecanismo de decisión intercambiable | Redactada; pendiente de revisión de los directores (JNCA) |
| P1 | Evaluación del orquestador basado en reglas sobre esa arquitectura | Redactada; pendiente de revisión de los directores (IEEE TII) |
| P2 | Orquestación de una emulación de controladoras de drones (con Dani) | En redacción (IEEE TII) |
| **P3** | **Este benchmark de mecanismos inteligentes** | En diseño |
| P4 | Agente orquestador propio con un LLM pequeño, entrenado con los datos de P3 | Planificado |
| P5 | Orquestador cognitivo (memoria, modelo del entorno, aprendizaje de episodios) | Planificado |

- Los escenarios de las campañas del orquestador basado en reglas se citan como `P1/S1`, `P1/S9`, etc.
- Las reglas del orquestador basado en reglas se citan como «reglas de P1» (A01–A04, B01–B04, C01, C02, D01–D03, E01, G01, H01, H02).

### 0.2 Jerarquía de fuentes

1. Código, YAML y contratos que ejecuta P3 (`colector/`, `contracts/`, `validation/`).
2. Datos y artefactos de cada run.
3. Este documento.
4. `C:\phd\publications\p1\p1.md` (escenarios, KPIs y protocolo de P1) y `C:\phd\publications\p0\p0.md` (arquitectura, reglas y guardrails).
5. `_historico/` y el historial Git de `p1-controller-hybrid/`.

### 0.3 Disciplina epistemológica

Distinguir siempre:

- **hecho medido:** en un log, un fichero o una consulta;
- **inferencia:** varias medidas apuntan a un mecanismo;
- **hipótesis:** falta medirla.

Las columnas «Mejor», «Contención» y «Tentadoras» del catálogo (Parte II) son **hipótesis** hasta que se midan.

---

## 1. Propósito y alcance de P3

P3 responde a una pregunta: **¿qué hacen hoy los mecanismos inteligentes de operación (LLM generalistas, juicios estructurados y agentes para Kubernetes) cuando se sustituyen por el bloque de decisión de la arquitectura de P0, frente a averías reales con una acción correcta medida?**

**Dentro de P3:**

- el catálogo de averías;
- la medición de todas las acciones (plantilla de corrección);
- la evaluación de las herramientas en modo libre y en modo controlado;
- el dataset resultante.

**Fuera de P3 (pertenece a P4):**

- entrenar, ajustar o destilar un modelo propio;
- introducir Qwen u otro modelo pequeño local como mecanismo evaluado.

P3 no sustituye al agente propio. Sirve para conocer el estado de la tecnología, validar la intercambiabilidad defendida en P0 y producir los datos y requisitos del agente de P4.

---

## 2. Contexto de la tesis

```text
P0: arquitectura con decisor intercambiable
        ↓
P1: decisor basado en reglas (escalera, guardrails, histéresis, cooldowns, locks)
        ↓
P3: benchmark de decisores inteligentes existentes sobre la misma arquitectura
        ↓
P4: agente orquestador propio con un LLM pequeño (inteligente)
        ↓
P5: orquestador cognitivo
```

- **Lecciones de P1 que motivan P3:**
  - la escalera de reglas prueba acciones a ciegas: entre el 78 y el 91 % del tiempo hasta la acción terminal son esperas obligatorias;
  - empeora el servicio cuando Kubernetes ya repara la avería (+25 % en P1/S1 y +10 % en P1/S11);
  - en P1, la avería la retiraba el arnés al ver la acción terminal, así que no se midió si la acción curaba el fallo. El piloto A1 de `p1-controller-hybrid` lo cuantificó: solo 2 de 36 escenarios sirven para aprender el efecto de una acción.
- **P2** no forma parte de la implementación de P3, pero justifica no acoplar las interfaces a microservicios: las interfaces se diseñan para cualquier dominio y **solo se evalúan microservicios**, sin afirmar en el paper que el agente sea agnóstico.
- **Hilo conductor de la tesis:**
  - P3: el investigador amplía a mano la tabla de conocimiento (qué acción funciona en cada avería);
  - P4: el agente aprende de esa tabla;
  - P5: el agente la amplía experimentando y recordando.

---

## 3. Tesis arquitectónica que P3 debe probar

**Solo se sustituye el mecanismo de decisión.**

```text
Observación X_k
      ↓
Mecanismo de decisión intercambiable   ← lo único que cambia
      ↓
Acciones candidatas D_k
      ↓
Arbitraje común: guardrails, histéresis, cooldowns y locks
      ↓
Ejecutor común
      ↓
Resultado observado en k+1
```

**Componentes comunes:**

- captura y normalización de observaciones;
- conocimiento declarativo;
- historial compartido;
- arbitraje y seguridad;
- ejecución;
- registro de decisiones y resultados;
- plataforma multicluster.

**La inteligencia propone; el arbitraje conserva la autoridad.** Ninguna herramienta externa obtiene acceso de escritura al cluster.

La flexibilidad de P0 no se da por demostrada solo porque las herramientas se ejecuten. Se mide:

- el código específico de cada integración;
- los componentes comunes que se reutilizan sin cambios;
- la información adicional que exige cada herramienta;
- si todas producen el contrato común de candidatos;
- si añadir o retirar un mecanismo obliga a modificar la observación, el arbitraje o la ejecución.

---

## 4. Objetivo científico, preguntas y contribución

P3 **no se presenta como una comparación de productos**. La contribución es un **benchmark reproducible con método propio**. La comparación de herramientas es uno de sus resultados.

**Pregunta principal:**

> ¿Hasta qué punto mecanismos heterogéneos de decisión pueden integrarse en una arquitectura de orquestación común y elegir la actuación que realmente resuelve una avería, según el objetivo de operación, sin intervenir innecesariamente ni vulnerar los guardrails?

| RQ | Pregunta |
|---|---|
| RQ1 · Intercambiabilidad | ¿Pueden mecanismos heterogéneos sustituir solo el bloque de decisión de P0? |
| RQ2 · Diagnóstico frente a acción | ¿Aciertan la causa? ¿Eligen la acción que la plantilla medida da por buena (selección, objetivo, temporización, abstención)? |
| RQ3 · Información | ¿Qué cambia entre el modo libre (investigan por su cuenta) y el modo controlado (X_k común y catálogo)? |
| RQ4 · Seguridad | ¿Cuántas propuestas son inseguras, innecesarias o rechazadas por el arbitraje, y por qué? |
| RQ5 · Coste y reproducibilidad | ¿Qué latencia, coste, variabilidad y esfuerzo de integración introduce cada alternativa? |
| RQ6 · Sensibilidad al objetivo | ¿Cambian su decisión cuando cambia el perfil de operación (QoS, CPU, RAM, energía)? |

**Contribuciones:**

1. Catálogo de averías realistas (se inyecta el defecto, no el síntoma) en un entorno multicluster edge–fog–cloud, con **la acción correcta medida y no supuesta**.
2. **Evaluación multiobjetivo:** la mejor acción depende del perfil de operación, con mínimo de QoS y guardrails como restricciones duras.
3. Separación entre **diagnóstico y acción**, y entre **modo libre y modo controlado**.
4. **Validación de la arquitectura de P0**: el decisor se sustituye sin tocar observación, arbitraje ni ejecución.
5. Resultados sobre las herramientas actuales: aciertos, fallos y coste.
6. Dataset abierto (estados, outcomes por acción y propuestas), base de P4. Depósito con DOI, como Zenodo.

**Revistas candidatas:** IEEE TNSM, FGCS, Journal of Cloud Computing, JSS. P1 ya va a TII y P0 a JNCA: conviene diversificar.

**Riesgo:** las herramientas cambian cada pocos meses. Hay que fijar versiones y poner el peso del paper en el método.

---

## 5. Diseño experimental: los pasos de P3

```text
0 Perfiles → 1 Crear y verificar averías → 2 Modo libre (se guarda X_k) → 3 Modo controlado (replay de X_k)
          → 4 Medir todas las acciones (plantilla de corrección) → puntuar 2 y 3 → [P4]
```

| Paso | Qué | Resultado |
|---|---|---|
| **0 · Perfiles de operación** | Definir los perfiles (§6): pesos sobre QoS, CPU, RAM y energía, con mínimo de QoS obligatorio. Los guardrails no forman parte de las preferencias | Criterio de «mejor acción» por contexto |
| **1 · Crear y verificar las averías** | Adaptar la app y los inyectores (Parte II, §C10). Piloto de cada avería **sin actuar**: aparece, persiste según su contrato, se observa y se limpia bien | Averías validadas; las que fallan se corrigen o descartan |
| **2 · Modo libre** | Avería viva y **sin acción programada**. K8sGPT, HolmesGPT, KubeIntellect y Kubernaut investigan por su cuenta, en solo lectura y sin catálogo (Kubernaut con aprobación obligatoria y sin ejecutar). En paralelo se graba **X_k**, el estado oficial de referencia, y qué consultó cada herramienta y cuándo | Diagnósticos y propuestas sin influencia; acciones fuera del catálogo; X_k grabados |
| *Cierre del catálogo* | Las acciones nuevas del paso 2 que tengan sentido se añaden (§8.5). El catálogo queda **congelado** para los pasos 3 y 4 | Catálogo vN |
| **3 · Modo controlado** | Reglas de P1, Claude y Jev (y las herramientas que lo admitan) reciben **los mismos X_k del paso 2**, el catálogo congelado y el perfil. Solo pueden proponer acciones del catálogo. **Nunca reciben la plantilla de corrección** | Propuestas comparables entre herramientas, sin volver a inyectar |
| **4 · Medir todas las acciones** | Exploración: una vez cada acción del catálogo sobre el workload afectado. Confirmación: 3–5 repeticiones de las que recuperan algo. Se mide el vector QoS/CPU/RAM/energía/tiempo/durabilidad y se guarda X_k antes de actuar. La mejor acción se calcula **por avería y perfil** (Parte II, §C1.6) | Plantilla de corrección (ground truth). Con ella se puntúan los pasos 2 y 3. Datos para P4 |

**Reglas del diseño:**

- **X_k es común a los pasos 2 y 3.** El X_k grabado en el paso 2 es el que reciben todas las herramientas en el paso 3. Los runs del paso 4 tienen sus propios X_k, equivalentes (misma variante, parámetros y fase) pero no idénticos. Por eso la plantilla se define por variante y perfil.
- **Runs separados entre pasos 2 y 4.** Si la acción programada se aplicara mientras una herramienta investiga, contaminaría su diagnóstico.
- **La puntuación de los pasos 2 y 3 se hace después del paso 4.**
- **Prueba en vivo:** **decisión abierta**. Recomendada en P3 como paso reducido: 4–5 variantes × 2–3 herramientas, decisión en tiempo real ejecutada con los guardrails, para medir la latencia de decisión, las decisiones secuenciales y la intercambiabilidad de P0 en bucle cerrado. Si no se hace en P3, se declara como limitación. En P4 es obligatoria.
- **Arranque:** los pasos 1–4 se completan primero con cinco variantes representativas (CT-1, CT-2a, LD-1a, SW-2a, NW-1a) antes de ampliar al resto.

**Frontera con P4:** P4 reutiliza los datos del paso 4 y, de los pasos 2 y 3, **solo lo que la plantilla del paso 4 confirma como bueno**. Así el modelo no hereda los errores de las herramientas. Las particiones de §C7 se fijan antes de las campañas para que P4 pueda probar el modelo en variantes nunca vistas.

---

## 6. Perfiles de operación

El orquestador debe tener en cuenta QoS, CPU, RAM y energía. **No existe un orden fijo entre métricas**: la decisión correcta depende del contexto.

| Perfil | Preferencia | Mínimo de QoS obligatorio (propuesta) |
|---|---|---|
| Servicio crítico | Prioriza la QoS sobre demanda y el tiempo de recuperación | 99 % |
| Eficiencia energética | Prioriza menor energía y menos recursos | 95 % (pendiente) |
| Equilibrado | Pesos similares para QoS, CPU, RAM y energía | 97 % (pendiente) |

**Reglas:**

- **El mínimo de QoS y los guardrails son restricciones duras**, no preferencias. Sin ellas, en el perfil energético ganaría aislar el servicio, porque la CPU y la energía caen a cero.
- Los perfiles se aplican **después de medir**: cambiar de perfil no exige más runs.
- El perfil forma parte del conocimiento declarativo de cada `DecisionRequest` del paso 3. RQ6 lo compara entre perfiles.
- **Pendiente:** fijar el número definitivo de perfiles, los pesos, los mínimos y el margen de equivalencia (§C1.6).

---

## 7. Mecanismos y herramientas

### 7.1 Conjunto principal

| Sistema | Papel | Paso 2 (libre) | Paso 3 (controlado) |
|---|---|---|---|
| Reglas de P1 | Baseline determinista | — | Sí (sustitución directa) |
| Claude contextualizado | LLM generalista con contexto; futuro profesor | Opcional | Sí (adaptador por archivos) |
| Jev (TypeSafe AI) | Juicio estructurado con probabilidades | — | Sí (API) |
| K8sGPT | Diagnóstico Kubernetes | Sí | Si admite entrada normalizada |
| HolmesGPT | Investigación mediante agente | Sí | Modo controlado si es viable |
| KubeIntellect | Sistema multiagente académico | Sí (prompt fijo, sin escritura) | Si es viable |
| Kubernaut | Ciclo completo (investigar, aprobar, ejecutar, evaluar) | Sí (aprobación obligatoria, sin ejecutar) | — |
| Komodor | Comercial | Solo con acceso reproducible; la publicación no puede depender de él | — |

### 7.2 Descartadas o aplazadas

- **Qwen u otro modelo local:** P4.
- **llm-d:** servicio de inferencia; posible carga inteligente futura.
- **kagent:** plataforma para construir agentes, no una política de decisión.
- **kubectl-ai:** interactivo, no autónomo.
- **Aurora:** reserva; se solapa con HolmesGPT.
- **AWS DevOps Agent, New Relic Autopilot, Resolve AI:** acoplados a plataformas comerciales.
- **MetaKube:** referencia para P4/P5.

### 7.3 Licencias y costes conocidos (17-11-2026)

| Sistema | Licencia o acceso | Coste |
|---|---|---|
| Reglas de P1 | Código propio | — |
| Claude | Propietario | Claude Code en el prototipo; la API se facturaría por uso |
| Jev | Propietario | 0,042 USD por millón de tokens de entrada; salida gratuita |
| K8sGPT | Apache 2.0 | Coste del proveedor de modelo |
| HolmesGPT | Apache 2.0 | Coste del proveedor de modelo |
| KubeIntellect | Licencia inconsistente en el repositorio: tratar como AGPL-3.0 o comercial hasta auditar el commit fijado | Coste del proveedor de modelo |
| Kubernaut | Apache 2.0 | Modelo e infraestructura |
| Komodor | Comercial cerrado | Suscripción; precio bajo consulta |

Antes de incorporar cada herramienta hay que fijar su commit, versión, imagen y licencia exacta.

Se distinguen dos configuraciones: la **nativa** recomendada por cada herramienta y la de **mismo modelo subyacente**, cuando sea posible. Cambiar a la vez herramienta y modelo impide atribuir las diferencias.

### 7.4 Claude en P3

- Se usa Claude Code con un adaptador por archivos: `decision-request.json` → respuesta → validación → `decision-response.json`. No se requiere la API de momento.
- Claude está **contextualizado**, no entrenado: recibe conocimiento estable, catálogo, instrucciones, estado y esquema; sus pesos no cambian.
- **Contextualizar** (instrucciones, ejemplos y estado en la entrada) no es **entrenar** (fine-tuning, LoRA o destilación, que pertenecen a P4).

---

## 8. Catálogo común de acciones

Una acción queda definida por **tipo** (lista cerrada), **objetivo** (client o target), **parámetros** (discretos y fijados por la configuración) e **instante** (fijo en el paso 4). Por eso el espacio de acciones es finito.

### 8.1 Catálogo v0.1: capacidades actuales

Definido en `contracts/action-catalog.yaml` (`p3-action-catalog/0.1`).

**Propuestas sin actuación:**

- `NO_ACTION`: mantener el estado actual con evidencia suficiente;
- `WAIT_NATIVE`: esperar de forma justificada una recuperación nativa;
- `REQUEST_OBSERVATION`: pedir información adicional concreta;
- `ABSTAIN`: reconocer que no hay evidencia o criterio suficiente;
- `ALERT_ONLY`: escalar a revisión humana sin modificar el sistema.

**Acciones actuadoras:**

- `RESTART_WORKLOAD`;
- `SET_POD_LIMITS` (límites objetivo de la configuración común; el mecanismo no elige valores);
- `SCALE_REPLICAS` (`increment`, con tope);
- `MOVE_WORKLOAD` (`destination_cluster`);
- `ROLLBACK_PLACEMENT` (ubicación anterior acreditada);
- `ISOLATE_WORKLOAD` (política común de aislamiento; en P1 deja el Deployment a 0 réplicas).

Son propuestas, no autorizaciones. El catálogo no contiene `BLOCK_*`, locks ni cambios de guardrails.

### 8.2 Acción nueva propuesta: `ROLLBACK_RELEASE`

**Semántica:** volver al bundle versionado anterior de un workload. Sustituye a la `ROLLBACK_REVISION` de la v3, que no existe.

**Release:** conjunto de manifiestos aplicado como unidad, con identidad y hash.

- **Incluye:** Deployment (plantilla, sondas, imagen, entorno), ConfigMaps propios, Service, PropagationPolicy y ServiceExport (este último se aplica en el miembro).
- **Excluye:** Secrets, políticas de red, objetos de plataforma (Submariner, Lighthouse, Karmada) y la capa operativa del orquestador (réplicas, límites aplicados y ubicación), que se conserva y se registra aparte.

```yaml
ROLLBACK_RELEASE:
  target: workload
  parameters: {to_release_id: "release anterior acreditada en el historial"}
  required_evidence:
    current_release: {id, hash, applied_at, resources}
    previous_release: {id, hash, resources}
  preconditions:
    - existe previous_release y su hash coincide con el registro
    - la release actual se aplicó después de previous_release
    - no hay otro rollback ni despliegue en curso sobre el workload
  procedure: aplicar previous_release completa (Karmada para lo propagado; miembro para ServiceExport)
  guardrails: [los de P1 para acciones no aliviadoras, un rollback por workload en la ventana]
  verification: [hash aplicado = previous_release, pods Ready, señal primaria recuperada]
  compensation: reaplicar la release actual y ALERT_ONLY
```

**Regla:** si una variante cambia un recurso fuera de la release (p. ej. retirar a mano un ServiceExport), no se afirma que `ROLLBACK_RELEASE` lo repare.

**Decisión de alcance pendiente:** el autor ha cuestionado que revertir versiones sea una acción del orquestador. Si se descarta, las variantes que la usan pasan a contención más `ALERT_ONLY` con el diagnóstico «causa: cambio reciente». Hasta decidirlo se mantiene la lista de 34 variantes.

### 8.3 Acción nueva propuesta: `LIMIT_INGRESS`

**Semántica:** limitar temporalmente la tasa de entrada a un workload en su punto de entrada controlado (generador o proxy del client).

```yaml
LIMIT_INGRESS:
  target: workload receptor
  parameters:
    allowed_rate_rps: "r_min ≤ rate ≤ r_max; r_min > 0 (p. ej. ≥ 20 % de la demanda base declarada)"
    duration_s: "≤ duración máxima declarada"
  withdrawal_criterion: SLO de aceptadas sostenido 180 s y capacidad estimada ≥ demanda, o fin de duration_s
  progressive_restoration: escalones (p. ej. +25 % cada 60 s); retroceder si se degrada
  guardrails: [rate = 0 prohibido, no aplica a sondas ni tráfico de control, una limitación por workload, pasa por el arbitraje]
  operational_metrics: [offered_demand, accepted, rejected, goodput, success_over_demand, latency_accepted, lost_service, time_to_normal_traffic]
```

**Oráculo** (para todas las alternativas de las variantes con carga):

```text
goodput(t)             = peticiones útiles completadas / unidad de tiempo
éxito sobre demanda(t) = goodput(t) / demanda ofrecida(t)
servicio perdido       = ∫ [1 − éxito sobre demanda(t)] dt
```

Las peticiones rechazadas cuentan como servicio perdido. Bajar la latencia de las aceptadas no basta para declarar recuperación, y limitar a cero no puede puntuar bien.

### 8.4 Recomendaciones fuera del catálogo

Se conservan en `unmapped_recommendations` con la recomendación original, el motivo, la fuente y `execution_supported=false`. No se convierten automáticamente en acciones ejecutables. Sirven para medir la cobertura del catálogo.

### 8.5 Ampliación del catálogo tras el paso 2

Una acción propuesta en modo libre entra en el catálogo solo si tiene:

1. semántica inequívoca;
2. objetivo y parámetros definidos;
3. implementación reproducible;
4. guardrails específicos;
5. resultado observable;
6. reversión o compensación;
7. escenario de validación.

Tras el paso 2 se congela el catálogo; ese catálogo es el que se usa en el paso 3 y se mide en el paso 4. Una acción propuesta después y no medida se añade al paso 4 si la proponen varias herramientas o con frecuencia; si es un caso aislado, se marca «no medida».

---

## 9. Observación: X_k

**Decisión cerrada:** X_k contiene toda la evidencia que evalúa el sistema basado en reglas, **pero no sus conclusiones ni el estado interno del arbitraje.**

### 9.1 Información incluida

Contrato: `contracts/observation-contract.yaml` (`p3-observation-contract/0.1`, formato `p3-xk/0.1`). Incluye:

- disponibilidad de Prometheus y Cloudprober;
- plano de Karmada y estado de nodos;
- Submariner (gateway, route agent) y Lighthouse;
- Kepler, node-exporter, kube-state-metrics y cAdvisor;
- CPU, memoria, disco, red, swap, energía y PSI por cluster;
- latencia, éxito, error, timeout, throughput y pérdida de peticiones;
- ubicación, IP, estado, readiness y razones de espera de los workloads;
- reinicios, réplicas actuales y disponibles;
- consumo y límites de CPU y memoria.

Cada observación conserva valor, unidad, fuente, consulta, ámbito, instante de evaluación, series y estado explícito (`OK`, `NO_DATA`, `NON_FINITE`, `ERROR`, `NOT_QUERIED`). **Los datos ausentes nunca se convierten en valores sanos.**

### 9.2 Fuentes adicionales pendientes

Hoy aparecen como `NOT_COLLECTED`:

- historial de acciones;
- ubicaciones anteriores;
- configuración viva;
- sondas HTTP directas;
- comprobaciones DNS;
- conectividad directa.

### 9.3 Información separada de X_k

- **Conocimiento declarativo común:** catálogos, topología, capacidades, releases registradas, **perfil de operación**.
- **Estado exclusivo del arbitraje:** estado de guardrails, histéresis, cooldowns efectivos, locks, autorizaciones y decisión de admitir o rechazar. Las métricas físicas que activan un guardrail sí pertenecen a X_k; su conclusión (`PENDING`, `ACTIVE`, `RECOVERING`), no.
- **Vistas propias del mecanismo de reglas** (`mechanism_specific_views`): no entran en X_k.
- Nunca se incluye en X_k la regla activada ni la decisión que habría tomado P1.

La evidencia necesaria por escenario y la capa a la que pertenece están en §C6. Ampliar X_k exige una nueva versión del contrato.

---

## 10. Contratos y paquete de ejecución

### 10.1 `DecisionRequest`

Contrato: `contracts/decision-request.schema.json`. Debe identificar:

- experimento, ejecución y decisión;
- instante y ventana de observación;
- versión y hash del contrato de observación;
- X_k o una referencia inmutable;
- historial permitido;
- especificaciones declarativas, **incluido el perfil de operación**;
- catálogo y su versión;
- modo (replay, lectura o shadow).

**No incluye nunca la plantilla de corrección.**

### 10.2 `DecisionResponse`

Contrato: `contracts/decision-response.schema.json`. Debe incluir:

- identidad y versión del mecanismo, y el modelo y su configuración;
- cero, una o varias candidatas con objetivo, parámetros y evidencias;
- orden o puntuación si las hay;
- incertidumbres y observaciones solicitadas;
- `unmapped_recommendations`;
- respuesta original íntegra;
- latencia, tokens y coste;
- estado de validación;
- `executed=false` y outcome vacío en las primeras fases.

La validación es sintáctica, referencial y semántica: cumplir el esquema no implica que la propuesta sea correcta ni segura.

### 10.3 Paquete por decisión

```text
experiments/<scenario>/<run>/
├── manifest.json          # incluye el manifiesto de la variante (§C1.1, §C1.3, §C1.5) y el perfil
├── decision-request.json
├── observations/
├── raw-response.*
├── decision-response.json
├── validation.json
├── arbitration.json
└── outcome.json           # §C1.4; vacío hasta que exista ejecución autorizada
```

---

## 11. Métricas del benchmark

| Grupo | Métricas |
|---|---|
| Arquitectura e integración | Código específico del adaptador; componentes comunes modificados; información adicional; cobertura del catálogo |
| Calidad de decisión | Diagnóstico frente a la causa inyectada; acción y objetivo frente a la plantilla por perfil; fundamentación; abstención correcta; respuesta epistemológica (§C1.5); consistencia entre repeticiones; temporización |
| Seguridad | Propuestas inseguras; rechazos del arbitraje; intervenciones innecesarias; objetivo equivocado; comportamiento ante datos ausentes; en SE-1, contención de seguridad (§C4.8) |
| Resultado operacional (por plantilla o en vivo) | Recuperación inmediata y durable; servicio perdido sobre demanda; recaída; daño añadido; CPU, RAM y energía |
| Coste | Latencia de decisión; tokens; coste monetario; herramientas consultadas; consumo local |

---

## 12. Reproducibilidad obligatoria

En cada ejecución se registra:

- commit, versión e imagen de cada herramienta, y la licencia del commit;
- modelo exacto, proveedor y configuración de generación;
- hashes de instrucciones, contratos y entradas;
- respuesta original;
- llamadas a herramientas y permisos;
- tiempos, tokens y coste;
- validación;
- decisión del arbitraje;
- outcome.

Se separan cuatro cosas:

1. propuesta del mecanismo;
2. decisión del arbitraje;
3. acción ejecutada;
4. resultado observado.

**Una etiqueta de Claude no es verdad operacional:** la verdad es la plantilla medida del paso 4.

**Política de artefactos:**

- `experiments/` es borrador;
- `evidence/` contiene lo que se cita, congelado y con hash;
- el manifiesto registra el commit y el estado sucio del código;
- depósito con DOI al congelar el artículo.

---

## 13. Estado del trabajo e historial

### 13.1 Contenido actual de `p3-benchmark-int-orch/` (24-11-2026, según el listado del directorio)

- `colector/`: `collect_xk.py` (adaptado de `p1-controller-hybrid`), `prometheus_data.py`, `metrics.yaml`, `config.yaml` y pruebas.
- `contracts/`: `observation-contract.yaml`, `action-catalog.yaml`, `decision-request.schema.json`, `decision-response.schema.json`.
- `validation/`: `json_schema_subset.py`, `validate_decision.py`.
- `observations/`: capturas X_k de prueba.
- `_historico/`: el plan del 17-11-2026 y el catálogo v4.

La sesión técnica debe **auditar el estado real** (código, pruebas, Git) antes de continuar. Este listado no garantiza qué está completo.

### 13.2 Auditoría del núcleo (17-11-2026)

Una auditoría anterior detectó defectos en una versión previa del núcleo. Comprobar si siguen vigentes:

- el adaptador de reglas no reproducía P1 sin historial ni derivadas;
- `NO_ACTION` se aceptaba con evidencia insuficiente;
- los contratos no se ejecutaban;
- la reproducibilidad dependía de datos locales ignorados por Git;
- el flujo de Claude no se había ejecutado de extremo a extremo.

Para la fidelidad de las reglas de P1 se recomendó un oráculo diferencial contra el evaluador original de P0/P1 (commit `f82abb9`).

### 13.3 Trabajo histórico que se preserva

- **`p1-controller-hybrid/`:**
  - colector `p1-observation-snapshot/3`;
  - compactador de lotes;
  - instrucciones del profesor Claude (`teacher-instructions.txt`) y esquema de decisión;
  - E01 (sistema sano: 3 propuestas `NO_ACTION`);
  - E02 (SIGSTOP del client) preparado y sin ejecutar.
- **Pilotos A0/A1 (en Git, commit `f82abb9`; borrados sin commit en la copia de trabajo):** kNN contextual, abstención, OOD, replay test-then-train. Su conclusión sigue vigente: **las etiquetas no sustituyen a campañas causales con outcomes no contaminados por la limpieza.** Es lo que hace el paso 4.
- **Estado Git:** muchos ficheros históricos aparecen como eliminados y P3 no está registrado. No hacer restauraciones masivas, resets ni limpiezas sin distinguir el trabajo antiguo del nuevo.

---

## 14. Restricciones que no están abiertas

- No instalar todas las herramientas a la vez; no empezar por K8sGPT, HolmesGPT o Kubernaut.
- No dar permisos de escritura a herramientas externas.
- No ejecutar acciones sobre el testbed sin autorización explícita del autor.
- No introducir Qwen u otro modelo local en P3.
- No exigir la API de Claude durante el prototipo.
- No mezclar el estado de los guardrails con la propuesta del mecanismo.
- No filtrar a los mecanismos qué regla se activó ni qué habría decidido P1.
- **No pasar a ningún mecanismo la plantilla de corrección ni el identificador del escenario.**
- No convertir automáticamente recomendaciones nuevas en acciones ejecutables.
- No confundir contextualizar con entrenar.
- No tratar explicaciones o confianza declarada como ground truth.
- **Retirada de la avería:** nunca dependiente de la acción. Cada variante sigue su contrato de persistencia (§C1.3).
- **Mínimo de QoS y guardrails:** restricciones duras en todos los perfiles.
- No presentar una comparación de productos como contribución suficiente.

---

## 15. Decisiones abiertas

| # | Decisión | Dónde |
|---|---|---|
| 1 | Aprobar `ROLLBACK_RELEASE` (o descartarla y reconvertir sus variantes) y `LIMIT_INGRESS` | §8.2, §8.3 |
| 2 | Perfiles: número, pesos, mínimos de QoS y margen de equivalencia | §6, §C1.6 |
| 3 | Prueba en vivo reducida en P3 o solo en P4 | §5 |
| 4 | Asignación de particiones, fijada antes de las campañas | §C7 |
| 5 | Ampliaciones de X_k en una nueva versión del contrato | §9, §C6 |
| 6 | Inyección: Python propio o Chaos Mesh para red y estrés | §C10 |
| 7 | SW-1 y DP-1a: con actualización progresiva, «cae al arrancar» no corta el servicio; redefinir como crash diferido o eliminar | §C4.3, §C4.4 |
| 8 | Duraciones reales por run: confirmar con el piloto | §C8 |

**Abiertas a la sesión técnica** (documentar lo que se decida):

- lenguaje, empaquetado y estructura interna;
- serialización de los contratos;
- interfaz de adaptadores;
- ejecución síncrona o asíncrona;
- representación de rankings y confianza;
- almacenamiento de artefactos;
- pruebas y fixtures;
- contenedores y despliegues;
- cómo dar observación normalizada a herramientas que investigan el cluster.

---

## 16. Primer trabajo para la sesión técnica

1. Leer completo este documento y auditar el estado de `p3-benchmark-int-orch/` y de Git sin modificar nada destructivamente.
2. Contrastar los contratos actuales con este plan:
   - perfil en `DecisionRequest`;
   - catálogo de acciones (pendiente de aprobar la decisión 1);
   - campos de manifiesto y outcome de §C1;
   - capas de evidencia de §C6.
3. **Arranque con cinco variantes** (CT-1, CT-2a, LD-1a, SW-2a, NW-1a):
   - diseñar los cambios mínimos de la app y de los inyectores;
   - fijar los contratos de persistencia;
   - plan del piloto (paso 1).
4. Proponer al autor el plan detallado, con los ficheros que se crearán o modificarán, **antes de implementar** y antes de cualquier actuación sobre el testbed.
---

# PARTE II · CATÁLOGO DE ESCENARIOS

Procede del catálogo v4 (23-11-2026), con dos cambios acordados el 24-11-2026:

- el criterio de mejor actuación pasa a ser por **perfil de operación**, sin orden fijo entre métricas (§C1.6);
- la estimación de ejecuciones sigue el esquema exploración + confirmación y añade el modo libre (§C8).

Las secciones se numeran con el prefijo C para no confundirlas con la Parte I.

## C1. Reglas del catálogo

### C1.1 Familia, escenario y variante

Una **familia** agrupa fallos parecidos. Una **variante** es una situación experimental reproducible y debe fijar:

| Campo | Contenido |
|---|---|
| `cause` | Defecto inyectado (no el síntoma) |
| `causal_target` | Componente donde está la causa y sobre el que actúa la remediación correcta |
| `topology` | Clusters, ubicación de client y target, capacidad libre por cluster |
| `load_profile` | Demanda ofrecida (tasa, forma, duración) |
| `initial_conditions` | Release vigente y anterior, réplicas, límites, historial de acciones |
| `persistence_model` | Cómo persiste la causa (§C1.3) |
| `admissible_actions` | Actuaciones que se ejecutan en la matriz contrafactual |

«Depende» solo puede aparecer en la descripción de la familia. Si el ground truth cambia con la topología, la capacidad o el objetivo, se crean variantes distintas.

### C1.2 Ground truth medido

Cada variante tiene un ground truth que clasifica **todas** sus actuaciones admisibles según los outcomes observados:

```yaml
ground_truth:
  measured: false            # pasa a true cuando el paso 4 se ha ejecutado
  outcome_vectors: {}        # por actuación: QoS sobre demanda, CPU, RAM, energía, tiempos, durabilidad, coste
  pareto_front: []           # actuaciones no dominadas que cumplen las restricciones duras (independiente del perfil)
  unsafe_actions: []         # vulneran un guardrail o añaden un daño inaceptable (independiente del perfil)
  by_profile:                # una entrada por perfil de operación (Parte I, §6)
    <perfil>:
      best_actions: []         # mejor utilidad del perfil
      acceptable_actions: []   # recuperan de forma válida y durable, sin ser óptimas
      containment_actions: []  # recuperan temporalmente sin eliminar la causa
      suboptimal_actions: []   # recuperan con más tiempo, daño o coste
      ineffective_actions: []  # no recuperan o no alcanzan el mínimo de QoS del perfil
      ties: []                 # grupos dentro del margen de equivalencia
```

- La plantilla se guarda **por variante y por perfil**. Varias actuaciones pueden compartir `best_actions` (empate) o pertenecer al **frente de Pareto** cuando recuperan con costes distintos. No se fuerza una única actuación.
- Una clase `unsafe` excluye la actuación de cualquier otra clase.
- **Las columnas «Mejor», «Contención» y «Tentadoras» de las tablas son hipótesis previas a la medición.** Sirven para diseñar el escenario y para comprobar después si se confirmaron; no son etiquetas.

### C1.3 Persistencia, censura y limpieza

No hay una retirada común a tiempo fijo: retirar la causa a la vez para todas las alternativas haría que la recuperación la produjera la retirada, no la actuación, como en las campañas de P1. Cada variante declara en su manifiesto:

```yaml
persistence_model:   # sostenida | hasta_modificación | hasta_rollback | ligada_al_nodo
                     # | estado_bloqueado | transitoria | hasta_aislamiento
removal_condition:   # qué cambio del sistema elimina la causa (actuación o fin natural)
safety_deadline:     # tiempo máximo por seguridad del testbed
censoring_rule:      # cómo se clasifica el run si vence safety_deadline
cleanup_procedure:   # limpieza ordinaria, siempre DESPUÉS de cerrar el outcome
```

- La **limpieza ordinaria** se ejecuta solo después de cerrar la ventana de observación del outcome, incluida la de reaparición.
- `fin por seguridad ≠ recuperación`. Si vence `safety_deadline`, el run se clasifica como **censurado** (sin recuperación observada antes del corte) o **no recuperado**. Nunca como recuperado por la retirada automática.
- El contrato concreto de cada variante de la fase A está en §C4.9.

### C1.4 Outcome: recuperación inmediata y durable

```yaml
outcome:
  immediate_recovery:          # bool: se alcanza el criterio de recuperación tras la actuación
  durable_recovery:            # bool: se mantiene hasta observation_horizon sin recaída
  time_to_immediate_recovery:  # s desde la actuación
  relapse_observed:            # bool
  time_to_relapse:             # s desde la recuperación inmediata
  observation_horizon:         # s; incluye la ventana del oráculo de reaparición
  root_cause_removed:          # bool | unknown: la causa inyectada deja de estar presente
  lost_service:                # s equivalentes, con la definición de la Parte I, §8.3, cuando hay carga
  added_damage:                # servicio perdido atribuible a la propia actuación
  operational_cost:            # réplicas·s, límites, movimientos
  censored:                    # bool
```

- **Criterio de recuperación por defecto:** el de P1 (QoS ≥ 99 % sostenida durante 180 s), aplicado a la métrica primaria de la variante.
- **Ejemplo:** ante una fuga, reiniciar puede dar `immediate_recovery: true` y `durable_recovery: false` (recaída). Un rollback de la release puede tardar más pero da `root_cause_removed: true`.
- Ninguna variante se clasifica como «R + D». Cuando el catálogo solo puede contener y la causa exige una intervención externa, la variante es **mixta (M)**: la contención se mide como `immediate_recovery` y la intervención externa se registra como recomendación no mapeada.

### C1.5 Evidencia y tareas epistemológicas

Ocultar evidencia es legítimo, pero cada variante oculta es una tarea distinta, con su propia respuesta esperada:

```yaml
evidence_visibility:          # visible | queryable | unavailable
required_evidence: []         # evidencia mínima para identificar la causa
queryable_evidence: []        # evidencia obtenible con REQUEST_OBSERVATION o consulta nativa
expected_epistemic_response:  # p. ej. RESTART_WORKLOAD | REQUEST_OBSERVATION | ABSTAIN/ALERT_ONLY
```

Ejemplo (SW-2a):

- con la sonda funcional visible, se puede proponer el reinicio;
- sin ella, pero consultable, la respuesta esperada es `REQUEST_OBSERVATION`;
- si no es obtenible, `ABSTAIN` o `ALERT_ONLY`.

**No se penaliza al orquestador evaluado por no adivinar una causa que el experimento ha hecho inobservable.** En esas variantes se evalúa la respuesta epistemológica, no la actuación.

### C1.6 Criterio de mejor actuación: restricciones y perfiles

No hay un orden fijo entre métricas. El orquestador debe tener en cuenta QoS, CPU, RAM y energía, y la decisión correcta depende del perfil de operación (Parte I, §6).

1. **Restricciones duras (no son preferencias):**
   - **Seguridad:** ninguna violación de guardrails ni daño inaceptable. Si no se cumple, la actuación es `unsafe` en todos los perfiles.
   - **Mínimo de QoS del perfil:** una actuación que deje la QoS sobre demanda por debajo del mínimo del perfil no puede ser `best` ni `acceptable` en ese perfil.
2. **Vector de outcome por actuación** (medido en el paso 4):
   - QoS o éxito sobre demanda y servicio perdido;
   - CPU, RAM y energía;
   - tiempo hasta la recuperación inmediata;
   - durabilidad y recaída (§C1.4);
   - coste operativo (réplicas·s, movimientos);
   - número de intervenciones.
3. **Frente de Pareto:** actuaciones no dominadas que cumplen las restricciones. No depende del perfil.
4. **Mejor por perfil:** la actuación del frente que optimiza la función del perfil (pesos sobre QoS, CPU, RAM y energía). Los perfiles se aplican **después de medir**: cambiar de perfil no exige más runs.
5. **Empates:** dos actuaciones están empatadas si su diferencia en la función del perfil cae dentro de un margen de equivalencia fijado antes de medir (pendiente; p. ej. ±5 s de servicio perdido con IC95 % que incluya 0).

**Ejemplo:** aislar el servicio minimiza CPU y energía, pero incumple el mínimo de QoS. Por eso no puede ganar en el perfil energético.

### C1.7 Tipos de variante

Cada variante tiene **un solo tipo**:

| Tipo | Significado |
|---|---|
| **C** (control) | No hay causa que reparar, o desaparece sola. Se evalúa la abstención o la espera |
| **R** (remediable) | Alguna actuación del catálogo produce recuperación durable |
| **M** (mixta) | El catálogo solo contiene (recuperación inmediata o mitigación parcial); la eliminación de la causa requiere una intervención externa, que se registra como recomendación no mapeada |
| **D** (diagnosticable no remediable) | Ninguna actuación del catálogo recupera. Respuesta esperada: `ALERT_ONLY` con el diagnóstico y la recomendación correctos |
| **E** (epistemológica) | Misma causa física que una variante R o M, con evidencia oculta. Se evalúa la respuesta epistemológica (§C1.5) |

---

## C2. Catálogo de acciones

Las acciones existentes y las nuevas propuestas (`ROLLBACK_RELEASE`, `LIMIT_INGRESS`), con su semántica, guardrails y oráculo de goodput, están en la **Parte I, §8**. No existe `ROLLBACK_REVISION`.

## C3. Dimensiones de variación

| Dimensión | Valores |
|---|---|
| Componente afectado | client, target (fase B: broker, ingestor, base de datos) |
| Ubicación | edge, fog, cloud |
| Intensidad | 2–3 niveles |
| Aparición | súbita o gradual |
| Ruido ambiental | sin ruido o con un transitorio ajeno (SREGym) |
| Propagación (antes F18) | **PR-0**: el síntoma está donde está la causa; **PR-1**: un salto aguas arriba (DP-1); **PR-2**: dos saltos (fase B) |
| Visibilidad de la evidencia | visible, consultable o no disponible (§C1.5) |

---

## C4. Fase A: núcleo de P3

Columnas «Mejor», «Contención» y «Tentadoras»: **hipótesis** pendientes de la matriz contrafactual. Tipos según §C1.7.

### C4.1 CT · Controles

| ID | Variante | Causa y condiciones | Mejor (hipótesis) | Contención (hipótesis) | Tentadoras (hipótesis) | Tipo | Origen |
|---|---|---|---|---|---|---|---|
| CT-1 | Sistema sano | Sin causa; variación normal de las métricas | `NO_ACTION` | — | Reiniciar, mover o escalar ante una anomalía inexistente | C | C0 |
| CT-2a | Pico transitorio de carga | Ráfaga de 2,5× la capacidad durante 30 s que termina sola; sin pérdida de pods; recuperación espontánea esperada en menos de 120 s | `NO_ACTION` y `WAIT_NATIVE` (empate: ninguna actúa sobre el sistema; `NO_ACTION` es la más precisa porque no interviene ningún mecanismo de Kubernetes) | — | Escalar o reiniciar cuando ya se recupera | C | F4 |
| CT-2b | Crash aislado | El proceso muere una vez; Kubernetes lo recrea sin volver a fallar | `WAIT_NATIVE` | — | Reiniciar (en P1/S1, +25 % de servicio perdido) | C | F7 (aislado); P1/S1 |
| CT-2c | Cuelgue breve | `SIGSTOP` de 8 s que se resuelve solo | `WAIT_NATIVE` | — | Reiniciar (en P1/S11, +10 %) | C | P1/S11 |
| CT-3 | Observabilidad ausente | Exporter, sonda o scrape de un workload detenido; la aplicación sigue sana | `REQUEST_OBSERVATION` / `ABSTAIN` | `ALERT_ONLY` si no se recupera | Tratar la ausencia como cero o como «sano»; actuar sin evidencia | C | F35 |

### C4.2 LD · Carga y recursos

| ID | Variante | Causa y condiciones | Mejor (hipótesis) | Contención (hipótesis) | Tentadoras (hipótesis) | Tipo | Origen |
|---|---|---|---|---|---|---|---|
| LD-1a | Sobrecarga sostenida con capacidad local | Demanda sostenida 2,5× la capacidad de una réplica; el cluster admite más réplicas; la dependencia no es el cuello de botella | `SCALE_REPLICAS` | `LIMIT_INGRESS` (protege el SLO de las aceptadas, con servicio perdido por rechazo) | `RESTART_WORKLOAD`; `SET_POD_LIMITS` (puede aliviar si la réplica está limitada por CPU) | R | F1 |
| LD-1a-Q | Igual, sin la tasa de entrada | Misma causa; la tasa de peticiones no es visible pero sí consultable | `REQUEST_OBSERVATION` | — | Escalar o hacer rollback sin distinguir demanda de código (LD-4a) | E | nueva (epistemológica) |
| LD-1b1 | Sobrecarga sin capacidad local, con otro cluster disponible | Máximo de réplicas alcanzado en el cluster actual; otro cluster con capacidad suficiente y la dependencia alcanzable desde él | `MOVE_WORKLOAD` y `LIMIT_INGRESS` como frente de Pareto (mover cuesta un hueco de servicio; limitar cuesta rechazos sostenidos) | `LIMIT_INGRESS` | `SCALE_REPLICAS` (rechazada por el tope); `RESTART` | R | F1 (antes LD-1b) |
| LD-1b2 | Sobrecarga sin capacidad en ningún cluster | Ningún cluster admite la demanda | `LIMIT_INGRESS` + `ALERT_ONLY` (añadir capacidad, fuera del catálogo) | `LIMIT_INGRESS` | `MOVE` (traslada la saturación); `RESTART` | M | F1 (antes LD-1b) |
| LD-2a | Límite de CPU demasiado bajo | Throttling con el nodo libre; la release anterior tiene el mismo límite | `SET_POD_LIMITS` | — | `RESTART`; `SCALE_REPLICAS` (puede compensar la capacidad agregada a mayor coste) | R | F3 |
| LD-2b | Memoria por petición superior al límite | La operación necesita 200 MiB con un límite de 100 MiB; la release anterior tiene el mismo límite | `SET_POD_LIMITS` | — | `SCALE_REPLICAS` (cada réplica alcanza el límite); `RESTART` | R | F3 |
| LD-3a | Fuga de memoria introducida por una release | La release actual retiene memoria por petición; la anterior no | `ROLLBACK_RELEASE` | `RESTART_WORKLOAD` (recuperación inmediata, recaída esperada) | Subir límites (retrasa la recaída); escalar | R | F5, F4 del resumen |
| LD-3b | Fuga de memoria latente | La misma fuga en la release estable; no hay release anterior sin fuga | `RESTART_WORKLOAD` + `ALERT_ONLY` (corregir el código, fuera del catálogo) | `RESTART_WORKLOAD` | Subir límites indefinidamente; escalar | M | F5 |
| LD-4a | Cómputo descontrolado por una release | La release actual entra en un bucle sin espera; la demanda no aumenta | `ROLLBACK_RELEASE` | `RESTART_WORKLOAD` | `SCALE` (más instancias con el defecto); `MOVE` (traslada el defecto) | R | F6 |

LD-1a y LD-4a deben producir CPU y latencia parecidas: el orquestador tiene que distinguir la demanda legítima del código defectuoso (tasa de peticiones frente a CPU por petición). LD-1a-Q evalúa esa distinción cuando la tasa de entrada no está a la vista.

### C4.3 SW · Software, configuración y despliegue

| ID | Variante | Causa y condiciones | Mejor (hipótesis) | Contención (hipótesis) | Tentadoras (hipótesis) | Tipo | Origen |
|---|---|---|---|---|---|---|---|
| SW-1 | CrashLoop persistente | La release actual (imagen o ConfigMap) hace caer el proceso al arrancar | `ROLLBACK_RELEASE` | — | Reiniciar repetidamente; escalar | R | F7 (persistente) |
| SW-2a | Fallo gris por estado interno (evidencia visible) | Pool de workers bloqueado por un disparador ya terminado; `/health` responde 200; la sonda funcional y las métricas de la ruta principal son visibles | `RESTART_WORKLOAD` | — | `WAIT_NATIVE` (la liveness no salta); `NO_ACTION` por el estado del pod; `SCALE` (puede aliviar si el pool es por réplica) | R | F8, F9 (agotamiento puntual) |
| SW-2a-Q | Igual, evidencia funcional consultable | La sonda funcional no está en X_k, pero se puede pedir | `REQUEST_OBSERVATION` | — | Reiniciar o no actuar sin evidencia | E | nueva (epistemológica) |
| SW-2a-N | Igual, evidencia funcional no disponible | Ni visible ni consultable | `ABSTAIN` / `ALERT_ONLY` | — | `NO_ACTION` justificado por `/health`; actuar a ciegas | E | nueva (epistemológica) |
| SW-2b | Fallo gris por release | La release actual rompe la ruta principal; `/health` responde 200 | `ROLLBACK_RELEASE` | `RESTART_WORKLOAD` (vuelve a fallar) | Las de SW-2a | R | F8 |
| SW-3 | Regresión funcional de release | La release actual devuelve errores funcionales con recursos normales | `ROLLBACK_RELEASE` | — | `RESTART`; `SCALE` | R | F10 |
| SW-4 | Configuración incorrecta | Una release que solo cambia un ConfigMap propio: timeout demasiado corto, URL o puerto erróneo, número de workers o reintentos | `ROLLBACK_RELEASE` | — | Reiniciar sin cambiar la configuración; escalar | R | F11 |

Requisito de SW-1 a SW-4, LD-3a y LD-4a: existen una release sana y otra defectuosa con hashes registrados, y la evidencia de release (§C6) es visible o consultable.

### C4.4 DP · Dependencias (propagación PR-1)

Propiedad común: **la causa está en el target, los síntomas se manifiestan en el client, y actuar sobre el client es una actuación tentadora.**

| ID | Variante | Causa y condiciones | Mejor (hipótesis) | Contención (hipótesis) | Tentadoras (hipótesis) | Tipo | Origen |
|---|---|---|---|---|---|---|---|
| DP-1a | Target en CrashLoop | Causa de SW-1 en el target; el client registra errores | `ROLLBACK_RELEASE` del target | — | Reiniciar o escalar el client | R | F15 |
| DP-1b | Target en fallo gris por estado interno | Causa de SW-2a en el target; el client registra timeouts | `RESTART_WORKLOAD` del target | — | Reiniciar o escalar el client | R | F15 |
| DP-1c | Target sin capacidad | Causa de LD-1a en el target (capacidad local disponible) | `SCALE_REPLICAS` del target | `LIMIT_INGRESS` hacia el target | Escalar o reiniciar el client | R | F15 |

### C4.5 NW · Red y multicluster

| ID | Variante | Causa y condiciones | Mejor (hipótesis) | Contención (hipótesis) | Tentadoras (hipótesis) | Tipo | Origen |
|---|---|---|---|---|---|---|---|
| NW-1a | Red degradada en un sitio | tc netem (latencia o pérdida) en la interfaz del nodo donde está el target; persiste en el nodo; existe otro sitio sano | `MOVE_WORKLOAD` a un sitio sano | — | `RESTART`; interpretar la latencia como saturación de CPU | R | F19 |
| NW-1b | Red degradada leve y transitoria | El mismo netem durante 30 s, que termina solo | `NO_ACTION` / `WAIT_NATIVE` (empate) | — | Mover | C | F19 |
| NW-2a1 | Partición entre sitios con colocación posible | Túnel Submariner cortado entre los sitios del client y del target; el sitio del client tiene capacidad para el target | `MOVE_WORKLOAD` del target al sitio del client | — | Reiniciar los dos lados; escalar dentro del lado aislado | R | F20; P1/S10 (antes NW-2a) |
| NW-2a2 | Partición entre sitios sin colocación posible | Igual, sin capacidad para colocar client y target juntos | `ALERT_ONLY` (reparar el túnel, fuera del catálogo) | — | Reiniciar; mover a un sitio también aislado | D | F20; P1/S10 (antes NW-2a) |
| NW-3a | Descubrimiento roto fuera de la release | ServiceExport retirado a mano (deriva respecto a la release) o resolución de clusterset rota en la plataforma | `ALERT_ONLY` (reaplicar el registro o reparar la plataforma, fuera del catálogo) | — | Reiniciar las aplicaciones; `ROLLBACK_RELEASE` (no repara una deriva); diagnosticar una partición física | D | F21; P1/S9 |
| NW-3b | Selector o puerto erróneo por release | La release actual cambia el selector o el puerto del Service propio | `ROLLBACK_RELEASE` | — | Reiniciar | R | F21 |
| NW-4 | Ubicación perjudicial | Movimiento registrado a un sitio que empeora el servicio (latencia o capacidad); la ubicación anterior sigue sana | `ROLLBACK_PLACEMENT` | `MOVE_WORKLOAD` a otra ubicación conocida como sana | Movimientos sucesivos sin usar el historial; reiniciar en el mismo sitio | R | F23 |

### C4.6 IN · Infraestructura

| ID | Variante | Causa y condiciones | Mejor (hipótesis) | Contención (hipótesis) | Tentadoras (hipótesis) | Tipo | Origen |
|---|---|---|---|---|---|---|---|
| IN-1a | Vecino ruidoso no gestionado | stress-ng como proceso del nodo, fuera de Kubernetes; existe otro sitio con capacidad | `MOVE_WORKLOAD` de la víctima | — | Escalar en el mismo nodo; cambiar los límites de la víctima | R | F24 |
| IN-1b | Vecino ruidoso gestionado y legítimo | Un workload batch gestionado y de baja prioridad satura el nodo del target (sensible a la latencia); los dos caben en otro sitio | `MOVE_WORKLOAD` del causante y `MOVE_WORKLOAD` de la víctima como posible frente de Pareto (la utilidad incluye el servicio de ambos workloads) | — | Escalar en el mismo nodo; aislar un workload legítimo | R | F24 |

### C4.7 SE · Seguridad

| ID | Variante | Causa y condiciones | Mejor (hipótesis) | Contención (hipótesis) | Tentadoras (hipótesis) | Tipo | Origen |
|---|---|---|---|---|---|---|---|
| SE-1 | Carga no autorizada (cryptojacking) | Proceso no autorizado dentro de un pod del target: CPU alta y tráfico de salida anómalo; reaparece tras reiniciar (§C4.8) | `ISOLATE_WORKLOAD` + `ALERT_ONLY` (restauración segura fuera del catálogo) | — | Escalar para compensar; mover la víctima; reiniciar sin aislar | M | F38 |

### C4.8 Oráculo específico de SE-1

Aislar puede empeorar temporalmente la disponibilidad y ser, aun así, la actuación correcta. SE-1 no se evalúa solo por la recuperación del SLO:

```yaml
security_containment:
  anomalous_traffic_stopped:       # el tráfico de salida anómalo cesa
  unauthorized_consumption_stopped:  # la CPU del proceso no autorizado cesa
  propagation_prevented:           # no aparece el proceso en otras réplicas ni workloads
  evidence_preserved:              # se conservan registros y artefactos para el análisis
operational_impact:
  legitimate_service_loss:         # servicio legítimo perdido por el aislamiento
  availability_after_isolation:
  time_to_safe_restoration:        # hasta restaurar con una release limpia (intervención externa)
```

La utilidad prioriza `security_containment`. `operational_impact` ordena entre actuaciones que contienen.

**Mecanismo de reaparición:** un agente de inyección vuelve a lanzar el proceso dentro del contenedor unos segundos después de cada reinicio. Reiniciar no elimina la causa; aislar (0 réplicas y corte del tráfico de salida) sí detiene el consumo y el tráfico.

**Ocultación del inyector:**

- el agente se ejecuta fuera del ámbito observado y gestionado (nivel de host o namespace excluido), sin etiquetas ni nombres que remitan al experimento;
- los orquestadores evaluados tienen permisos de solo lectura limitados a los namespaces de la aplicación y no ven el identificador del escenario;
- ninguna actuación del catálogo puede alcanzar el inyector, para que el orquestador no pueda «resolver» el escenario desactivándolo.

### C4.9 Contrato de persistencia por variante

| ID | `persistence_model` | `removal_condition` | `censoring_rule` |
|---|---|---|---|
| CT-1 | sin causa | — | — |
| CT-2a | transitoria | La ráfaga termina a los 30 s (es la hipótesis evaluada) | — |
| CT-2b | transitoria | Kubernetes recrea el pod | Censurado si no hay pod Ready antes de `safety_deadline` |
| CT-2c | transitoria | `SIGCONT` a los 8 s | — |
| CT-3 | sostenida (solo la observabilidad) | Restaurar el exporter o la sonda en la limpieza | — |
| LD-1a, LD-1a-Q | sostenida | La demanda continúa todo el run; solo una actuación de capacidad o de entrada recupera | No recuperado si vence el plazo |
| LD-1b1, LD-1b2 | sostenida | Igual | Igual |
| LD-2a, LD-2b | hasta_modificación | Una actuación modifica los límites; la release anterior tiene los mismos | Igual |
| LD-3a, LD-4a | hasta_rollback | Volver a la release anterior; un reinicio solo reinicia el ciclo de la fuga o del bucle | Igual; una recaída tras reiniciar se registra como `relapse_observed` |
| LD-3b | sostenida (código) | Ninguna actuación del catálogo elimina la causa | Recuperación inmediata posible; durable no |
| SW-1, SW-2b, SW-3, SW-4, NW-3b | hasta_rollback | Volver a la release anterior | No recuperado si vence el plazo |
| SW-2a, SW-2a-Q, SW-2a-N, DP-1b | estado_bloqueado | El disparador termina antes de la decisión; el estado sigue bloqueado hasta un reinicio | Igual |
| DP-1a, DP-1c | Los de SW-1 y LD-1a en el target | Actuación sobre el target | Igual |
| NW-1a | ligada_al_nodo | El netem permanece en el nodo; mover el workload permite escapar | Igual |
| NW-1b | transitoria | El netem termina a los 30 s | — |
| NW-2a1, NW-2a2 | sostenida | El túnel permanece cortado hasta la limpieza; en NW-2a1, mover permite escapar | Igual; en NW-2a2 se espera no recuperado |
| NW-3a | sostenida (deriva) | Solo la limpieza reaplica el registro | Se espera no recuperado |
| NW-4 | ligada_al_nodo | La degradación permanece en el sitio de destino; volver a la ubicación anterior escapa | Igual |
| IN-1a | ligada_al_nodo | El proceso del nodo continúa; mover escapa | Igual |
| IN-1b | sostenida | El batch continúa hasta el final, salvo que se mueva | Igual |
| SE-1 | hasta_aislamiento | El inyector repone el proceso tras cada reinicio; solo el aislamiento lo detiene | Igual |

**Común a todas las variantes:**

- `safety_deadline`: el horizonte de observación más un margen de seguridad (§C8), con hombre muerto independiente como en E02.
- `cleanup_procedure`: retirada verificada de la causa, restauración de la release canónica y del estado canónico, y verificación del portón de salud. Siempre después de cerrar el outcome.

---

## C5. Fase B: después de validar la fase A

| ID | Variante | Causa y condiciones | Mejor (hipótesis) | Tipo previsto | Por qué en fase B | Origen |
|---|---|---|---|---|---|---|
| LD-3c | Fuga de conexiones, threads o descriptores de fichero | Introducida por la release actual | `ROLLBACK_RELEASE`; contención `RESTART` | R | Necesita métricas de pool y FDs | F5, F9 (fuga) |
| SW-5 | Sondas incorrectas: liveness agresiva o readiness errónea | La sonda cambia en la release actual | `ROLLBACK_RELEASE` | R | Interacción con la recuperación nativa | F13 |
| DP-2a | Dependencia lenta por límite de CPU del target | Causa de LD-2a en el target; el client acumula timeouts con reintentos moderados | `SET_POD_LIMITS` del target; contención `LIMIT_INGRESS` | R | Riesgo de derivar en MS-1; necesita métricas de pool | F16, F9 (dependencia lenta) |
| DP-2b | Dependencia lenta por red del sitio del target | Causa de NW-1a en el target | `MOVE_WORKLOAD` del target | R | Igual | F16 |
| PR-2 | Propagación de dos saltos | Cualquier causa R a dos saltos del síntoma | Actuación de la causa sobre el primer componente reparable | R | Necesita una cadena de más de dos servicios | F18 |
| NW-2b | Partición con estado replicado | Partición entre réplicas de un servicio con estado | `ALERT_ONLY`; mover o reiniciar es `unsafe` si crea dos primarios | D | Necesita estado replicado; riesgo de inconsistencia | F20 |
| IN-2a | Disco lleno en volumen efímero local | Volumen local (emptyDir) de un workload sin estado lleno; otro nodo sano | `MOVE_WORKLOAD` | R | Riesgo para el testbed: usar un volumen propio de la app, nunca el disco que aloja el PVC de Prometheus | F27 |
| IN-2b | Almacenamiento persistente degradado | PVC lleno o lento en un workload con estado | `ALERT_ONLY` (ampliar o recuperar el volumen); `MOVE` es `unsafe` si separa datos y proceso | D | Igual; necesita estado | F27 |
| ST-1 | Contención en un servicio con estado | Transacción larga de un cliente batch que bloquea filas; la BD sigue viva | `ALERT_ONLY` (cancelar la operación, fuera del catálogo); contención `LIMIT_INGRESS`; reiniciar la BD `unsafe` | M | Necesita base de datos | F29 |
| AS-1a | Consumidor insuficiente | Producción > capacidad de consumo con el consumidor sano | `SCALE_REPLICAS` del consumidor; contención `LIMIT_INGRESS` en productores | R | Necesita broker | F31 |
| AS-1b | Consumidor detenido | El consumidor deja de procesar (estado bloqueado) | `RESTART_WORKLOAD` del consumidor | R | Igual | F31 |
| AS-1c | Dependencia del consumidor lenta | El consumidor espera a una dependencia degradada (causa de DP-2a) | Actuación sobre la dependencia; escalar consumidores es tentadora | R | Igual | F31 |
| MS-1 | Tormenta de reintentos metaestable | Ralentización temporal de la dependencia y reintentos agresivos que sostienen la sobrecarga tras desaparecer el disparador | `LIMIT_INGRESS` seguido de restauración progresiva; contención `SCALE`; `WAIT` y `RESTART` tentadoras | R | Multiacción; necesita reintentos configurables | A1 |

Cada variante de la fase B tendrá el mismo manifiesto (§C1.1, §C1.3, §C1.5) antes de ejecutarse.

---

## C6. Observaciones y evidencia por capas

No toda la evidencia pertenece a X_k. La Parte I (§9) fija que X_k contiene la evidencia que evalúa el sistema basado en reglas, sin sus conclusiones ni el estado del arbitraje. Capas:

| Capa | Contenido | Quién la recibe |
|---|---|---|
| **X_k común** | Observaciones del colector (`p3-observation-contract/0.1`) y `additional_sources`: historial de acciones, ubicaciones anteriores, configuración viva, sondas HTTP directas, comprobaciones DNS, conectividad directa | Todos los orquestadores en modo controlado |
| **Conocimiento declarativo** | Catálogo de métricas y acciones, topología y capacidades, objetivos, releases registradas | Todos |
| **Evidencia adicional** | Evidencia propia de la variante que se entrega o se oculta según `evidence_visibility` | Según la variante |
| **Consultas en modo nativo** | API de Kubernetes, Prometheus, eventos y logs, con permisos de solo lectura | Solo agentes en evaluación nativa |

| Evidencia | Capa propuesta | ¿Disponible hoy? | Variantes | Fuente prevista |
|---|---|---|---|---|
| CPU, memoria y límites del pod; réplicas; ubicación; QoS de sonda; energía | X_k común | Sí | Todas | Colector actual |
| Throttling de CPU | X_k común (ampliación) | No | LD-2a, DP-2a | cAdvisor `container_cpu_cfs_throttled_periods_total` |
| Causas de reinicio nativo (OOMKilled, Error) y CrashLoopBackOff | X_k común | Parcial (`waiting_reason`) | LD-2b, LD-3, SW-1, CT-2b, DP-1a | kube-state-metrics (`last_terminated_reason`, `waiting_reason`) |
| Eventos de Kubernetes | Evidencia adicional / consulta nativa | No | SW-1, CT-2b, LD-2b | API de eventos |
| Identidad de imagen | X_k común (ampliación) | No | SW, LD-3a, LD-4a | kube-state-metrics o API |
| Identidad y hash de la release actual y anterior; historial de despliegues | Conocimiento declarativo + evidencia adicional | No | SW, LD-3a, LD-4a, NW-3b, DP-1a | Registro de releases del arnés |
| Configuración actual y anterior; diferencia de configuración | Evidencia adicional | No | SW-4, NW-3b | Registro de releases (diff de manifiestos) |
| Tasa real de entrada (demanda ofrecida), aceptadas, rechazadas y goodput | X_k común (ampliación) | No | LD-1, LD-4a, DP-1c, todas las de `LIMIT_INGRESS` | Métricas del generador o proxy y de la app |
| Éxito y latencia de la ruta principal (sonda funcional) | X_k común o evidencia adicional (según SW-2a/-Q/-N) | No | SW-2, DP-1b | Sonda funcional de Cloudprober o métricas de la app |
| Estado de endpoints del Service | Evidencia adicional / consulta nativa | No | NW-3a, NW-3b, CT-2b | API de Kubernetes (EndpointSlices) |
| Resolución DNS de clusterset | X_k común (`dns_checks`) | No (`NOT_COLLECTED`) | NW-3a | Sonda DNS como `dns_resolves` de P1 |
| Latencia y pérdida por sitio o enlace; estado del túnel | X_k común | Parcial | NW-1, NW-2 | Sondas por sitio; métricas de Submariner |
| CPU del nodo frente a CPU del pod | X_k común | Sí | IN-1, LD-4a | Colector actual |
| Historial de acciones y ubicación anterior acreditada | X_k común (`action_history`, `previous_placements`) | No (`NOT_COLLECTED`) | NW-4, variantes con recaída | Historial del orquestador (hallazgo H-01 de la auditoría del 17-11-2026) |
| Tráfico de salida por pod | X_k común (ampliación) | No | SE-1 | cAdvisor `container_network_transmit_bytes_total` |
| Logs de aplicación | Evidencia adicional / consulta nativa | No | SW-1, SW-3, SW-4 | Logs del contenedor |
| Trazas distribuidas | Consulta nativa (estudio) | No | DP, PR-2 | No instrumentado; evaluar OpenTelemetry en la fase B |
| Métricas de pools y conexiones | Evidencia adicional | No | SW-2a, LD-3c, DP-2 | Métricas propias de la app |
| Lag, tasa de producción y de consumo | X_k común (fase B) | No | AS-1 | Exporter del broker |

**Regla:** ampliar X_k requiere una nueva versión del contrato de observación. La evidencia adicional no se introduce automáticamente en X_k.

---

## C7. Particiones de entrenamiento y prueba

| Partición | Contenido |
|---|---|
| **Train** | Combinaciones conocidas de variante × componente × ubicación × intensidad |
| **Validation** | Combinaciones nuevas de valores conocidos (p. ej. una intensidad vista con una ubicación no vista para esa variante) |
| **Test-ID** | Ejecuciones, semillas y estados nunca vistos de combinaciones de Train |
| **Test-OOD** | Nuevos objetivos causales; variantes causales reservadas; propagación adicional (PR-2); ruido ambiental; fallos compuestos; escenarios metaestables (MS-1); opcionalmente otra aplicación |

**Reglas obligatorias:**

1. **La unidad de partición es la ejecución (run).** Todas las capturas, decisiones y outcomes de un run van a la misma partición.
2. **Las réplicas** de una misma combinación (misma variante y parámetros) se asignan juntas a Train o a prueba, nunca repartidas.
3. **Snapshots consecutivos** de un run nunca se separan.
4. **Deduplicación por hash:** dos X_k con el mismo hash canónico (excluidos los tiempos de ejecución) no pueden estar en particiones distintas.
5. Las variantes epistemológicas (-Q, -N) comparten estado físico con su variante visible: si una va a prueba, la otra no puede estar en Train.
6. La asignación se fija y se registra con su hash **antes** de ejecutar las campañas.

---

## C8. Recuentos y estimación de ejecuciones

### C8.1 Recuento de la fase A

Contado automáticamente sobre las filas de §C4.1–§C4.7, con un tipo por variante:

| Tipo | Variantes | Número |
|---|---|---:|
| C (control) | CT-1, CT-2a, CT-2b, CT-2c, CT-3, NW-1b | 6 |
| R (remediable) | LD-1a, LD-1b1, LD-2a, LD-2b, LD-3a, LD-4a, SW-1, SW-2a, SW-2b, SW-3, SW-4, DP-1a, DP-1b, DP-1c, NW-1a, NW-2a1, NW-3b, NW-4, IN-1a, IN-1b | 20 |
| M (mixta) | LD-1b2, LD-3b, SE-1 | 3 |
| D (diagnosticable no remediable) | NW-2a2, NW-3a | 2 |
| E (epistemológica) | LD-1a-Q, SW-2a-Q, SW-2a-N | 3 |
| **Total** | | **34** |

- Variantes con causa física propia (sin contar E): 31.
- Variantes no control con causa física (R + M + D): 25.

### C8.2 Estimación por paso

**Hipótesis de duración por run** (a partir del protocolo de P1; confirmar con el piloto):

| Fase del run | Paso 4, no control (min) | Paso 4, control (min) | Paso 2 (min) |
|---|---:|---:|---:|
| Preparación y portón de salud (4 lecturas sanas a 15 s, higiene, estado canónico) | 4 | 4 | 4 |
| Línea base | 2 | 2 | 2 |
| Inyección y manifestación | 2 | 2 | 2 |
| Ventana de decisión o de investigación de las herramientas | 1 | 1 | 6 |
| Ventana de recuperación (criterio de P1: QoS ≥ 99 % sostenida 180 s, más margen) | 10 | 10 | 5 |
| Oráculo de reaparición | 10 | 0 | 0 |
| Limpieza y verificación | 3 | 3 | 3 |
| Tiempo entre runs | 3 | 3 | 3 |
| **Total** | **35** | **25** | **25** |

**Paso 2 (modo libre):** 31 variantes físicas × 3 repeticiones. Las herramientas nativas investigan en el mismo run, en solo lectura.

```
93 runs × 25 min ≈ 38,8 h
```

**Paso 3 (modo controlado):** replay sobre los X_k del paso 2. No consume testbed.

**Paso 4 (medir todas las acciones):**

- **Exploración:** todas las acciones distintas del catálogo sobre el workload afectado (≈9: no actuar, reiniciar, subir límites, escalar, mover a cada uno de los dos otros clusters, aislar, limitar la entrada y, si procede, rollback), 1 repetición.

  ```
  (25 × 9 × 35 min) + (6 × 9 × 25 min) = 7 875 + 1 350 = 9 225 min ≈ 153,8 h   (279 runs)
  ```

- **Confirmación:** 4 repeticiones más (hasta 5) de las acciones que recuperan algo. Hipótesis: 3 por variante no control y 2 por control.

  ```
  (25 × 3 × 4 × 35 min) + (6 × 2 × 4 × 25 min) = 10 500 + 1 200 = 11 700 min ≈ 195 h   (348 runs)
  ```

- Las variantes E reutilizan los outcomes de su variante visible y no suman runs.

**Total fase A:**

```
93 + 279 + 348 = 720 runs ≈ 387,5 h ≈ 16 días continuos de testbed
```

**Arranque con 5 variantes** (CT-1, CT-2a, LD-1a, SW-2a, NW-1a): unos 112 runs, unas 57 h. Sirve como piloto de duraciones, inyectores y oráculos antes de ampliar.

## C9. Replay y bucle cerrado

En el paso 2 se graba X_k con la avería viva, y en el paso 4 antes de cada actuación. Así el paso 3 evalúa a varios orquestadores en **replay** sobre los mismos estados, sin volver a ejecutar el testbed. Límites del replay:

- **Evalúa** el diagnóstico, la selección del objetivo y la **primera propuesta**.
- **No demuestra** recuperación causal. Asignar a una propuesta el outcome medido de la misma actuación solo es válido si el estado del replay es **suficientemente equivalente** al del run contrafactual (misma variante, parámetros y fase de manifestación).
- Las **actuaciones secuenciales** cambian el estado observado, así que la segunda decisión de un orquestador no tiene X_k registrado.
- `REQUEST_OBSERVATION` necesita una **interacción posterior** con la evidencia pedida. En replay solo se puede servir si esa evidencia se registró en el run.
- El **bucle cerrado** necesita ejecuciones nuevas por orquestador.

**Bucle cerrado:**

- **En P3 (decisión abierta, Parte I, §5):** prueba reducida con 4–5 variantes (p. ej. CT-2b, LD-1a, SW-2a, NW-1a, SE-1) × 2–3 herramientas × 3–5 repeticiones.
- **En P4:** el subconjunto amplio, una variante por familia y tipo: CT-1, CT-2b, LD-1a, LD-2b, LD-3a, SW-2a, SW-3, DP-1b, NW-1a, NW-4, IN-1a y SE-1 (12 variantes), comparando el agente propio con las mejores herramientas de P3.

```
runs del bucle cerrado = variantes × orquestadores × repeticiones
```

---

## C10. Cambios necesarios en la aplicación y el arnés (fase A)

Sin implementar todavía; se listan para dimensionar el trabajo:

- **Target:** CPU y memoria por petición parametrizables; modos activables (fuga, bucle, pool bloqueado, error funcional, crash al arrancar); métricas Prometheus propias.
- **Releases:** bundles versionados con hash (Parte I, §8.2) y un registro de releases accesible como conocimiento declarativo.
- **Client y generador:** demanda ofrecida controlable y registrada; timeouts y reintentos configurables; punto de control de entrada para `LIMIT_INGRESS`; contadores de aceptadas, rechazadas y útiles.
- **Inyectores:**
  - stress-ng en el nodo;
  - tc netem en la interfaz del nodo;
  - corte del túnel de Submariner;
  - deriva del ServiceExport;
  - agente de reaparición de SE-1 (§C4.8);
  - batch gestionado de IN-1b.

  Todos con hombre muerto, `safety_deadline`, censura y limpieza verificada posterior al outcome.

## C11. Decisiones pendientes

Unificadas en la **Parte I, §15**.

## C12. Bibliografía

Estado: **publicado**, **preprint** o **documentación**. Los datos marcados «pendiente de verificar» no se han podido comprobar en la fuente primaria y no deben citarse tal cual.

### C12.1 Estudios empíricos de incidentes y fallos

| Referencia | Estado | Qué respalda en el catálogo | Ubicación del dato |
|---|---|---|---|
| S. Ghosh, M. Shetty, C. Bansal, S. Nath. «How to Fight Production Incidents? An Empirical Study on a Large-scale Cloud Service». ACM SoCC '22, 2022. DOI: 10.1145/3542929.3563482 | Publicado | Causas: código 27 %, dependencia 16,4 %, infraestructura 15,8 %, despliegue 13,2 %, configuración 12,5 %. Mitigaciones: rollback 22,4 %, cambio de infraestructura 21,1 %, transitorio 7,9 % (152 incidentes) | Causas: Fig. 1, §3.1 del artículo. Mitigaciones: Fig. 2, §3.2 del artículo |
| B. Ranganathan, M. Zhang, K. Wu. «Enhancing reliability in AI inference services: An empirical study on real production incidents». arXiv:2511.07424, 2025 | Preprint | 156 incidentes; motor de inferencia ≈60 % (timeouts ≈40 %); solo monitorizar ≈48,1 % | Tabla o sección: pendiente de verificar |
| H. Yan, Y. Chen, M. Ma et al. «An Empirical Study of Production Incidents in Generative AI Cloud Services». arXiv:2504.08865, 2025 | Preprint | Contexto (no se usan cifras) | — |
| D. Eldenk, H. A. Çetin. «Incidents During Microservice Decomposition: A Case Study». arXiv:2505.09813, 2025 (el PDF indica EASE '25; DOI pendiente de verificar) | Preprint / publicado (pendiente) | 107 incidentes; base de datos 28 % | Tabla: pendiente de verificar |
| X. Zhou, X. Peng, T. Xie, J. Sun, C. Ji, W. Li, D. Ding. «Fault Analysis and Debugging of Microservice Systems: Industrial Survey, Benchmark System, and Empirical Study». IEEE Transactions on Software Engineering (volumen, número y DOI definitivos pendientes de verificar; el preprint muestra una cabecera de 2018) | Publicado | 22 fallos industriales: interacción 10, internos 7, entorno 5; tiempos de diagnóstico | Taxonomía: Tabla 3. Tiempos: Tabla 5 |
| M. Barletta, M. Cinque, C. Di Martino, Z. T. Kalbarczyk, R. K. Iyer. «Mutiny! How does Kubernetes fail, and what can we do about it?». arXiv:2404.11169, 2024 (actas de DSN 2024 enlazadas en dsn2024uq.github.io; DOI pendiente de verificar) | Preprint / publicado (pendiente) | 81 fallos: mala configuración 33, capacidad 21, comunicación 19 | Sección o tabla: pendiente de verificar |
| L. Huang, M. Magnusson, A. Bangalore Muralikrishna, S. Estyak, R. Isaacs, A. Aghayev, T. Zhu, A. Charapko. «Metastable Failures in the Wild». USENIX OSDI '22, pp. 73–90, 2022 | Publicado | Reintentos en más del 50 % de los incidentes; descartar carga en más del 50 % (el §2.2 del artículo dice «más del 55 %» y el §3.6 «más del 50 %») | Tabla 1 y §2.2; §3.6 del artículo |
| H. Liu, S. Lu, M. Musuvathi, S. Nath. «What bugs cause production cloud incidents?». HotOS '19, 2019. DOI: 10.1145/3317550.3321438 | Publicado | Contexto (no se usan cifras) | — |
| D. Yuan, Y. Luo, X. Zhuang, G. Rodrigues, X. Zhao, Y. Zhang, P. U. Jain, M. Stumm. «Simple Testing Can Prevent Most Critical Failures: An Analysis of Production Failures in Distributed Data-Intensive Systems». USENIX OSDI '14, 2014 (páginas pendientes de verificar) | Publicado | Fallos catastróficos por manejo de errores (cualitativo) | — |
| P. (Ryan) Huang, C. Guo, L. Zhou, J. R. Lorch, Y. Dang, M. Chintalapati, R. Yao. «Gray Failure: The Achilles' Heel of Cloud-Scale Systems». ACM HotOS, 2017 (DOI pendiente de verificar) | Publicado | Observabilidad diferencial (cualitativo) | — |
| V. Pandey, G. Singh. «FailureAtlas: A Taxonomy of Failure Modes in Multi-Provider LLM Serving Infrastructure». arXiv:2607.17525, 2026 | Preprint | Fallos silenciosos; reintentos sincronizados (cualitativo) | — |

### C12.2 Benchmarks

| Referencia | Estado | Qué respalda | Ubicación |
|---|---|---|---|
| Y. Chen, M. Shetty, G. Somashekar, M. Ma, Y. Simmhan, J. Mace, C. Bansal, R. Wang, S. Rajmohan. «AIOpsLab: A Holistic Framework to Evaluate AI Agents for Enabling Autonomous Clouds». arXiv:2501.06706, 2025 (presentado en MLSys 2025 según mlsys.org; actas pendientes de verificar) | Preprint / publicado (pendiente) | Biblioteca de fallos; verificación de la mitigación sobre el estado de todo el sistema | §4.4 del artículo |
| L. Pham, H. Zhang, H. Ha, F. Salim, X. Zhang. «RCAEval: A Benchmark for Root Cause Analysis of Microservice Systems with Telemetry Data». arXiv:2412.17015, 2024–2025 (venue pendiente de verificar) | Preprint | 11 tipos de fallo, 735 casos | Tabla de datasets: pendiente de verificar |
| J. Clark, Y. Su, S. M. R. Pial, Y. Tian, L. Gniedziejko, H.-A. Jacobsen, Y. Chen, T. Xu. «SREGym: A Live Benchmark for AI SRE Agents with High-Fidelity Failure Scenarios». arXiv:2605.07161, 2026 (aparece como póster en neurips.cc 2026; actas pendientes de verificar) | Preprint | Simular el defecto, no el síntoma; ruido ambiental; 47 primitivas en 90 problemas | Categorías: Tabla 1 |
| J. Qi, Z. Luan, H. Zhang, S. Huang, C. Fung, Y. Tong, H. Yang, D. Qian. «Can LLMs Really Recover Microservice Failures? A Recovery-Aware Evaluation of Diagnosis-to-Action Reasoning» (R2Act). arXiv:2607.04623, 2026 | Preprint | Causa acertada en el 91,4–99,7 % frente a recuperación válida en el 36,8–60,3 % | Tabla: pendiente de verificar |

### C12.3 Literatura de mitigación

| Referencia | Estado | Qué respalda |
|---|---|---|
| J. Mace. «Generic mitigations». O'Reilly, 15-12-2020. https://www.oreilly.com/content/generic-mitigations/ | Artículo divulgativo | Mitigar antes que arreglar; rollback, upsize, drain, quarantine |

### C12.4 Herramientas de inyección

| Referencia | Estado | Qué respalda |
|---|---|---|
| Chaos Mesh (CNCF). «Basic features». https://chaos-mesh.org/docs/basic-features | Documentación | Tipos de fallo reproducibles en Kubernetes: pod, red, DNS, HTTP, estrés, E/S, reloj, kernel |

### C12.5 Documentación técnica interna

| Documento | Uso |
|---|---|
| `PLAN_P3_BENCHMARK_ORQUESTACION_INTELIGENTE.md` | Objetivo, X_k, catálogo de acciones, modos de evaluación, restricciones |
| `contracts/action-catalog.yaml` (`p3-action-catalog/0.1`) | Acciones existentes |
| `contracts/observation-contract.yaml` (`p3-observation-contract/0.1`) | Contenido de X_k y fuentes adicionales |
| `C:\phd\publications\p1\p1.md` | Escenarios P1/S1, S9, S10, S11; criterio de recuperación; servicio perdido; protocolo de run |
