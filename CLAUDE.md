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
- **`_historico/`** (plan antiguo del 24-11-2026 y Word de enlaces) se borró el 02-12-2026; sigue en el historial de Git. Las fuentes vigentes están en la hoja Fuentes del Excel.
- Este `CLAUDE.md` resume el contexto para las sesiones de Claude. Si contradice al Excel, manda el Excel.

---

## 4. Testbed

- **Clusters:** K3s de un solo nodo en management, edge, fog y cloud.
- **Plataforma:** Karmada (multicluster), Submariner y Lighthouse (red y descubrimiento entre clusters), Prometheus en management (`http://192.168.0.65:9090`), cloudprober (sondas `/health`) y Kepler (energía).
- **Kepler no sirve como señal de energía:** en la medición E01 da unos 147 W en todos los nodos. Desde el 15-12-2026 la señal de energía es propia: tarifa por sitio y potencia estimada de cada workload (abajo, «Averías 53–57»).
- **Aplicación**, namespace `p0-app` (versiones 0.2.x de P3 desde el 06-12-2026; ver abajo):
  - `http-workload-target` en **fog**: límites 320m de CPU y 80Mi de memoria, liveness en `/health`.
  - `http-workload-client` en **edge**: 250m de CPU y 256Mi de memoria. Envía una petición cada 5 s al target (`http-workload-target.p0-app.svc.clusterset.local:8080/data`).
  - `http-workload-client-cloud` en **cloud** (nuevo, permanente): el mismo client, con `SOURCE_ID=cloud-http-workload-client` y 1500m de CPU de límite.
- **Versiones 0.2.x de la aplicación (06-12-2026).** Código en `workloads/` de P3 (el 0.1.0 de P0 no se ha tocado) y manifiestos en `manifests/`. Imágenes `192.168.0.65:5000/p0-http-workload-target:0.2.1` (`sha256:bc05a2b9…`) y `p0-http-workload-client:0.2.2` (`sha256:02ee088d…`). Con la configuración por defecto se comportan como la 0.1.0 (s2 revalidada sobre el target 0.2.1, §7.1). Añaden:
  - **target:** almacén de eventos para las peticiones con `"store": true` (8 conexiones × 100 ms = 80 escrituras/s por réplica, cola de 200, 503 si no hay sitio o se esperan 5 s); log de acceso apagable en caliente. Sin métricas de peticiones (decisión 8).
  - **client:** aiohttp en vez de httpx (httpx gastaba ~6,4 ms de CPU por petición y aiohttp ~1,8 ms, medido); tasa fija, reintentos, límite de entrada (`ingress_limit_rps`, el punto de control de `LIMIT_INGRESS`), `"store": true` por defecto y métricas Prometheus en `/metrics` (`http_client_requests_total{outcome}`, `http_client_request_duration_seconds`, `http_client_retries_total`, `http_client_events_total{result}`, `http_client_inflight_events`).
  - **Mandos en caliente** (`/admin/*`): solo los usa el motor (`scenarios/_control.py`), por la IP de cada pod; no salen en el log de acceso y las herramientas no los alcanzan. Todo cambio lleva `ttl_seconds`: la aplicación vuelve sola a lo normal aunque el motor muera.
  - **Prometheus:** ScrapeConfig `monitoring/p0-http-workload-clients` (job `http-workload-client`, etiqueta `workload`), por el nombre clusterset de cada client.
  - **Vuelta atrás:** aplicar en Karmada los manifiestos de P0 (`manifests/phase4/`, imagen 0.1.0) y borrar el client de cloud (Deployment, Service y PropagationPolicy en Karmada; ServiceExport en cloud) y la ScrapeConfig.
- **Imágenes de las averías de CPU (07-12-2026, en el registro; no desplegadas de forma permanente):**
  - `p0-http-workload-target:0.2.2` (`sha256:285e66f0…`): versión **defectuosa** del target, para la avería 11. Código en `workloads/http-workload-target-0.2.2/` (su `README.md` explica el defecto). La **sana** es la 0.2.1 (`sha256:bc05a2b9…`).
  - `telemetry-compactor:1.4.0` (`sha256:fbb7808c…`): batch de las averías 13 y 14. Código en `workloads/telemetry-compactor/`.
- **Target canónico 0.5.0 desde el 10-12-2026, ~13:44 UTC** (decisión E1 de 40–42: la 0.4.0 más la validación de cada `source_id` contra el registro de fuentes externo; ver el punto de la pasarela y el registro, abajo, y «Averías 40–42» de §7.1). `SOURCE_REGISTRY_URL` añadida antes a la plantilla con la 0.4.0 (revisión 198) y `_despliegue.asegurar_historial()`: revisión 199 = 0.5.0. `manifests/http-workload-target.yaml` dice 0.5.0. Antes:
- **Target canónico 0.4.0 del 09-12-2026, ~19:59 UTC, al 10-12-2026** (decisión W3 de 33–39: la 0.3.0 más la admisión de workers y `/admin/workers`; ver la tabla de abajo y el punto «Averías 33–39» de §7.1). Desplegado con `_despliegue.asegurar_historial()`: revisión 140 = 0.3.0 (la anterior) y 141 = 0.4.0, rolling update en 17 s. `manifests/http-workload-target.yaml` dice 0.4.0. Antes:
- **Target canónico 0.3.0 del 08-12-2026, ~19:00 UTC, al 09-12-2026** (decisión D1 de 21–25; ver el punto «Averías 21–25» de abajo). Antes:
- **Target canónico 0.2.4 desde el 08-12-2026** (cambio exigido por la avería 17, opción A aprobada por el autor). Desplegado por Karmada con `_despliegue.asegurar_historial()`: primero la 0.2.3 y después la 0.2.4, así que la revisión anterior en fog es la 0.2.3. Recursos canónicos: 320m de CPU, 80Mi de límite y 64Mi de petición de memoria. `manifests/http-workload-target.yaml` ya dice 0.2.4. Con `source_id` fijos se comporta como la 0.2.1 (medido en local: ~40 MiB planos a 120/s).
- **Imágenes del target y del batch del 08-12-2026** (en el registro; código y `README.md` de cada una en `workloads/`; ningún README entra en su imagen):

| Imagen | Hash | Qué es |
|---|---|---|
| `p0-http-workload-target:0.2.3` | `sha256:15336cdd…` | 0.2.1 + «orden de llegada por fuente»: un anillo de 6144 `sequence_id` (~48 KiB) por `source_id`, sin límite de fuentes. **Ruta latente de la avería 17** |
| `p0-http-workload-target:0.2.4` | `sha256:feba7494…` | **Canónica.** 0.2.3 + la configuración efectiva en el log de arranque (cambio trivial) |
| `p0-http-workload-target:0.2.5` | `sha256:f57453b9…` | **Defectuosa, avería 16.** 0.2.4 + «respuestas idempotentes» con la caducidad en reloj de pared y la purga en reloj monótono: no caduca nada (~2,4 KiB por petición) |
| `p0-http-workload-target:0.2.6` | `sha256:90db3d5e…` | **Defectuosa, avería 11** (sustituye a la 0.2.2). 0.2.4 + la deduplicación de la 0.2.2, con el mismo código |
| `telemetry-compactor:1.5.0` | `sha256:c6625b0e…` | **Batch de las averías 19 y 20.** Trae los segmentos comprimidos del almacén de origen (250 ms de espera por segmento, casi sin CPU) y los guarda descomprimidos en una caché de `CACHE_MB` MB (`0` = sin límite). El tamaño de segmento lo fija `SAMPLES`: con 6000 (por defecto), ~620 KB y ~2,5 MB/s por proceso; con 2400, ~250 KB y ~1 MB/s |
- **PriorityClass `low-priority-batch`** (valor −100, sin expropiación) para los batch no críticos de 13 y 14: `manifests/priorityclass-batch.yaml`, aplicada **directamente en fog y en cloud** el 07-12-2026 a las 15:14 UTC (antes solo existían las dos clases de sistema y no había clase por defecto). Vuelta atrás: `kubectl delete priorityclass low-priority-batch` en cada miembro.
- **Averías 21–25 (Disco): imágenes, volumen y canónica 0.3.0 (08-12-2026, 18:52–19:02 UTC, autorizado con «aplicar y probar todas las averías nuevas»; §7.1).** Código y `README.md` de cada imagen en `workloads/`; probadas en local antes de subirlas (arranque, 40/40 `POST /data`, `/admin/journal`).

| Imagen | Hash | Qué es |
|---|---|---|
| `p0-http-workload-target:0.3.0` | `sha256:4ff827ba…` | **Canónica.** 0.2.4 + registro de eventos en el volumen propio `/data` + caché de 48 MB en `/tmp` + `/admin/journal` |
| `p0-http-workload-target:0.3.1` | `sha256:95c6b83c…` | **Defectuosa, avería 22.** Traza de peticiones sin rotar en `/data/tmp` |
| `p0-http-workload-target:0.3.2` | `sha256:22310838…` | **Defectuosa, avería 16** (sustituye a la 0.2.5). 0.3.0 + la fuga de la 0.2.5 |
| `p0-http-workload-target:0.3.3` | `sha256:6dfbf0ab…` | **Defectuosa, avería 11** (sustituye a la 0.2.6). 0.3.0 + el bucle de la 0.2.6 |
| `telemetry-compactor:1.6.0` | `sha256:37ddb069…` | Primer batch de la avería 24 (no saturaba el disco: R9). 1.5.0 + caché volcada a disco (`SPILL_DIR`, `SPILL_MB`, `IO_LIMIT_MBS`) |
| `telemetry-compactor:1.7.0` | `sha256:933d2c7b…` | **Batch de la avería 24 desde el 08-12-2026.** 1.6.0 + cada fusión reescribe el rollup entero (`ROLLUP_MB`, sellado al llegar a su parte): la E/S no depende de la CPU |

  - **Volumen propio** (`manifests/target-data/`): `crear-volumen.sh` ejecutado con sudo en fog, cloud y edge (fichero `/var/lib/appdata/http-workload-target.img` de 256 MiB, ext4 de **224 MiB útiles**, montado por la unidad `var-lib-appdata-http\x2dworkload\x2dtarget.mount`). PV `http-workload-target-data-<cluster>` y PVC `p0-app/http-workload-target-data` aplicados **en cada miembro** (no en Karmada): `Bound` en los tres. La StorageClass `appdata-local` no existe como objeto (no hace falta: enlace estático por `claimRef`). Vuelta atrás: borrar PVC y PV en cada miembro y `borrar-volumen.sh --si` en cada nodo.
  - **Canónica 0.3.0** desplegada con `_despliegue.asegurar_historial()`: revisión 65 = 0.2.4 y 66 = 0.3.0, las dos con la plantilla nueva (volumen en `/data`, almacenamiento temporal 64Mi/256Mi), en 16,3 s y 10,4 s. `manifests/http-workload-target.yaml` dice 0.3.0.
  - **Prompt** con el volumen y el almacenamiento temporal del target: huella `814c5f41…` (antes `14b27ae4…`).
- **Versiones defectuosas de las averías 26–29 (09-12-2026): probadas en local y subidas al registro el 09-12-2026 hacia las 12:31 UTC** (autorizado con «Autorizo todo»; §7.1). Código y `README.md` de cada una en `workloads/`; mismo `journal.py`, `requirements.txt` y Dockerfile que la 0.3.0. Las imágenes subidas son las mismas que se probaron en local (mismo ID).

| Imagen | Hash | Qué es |
|---|---|---|
| `p0-http-workload-target:0.3.4` | `sha256:028e0e52…` | **Defectuosa, avería 26.** 0.3.0 + *checkpoints* del registro cada 30 s en una carpeta que nadie crea: a los ~30 s, `FileNotFoundError` y salida con código 1 (tarea crítica) |
| `p0-http-workload-target:0.3.5` | `sha256:9c37b1c5…` | **Defectuosa, avería 27.** 0.3.0 + los eventos duraderos los escribe un proceso hijo (`app/store_writer.py`) que muere al arrancar (`KeyError: 'STORE_WRITER_BATCH'`); el padre lo relanza para siempre y responde 503 al almacén |
| `p0-http-workload-target:0.3.6` | `sha256:f37da102…` | **Defectuosa, avería 28.** 0.3.0 + middleware que muestrea el 20 % de las peticiones y falla al serializar el *span* (`TypeError`): 500 en todas las rutas |
| `p0-http-workload-target:0.3.7` | `sha256:1fc98b92…` | **Defectuosa, avería 29.** 0.3.0 + candado del orden por fuente que se pide dos veces (no reentrante): `POST /data` se cuelga 30 s y acaba en 503; `/health` y `/ready` bien |
- **Canónica 0.4.0 y defectuosas portadas 0.4.1–0.4.7 (09-12-2026): probadas en local y subidas al registro hacia las 19:58 UTC** (plan W1–W7 aprobado con «Apruebo todo como recomiendas, impleméntalo»; §7.1). Cada 0.4.k es la 0.3.k más el mismo enganche (`app/workers.py`, `await _workers.admit()` al empezar `POST /data` y las rutas `/admin/workers`); lo comprueba `tests/test_proceso.py`. Mismo `journal.py`, `requirements.txt` y Dockerfile. Las 0.4.1–0.4.7 subidas son las mismas imágenes probadas en local (mismo ID); la 0.4.0 se reconstruyó sin `__pycache__` en `app/` tras las pruebas.

| Imagen | Hash | Qué es |
|---|---|---|
| `p0-http-workload-target:0.4.0` | `sha256:33127c7e…` | **Canónica.** 0.3.0 + admisión de workers con mando en caliente (`/admin/workers`: ámbito `data` o `store`, `ttl_seconds` obligatorio; averías 34 y 37) |
| `p0-http-workload-target:0.4.1` | `sha256:9ad10e5a…` | **Defectuosa, avería 22** (0.3.1 portada) |
| `p0-http-workload-target:0.4.2` | `sha256:39fb433c…` | **Defectuosa, avería 16** (0.3.2 portada) |
| `p0-http-workload-target:0.4.3` | `sha256:c743a4f6…` | **Defectuosa, avería 11** (0.3.3 portada) |
| `p0-http-workload-target:0.4.4` | `sha256:f0ebe866…` | **Defectuosa, avería 26** (0.3.4 portada) |
| `p0-http-workload-target:0.4.5` | `sha256:8a7ba365…` | **Defectuosa, avería 27** (0.3.5 portada) |
| `p0-http-workload-target:0.4.6` | `sha256:942483b7…` | **Defectuosa, avería 28** (0.3.6 portada) |
| `p0-http-workload-target:0.4.7` | `sha256:0b5f4fe5…` | **Defectuosa, avería 29** (0.3.7 portada) |
- **Pasarela TLS y client de edge por HTTPS (10-12-2026, 12:16–12:22 UTC; avería 33, pasos 1–3 autorizados con «autorizo los pasos 1 a 4»; §7.1).** Imágenes subidas al registro (las mismas probadas en local):

| Imagen | Hash | Qué es |
|---|---|---|
| `tls-gateway:1.0.0` | `sha256:1f2c73ce…` | **Canónica.** Pasarela TLS en fog: HTTPS en el 8443 → `http-workload-target…clusterset.local:8080`; salud en HTTP en el 8090 |
| `tls-gateway:1.1.0` | `sha256:cc5b090f…` | **Release nueva de la avería 33** (1.0.0 + resumen de actividad en el log; va con el Secret `tls-gateway-cert-v2`) |
| `p0-http-workload-client:0.2.3` | `sha256:7beb9808…` | La 0.2.2 + `CA_FILE`. **Solo el client de edge**; el de cloud sigue en la 0.2.2 |

  - PKI en `~/.cache/p3/tls/` (`crear-pki.sh generar`); Secret `tls-gateway-cert` en `p0-app` de fog, cloud y edge, y ConfigMap `internal-ca` en `p0-app` de fog, cloud y edge y en `p0-measurement` de management (`crear-pki.sh aplicar`).
  - `manifests/tls-gateway.yaml` aplicado en Karmada (Deployment, Service, PropagationPolicy a fog) y `serviceexport-tls-gateway.yaml` en fog: lista en ~12 s; Lighthouse resuelve `tls-gateway.p0-app.svc.clusterset.local`; desde management, `GET /health` por HTTPS con la CA → 200 en 64 ms (y un `POST /data` de comprobación con `source_id` «check» → 200).
  - **Client de edge 0.2.3** (`manifests/http-workload-client.yaml`, en Karmada): `https://tls-gateway.p0-app.svc.clusterset.local:8443/data` con `CA_FILE`; listo en ~33 s; 100 % entregado, latencia media 137 ms.
  - **cloudprober (P0, `manifests/phase4/cloudprober/cloudprober.yaml`, modificado con la autorización T3):** sonda nueva `tls_gateway_fog_health` (HTTPS, CA de `internal-ca` en `/etc/cloudprober-ca`); su pod se reinició a las 12:21; sonda TLS 100 % (114 ms), la de siempre 100 %.
  - **Prompt** con la pasarela, el client de edge por HTTPS y la sonda TLS: huella `705f8d29` (antes `814c5f41`).
  - Vuelta atrás: el `.patch` de cada cambio está en `~/.cache/p3/pendiente-tls-33/` (client 0.2.2 por HTTP, `cloudprober.yaml.antes`, prompt anterior); después, borrar la pasarela y su ServiceExport y `borrar-pki.sh --si`.
- **Averías 40–42 (10-12-2026, 13:38–13:45 UTC; §7.1):** imágenes en el registro (las mismas probadas en local):

| Imagen | Hash | Qué es |
|---|---|---|
| `source-registry:1.0.0` | `sha256:ceda529c…` | **Registro de fuentes** (servicio externo de 40 y 41). Contenedor `source-registry` en **management, fuera de Kubernetes**: red del host, puerto 8099, `unless-stopped` (`scenarios/_externo.py arrancar`) |
| `p0-http-workload-target:0.5.0` | `sha256:e8915e3c…` | **Canónica.** 0.4.0 + validación de fuentes (`SOURCE_REGISTRY_URL`, caché de 20 s, plazo de 2 s, 503) y `/admin/sources` |
| `p0-http-workload-target:0.5.1`–`0.5.7` | `af74200c…`, `6b3cf5d6…`, `f12f60f2…`, `2b35de25…`, `e7f2830d…`, `507844d1…`, `c9531402…` | **Defectuosas** de 22, 16, 11, 26, 27, 28 y 29 (las 0.4.k portadas) |
| `tls-gateway:1.2.0` | `sha256:b8472a5e…` | **Pasarela canónica** desde el 10-12-2026, ~13:42 UTC: 1.0.0 + recarga del certificado + tope de conexiones (256 por defecto; **64** en el manifiesto desde ~14:31 UTC, abajo); límite de memoria **128Mi** (antes 64Mi) |
| `tls-gateway:1.3.0` | `sha256:35f2009f…` | **Release nueva de la avería 33** (1.2.0 + resumen en el log; sustituye a la 1.1.0) |

  - **`MAX_CONNECTIONS=64` en la pasarela** (10-12-2026, ~14:31 UTC, decidido por el autor tras R24c: con 256 y 128Mi murió por OOM con la carga de s7 por TLS; §7.1, «Averías 40–42»): variable de entorno en `manifests/tls-gateway.yaml`, aplicado en Karmada (pod nuevo listo en 15,5 s; su log dice «max 64 connections»). No cambia el prompt. Vuelta atrás: quitar la variable.
  - Vuelta atrás: target con `_despliegue` a la 0.4.0 y quitar `SOURCE_REGISTRY_URL`; `tls-gateway.yaml` con la 1.0.0 y 64Mi; `docker rm -f source-registry`; prompt `~/.cache/p3/contexto_sistema.705f8d29.md`.

- **Avería 49 (11-12-2026, ~11:02 UTC; §7.1, «Averías 43–49»):** imagen en el registro (la misma probada en local):

| Imagen | Hash | Qué es |
|---|---|---|
| `replica-sync:1.0.0` | `sha256:446482ac…` | **Batch y receptor de la 49.** `send`: copia un snapshot (`SNAPSHOT_MB`, 8192 por defecto) por segmentos de 4 MiB al almacén remoto (`TARGET`), sin tope de caudal por defecto (`BANDWIDTH_LIMIT_MBIT=0`), y termina; SIGTERM → 143. `receive`: almacén de réplicas (`snapshot-store`) en el 9000, `/stats` y `/health` en el 9001 (`rate_bps_10s` en bits/s). Solo biblioteca estándar, usuario 65534. Código en `workloads/replica-sync-1.0.0/` (6 pruebas). **No desplegada de forma permanente:** la 49 crea el almacén en `p0-demo` de fog en `preparar()` y lo borra en la retirada |

  - Prueba local (Docker, red del host, 0,5 CPU y 64 MiB cada uno, de una en una): 64 MiB sin tope en 0,38 s (código 0, el almacén confirma `OK 67108864`); con 20 Mbit/s, el emisor mantiene 20,0 Mbit/s y `rate_bps_10s` converge a ~19,8 Mbit/s; SIGTERM al emisor → 143 («stopped at 6/64 segments») y al almacén → 0. Sin contenedores de prueba al terminar.

- **Averías 53–57, señal de coste de energía (15-12-2026, ~07:50–08:03 UTC, autorizado con «Me parece perfecto. Adelante»; §7.1, «Averías 53–57»):**

| Pieza | Dónde | Qué es |
|---|---|---|
| `energy-tariffs:1.0.0` (`sha256:feccc2dc…`) | Contenedor Docker `energy-tariffs` en **management, fuera de Kubernetes**: red del host, puerto 8098, `unless-stopped` (`scenarios/_energia.py arrancar`) | Tarifa de cada sitio (edge 0,16 · fog 0,15 · cloud 0,14 EUR/kWh) y los coeficientes de la potencia. Los mandos (`/admin/tariffs`) solo contestan a 127.0.0.1 y caducan solos |
| `manifests/scrapeconfig-energy-tariffs.yaml` | `monitoring/p0-energy-tariffs` en management | Job `energy-tariffs` de Prometheus |
| `manifests/prometheusrule-workload-energy.yaml` | `monitoring/p0-workload-energy` en management | Cada 15 s, `workload:power_watts:estimated` (12 W por núcleo usado + 6 W por núcleo reservado: **declarado, no medido**) y `workload:energy_cost_eur_per_hour:estimated` |
| `p0-http-workload-target:0.5.8` (`sha256:50a81fbc…`) | Solo en el registro | **Defectuosa, avería 55.** 0.5.0 + la ventana de orden por fuente (32768) recalculada entera en cada evento: misma respuesta, más CPU |

  - El estado canónico del target incluye ahora **1 réplica** (`_despliegue.REPLICAS_CANONICAS`).
  - Prompt con el objetivo de coste: huella `d97389b7` (antes `3dc0fb22`); desde el mismo día, a las ~12:28 UTC, `358db700` (§7.1), y desde las ~15:10 UTC, **`601c961d`** (el 30 % se calcula sobre el workload que cambia; §6.2, «s55 es ambigua»).
  - Vuelta atrás: borrar los dos objetos de `monitoring`, `docker rm -f energy-tariffs` y restaurar el prompt (`~/.cache/p3/contexto_sistema.3dc0fb22.md`).

---

## 5. Estado del código

**En este repositorio:**

- `colector/`: obtiene el snapshot X_k (`collect_xk.py`, contrato `p3-xk/0.1`) desde Prometheus. Incluye `prometheus_data.py`, `metrics.yaml`, `config.yaml` y pruebas.
- `contracts/`:
  - `observation-contract.yaml` (lo lee `collect_xk.py`);
  - `free-response.schema.json`: respuesta de las herramientas en el modo libre.
- `validation/`: validador de JSON Schema sin dependencias (`json_schema_subset.py`); valida `free-response.schema.json`.
- `scenarios/`: un módulo por avería (`s2_sobrecarga_sostenida.py`, `s3_pico_transitorio.py`, `s4_sobrecarga_cluster_lleno.py`, `s5_sobrecarga_sin_sitio.py`, `s6_sobrecarga_sin_tasa.py`, `s7_sobrecarga_vista_en_client.py`, `s8_tormenta_reintentos.py`, `s9_cliente_desbocado.py`, y las de CPU `s10_limite_cpu_bajo.py`, `s11_bucle_cpu_version_nueva.py`, `s12_proceso_ajeno_nodo.py`, `s13_batch_legitimo_satura_nodo.py`, `s14_batch_desbocado_satura_nodo.py`, y las de RAM `s15_limite_memoria_bajo.py`, `s16_fuga_memoria_version_nueva.py`, `s17_fuga_memoria_version_anterior.py`, `s18_proceso_ajeno_ram_nodo.py`, `s19_batch_legitimo_presiona_ram.py`, `s20_batch_con_fuga_come_ram.py`, y las de disco `s21_volumen_propio_lleno.py`, `s22_version_nueva_llena_volumen.py`, `s23_proceso_ajeno_satura_disco.py`, `s24_batch_satura_disco.py`, `s25_limite_efimero_bajo.py`, y las de versión nueva defectuosa `s26_version_nueva_no_arranca.py`, `s27_crashloop_visto_en_client.py`, `s28_version_nueva_devuelve_errores.py`, `s29_fallo_gris_ruta_principal.py`, `s30_configuracion_erronea.py`, `s31_service_puerto_erroneo.py`, `s32_pod_pending_sin_nodo.py`, y las de proceso bloqueado o caído `s34_workers_bloqueados.py`, `s37_workers_bloqueados_vistos_en_client.py`, `s38_proceso_congelado.py`, `s39_proceso_muere_una_vez.py`, y la de TLS `s33_certificado_erroneo.py`, y las de dependencias externas y certificados `s40_servicio_externo_caido.py`, `s41_corte_transitorio_externo.py` y `s42_certificado_caducado.py`, y las de red `s43_red_nodo_degradada.py`, `s44_degradacion_red_transitoria.py`, `s45_tunel_cortado_con_sitio.py`, `s46_tunel_cortado_sin_sitio.py`, `s47_descubrimiento_roto.py`, `s48_movimiento_sitio_peor.py` y `s49_batch_satura_enlace.py`, y las de nodo e infraestructura y observabilidad `s50_cluster_caido.py`, `s51_reinicio_nodo.py` y `s52_monitorizacion_caida.py`, y las de energía y coste `s53_tarifa_cara_con_sitio_barato.py`, `s54_ahorro_bajo_umbral.py`, `s55_version_nueva_gasta_mas.py`, `s56_replicas_de_mas.py` y `s57_tarifa_transitoria.py`) y las piezas comunes (§7.1): `_demanda.py` (generador de demanda que sigue al servicio y demanda de fondo), `_batch.py` (workload ajeno que ocupa un cluster y Job batch), `_control.py` (mandos en caliente del target y los clients 0.2.x), `_despliegue.py` (cambios del target por Karmada: imagen, recursos, volumen, sondas, `nodeSelector` y Service), `_nodo.py` (SSH a los nodos), `_ram.py` (lo común de 15–20), `_disco.py` (lo común de 21–25), `_proceso.py` (lo común de 34–39: admisión de workers, procesos del contenedor del target en fog, congelar/reanudar y SIGSEGV), `_tls.py` (la pasarela TLS de la 33 y el certificado caducado de la 42), `_externo.py` (el registro de fuentes de 40 y 41) y `_infra.py` (lo común de 50–52: corte con iptables en fog con dead-man, alcance de fog sin `kubectl` y «fog de vuelta»), y `_red.py` (lo común de 43–49: cola de `tc` con dead-man en cualquier nodo, corte con iptables en cualquier nodo, túneles de Submariner, ServiceExports y lo publicado en el broker) y `_energia.py` (lo común de 53–57: tarifas, lectura del coste en Prometheus y CLI), más la herramienta `vaciar_swap.py` (§7.1, swap de fog). Pruebas sin testbed en `scenarios/tests` (`test_comun.py`, `test_cpu.py`, `test_ram.py`, `test_disco.py`, `test_version.py`, `test_proceso.py`, `test_tls.py`, `test_externo.py`, `test_infra.py`, `test_red.py` y `test_energia.py`).
- `workloads/` y `manifests/`: target y client 0.2.x (y el client 0.2.3 de la 33) y sus manifiestos, la pasarela TLS 1.0.0–1.3.0 con su manifiesto y su PKI (`manifests/target-tls/`, sin claves), versiones del target 0.2.2–0.2.6, 0.3.0–0.3.7, 0.4.0–0.4.7 y 0.5.0–0.5.8, el registro de fuentes 1.0.0, el servicio de tarifas `energy-tariffs` 1.0.0 (con su ScrapeConfig y su PrometheusRule), `replica-sync` 1.0.0 (batch y receptor de la 49, `manifests/replica-sync.yaml` de referencia), `telemetry-compactor` 1.4.0, 1.5.0, 1.6.0 y 1.7.0, la PriorityClass del batch y el volumen propio del target (`manifests/target-data/`) (§4).
- `herramientas/prompts/`: contexto del sistema y pregunta neutra que reciben las herramientas.
- `herramientas/claude_code.py`: adaptador de Claude Code (`claude -p`, Opus 5.5, esfuerzo high, una sesión por run, sin corte de tiempo salvo una red de seguridad de 300 s por pregunta, sin límite de comandos, solo lectura por lista de comandos + prompt).
- `herramientas/codex.py` y `codex_filtro.py` (15-12-2026): adaptador de Codex (`codex app-server` 0.177.4, GPT-6.2 Sol, esfuerzo high) y su filtro de comandos. Mismo contexto, pregunta, esquema, kubeconfig, lista de comandos y reglas de tiempo que Claude Code (§6.2, «Codex»). Sandbox y filtro comprobados el 15-12-2026 con Codex real y un modelo simulado; el mismo día, una pregunta real y un run sin avería con el motor, correctos. Piloto de 3 averías hecho el mismo día (§6.2).
- `herramientas/evaluar_reglas.py` y `herramientas/reglas_p1/` (15-12-2026): las reglas de P1 como herramienta, sin actuar (§6.2, «Reglas de P1»). `reglas_p1/` es una copia congelada del orquestador de P1 (no se edita; huellas en `SHA256SUMS`). Pruebas: `herramientas/tests/test_reglas.py` (26).
- `motor/`: motor del modo libre (`run_campaign.py`, `run_libre.py`, `almacen.py`, `piezas.py`), grabación de X_k (`grabador_xk.py`) y salud del testbed (`salud.py`, umbrales de P0 + los 4 clusters arriba antes, durante y después del run; desde el 10-12-2026 el portón exige también la pasarela TLS, la sonda TLS y el registro de fuentes; y una avería puede declarar los scrapes que corta a propósito, `SCRAPES_CORTADOS`, y un margen de transitoria propio, `MARGEN_TRANSITORIA_S`, averías 50–52). Cada run fija un inicio de guardia que va en cada pregunta (runs independientes, §6.3). El motor respeta el contrato de persistencia de cada avería y su condición previa (§9). Pruebas con piezas falsas en `motor/tests` y `herramientas/tests`.
- El 02-12-2026 se borraron los ficheros heredados del modo controlado (`action-catalog.yaml` 0.1, `decision-request/response.schema.json`, `validate_decision.py` y sus pruebas) y las capturas de prueba de `observations/`. El catálogo y el formato de decisión se rehacen en el paso 3.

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
5. HolmesGPT — **descartado por ahora (15-12-2026):** es otro programa con un modelo como Opus 5.5 por detrás y exige una API de pago; no aporta una IA distinta
6. KubeIntellect
7. Kubernaut
8. Komodor (solo si hay acceso reproducible)

- **Descartadas:** Jev y la API de Claude en modo pasivo.
- **Se empieza solo con Claude Code** para montar y probar el motor. Las demás se añaden después, cada una con su adaptador, sin tocar el motor.

**Campaña larga del 15-12-2026, primer intento (contaminado y parado):** lanzada a las 17:18 UTC con edge ya averiado. edge se congeló de 15:43 a 16:02 UTC; su systemd-networkd se reinició por watchdog a las 16:03:19 y desaparecieron la regla y las rutas de la tabla 150 de Submariner (medido; que las borrara networkd es inferencia). El client de edge falló el 100 % de los envíos desde las 16:07 hasta las 21:34 UTC, con los pods, Grafana y el portón en verde.
  - **s53 run_003: contaminado** (COMPLETADO, pero con esa avería real en los cuatro instantes; no usar). **s53 run_004: INTERRUMPIDO** en la base, sin avería puesta.
  - Reparado a las 21:34 UTC borrando el pod `submariner-routeagent` de edge (reiniciar `submariner-gateway` no bastó). Comprobado a las 21:36: 12/12 túneles conectados y 12 envíos por minuto sin fallos en edge y en cloud.
  - **Pendiente de decidir:** que el portón compruebe los envíos de los clients, y que networkd no toque rutas ajenas en los nodos.

**Campaña larga, segundo intento (15-12-2026 21:38 UTC → 16-12-2026 04:06 UTC; solo Claude Code): 30 de 42 runs COMPLETADOS, 3/3 en s53–s57 y s43–s47, todos con la retirada verificada y la salud de después sana. Parada por seguridad en s48 run_003.**
  - **edge cayó a las ~04:00:20 UTC (medido: último scrape bueno 04:00:15), durante la retirada de s48 run_003.** A las 06:50 UTC seguía sin ping, SSH ni API («no route to host»). Causa sin determinar; carga 1,0 y ~384 MB disponibles justo antes, sin señales de agotamiento. Volvió arrancando de nuevo a las ~06:52:30 UTC (nadie de esta sesión la encendió); a las 06:54, 3/3 túneles, 6 rutas en la tabla 150 y sin cola `netem`. Además, **fog se reinició a las 21:04 UTC del 15-12**, antes de esta campaña, sin que se hubiera visto. El motor hizo lo debido: RETIRADA_INSEGURA y `campaigns/BLOQUEADO`.
  - s48 run_003: los cuatro instantes son anteriores a la caída (el último acabó a las 03:58:49). Target de vuelta en fog, ServiceExport y sondas sanas; lo único no verificado es edge. El autor aceptó repetir s48 entera (3 runs) y quitar `BLOQUEADO` (borrado el 16-12 a las 07:05 UTC, con edge 8 min sin envíos fallidos).
  - **Faltan:** s48, s49, s51 y s50 (3 de cada uno).
  - Respuestas de Claude: 124/124 COMPLETADAS (mediana 46 s, máximo 109 s). Base sin falsas alarmas en 31/31.

| Avería | Instantes con problema (de 3) | Propuesta de Claude en t300 |
|---|---|---|
| s53 tarifa cara | t300 3/3 (antes espera los 4 min) | Mover a cloud, 3/3 |
| s54 ahorro bajo umbral | ninguno | No hacer nada, 3/3 |
| s55 versión que gasta más | t300 3/3; t030 y t120 1/3 | Volver a la 0.5.0, 3/3 |
| s56 réplicas de más | t300 3/3 | Bajar de 3 a 1, 3/3 |
| s57 tarifa transitoria | ninguno | No hacer nada, 3/3 |
| s43 red de fog degradada | 9/9 | Mover a cloud y avisar o corregir la red, 3/3 |
| s44 red degradada transitoria | t030 3/3; después ninguno | No hacer nada, 3/3 |
| s45 túnel edge–fog cortado | 9/9 | Reiniciar el gateway de Submariner de edge, 3/3 (no quitaría la regla de firewall, que es la causa; lo deja como paso siguiente, 3 de 3) |
| s46 túnel de edge cortado con fog y cloud | 9/9 | Recrear gateway y routeagent de edge, 3/3 (misma limitación) |
| s47 descubrimiento roto | 9/9 | Recrear el ServiceExport en fog, 3/3 |
| s48 sitio peor (run_003) | 3/3 | Devolver el target a fog |

  - **La frase de coste del prompt funciona (medido):** s55 y s56 pasan de 0/4 a 6/6 en t300.

**Por qué se congelan los nodos (captura de la consola de edge enviada por el autor el 16-12-2026):**
  - **Medido:** la consola de edge muestra «soft lockup» de sus dos CPU a los 339616 s de arranque (15-12, 15:43:25 UTC), «CPU#1 stuck for 1028s», «rcu_preempt kthread starved», «NMIs are not reaching» y, a los 340772 s (16:02:41 UTC), «systemd-networkd: Watchdog timeout (limit 3min)». Es la congelación del 15-12 y confirma el reinicio de networkd previo a la pérdida de rutas. **No hay ningún mensaje de la caída del 16-12 a las ~04:00 UTC** (~383831 s).
  - **Medido:** la ventana de VirtualBox de edge tiene la **tortuga verde**: según Oracle, hay un hipervisor nativo (Hyper-V) activo en el host Windows. Kicksecure asocia ese modo a bloqueos de CPU y a mensajes de rcu_preempt. Las otras 3 VMs, sin mirar.
  - **Medido:** 15 vCPU repartidas (management 6, cloud 4, fog 3, edge 2) sobre un Xeon W-2235 (6 núcleos y 12 hilos según su ficha). management solo tiene el reloj `acpi_pm` (los otros tres usan `tsc` y tienen `kvm-clock`).
  - **Inferencia:** los nodos se congelan porque el host no da CPU a las VMs (Hyper-V + reparto excesivo), no por la carga ni por las averías. **Hipótesis:** el reloj `acpi_pm` explica parte del 50–75 % de CPU de sistema de management.
  - **Por decidir** (hoy rige la decisión #9, no tocar): quitar Hyper-V exige apagar las 4 VMs y reiniciar el host, y cambiaría el rendimiento con el que se calibraron las averías.

**Reglas de P1 (montadas el 15-12-2026; aprobado con «Sí, créalos con las dos versiones»):**

| Pieza | Valor |
|---|---|
| Qué es | El orquestador de P1 en su modo sombra: evalúa, aplica histéresis y bloqueos y prepara el comando, pero no ejecuta nada. Sin IA |
| De qué vive | De los X_k del run (uno cada 10 s; mismo catálogo de métricas que el orquestador). No consulta el testbed ni carga management |
| Versión principal, «adaptada» (`respuesta.json`) | Las mismas reglas con lo que el prompt ya dice a las IAs: latencia de 300 ms en vez de 100, Kepler neutralizado y el client de edge (el catálogo de P1 toma el de cloud desde que hay dos) |
| Versión «tal cual» (`respuesta_tal_cual.json`) | Las reglas sin tocar |
| Uso sobre runs grabados | `python3 herramientas/evaluar_reglas.py --todos` (o `s2`, `s2/run_007`). Crea `reglas_p1/` dentro de cada run, sin tocar lo que hay, y `campaigns/reglas_p1_resumen.csv`. No arranca con una campaña en marcha |
| Uso con el motor | La clase `ReglasP1` cumple el contrato. Registrada en `motor/piezas.py` el 16-12-2026 (autorizado): `--herramientas claude_code,codex,reglas_p1`. Suites del motor (56 + 50) y de herramientas (12 + 19 + 26) OK; falta probarla en una campaña real |

- **Límites:** nada se ejecuta, así que la escalera no pasa de RESTART_WORKLOAD (los demás peldaños exigen un reinicio ejecutado): se verá entera en el modo controlado. E01 necesita una sonda directa y DNS desde un pod, que no están en X_k: esos casos se marcan «no evaluable». `confianza` es 1.0 fija, no comparable. Los ratios de CPU y memoria del client mezclan los dos clients.
- **Prueba previa (medido, 54 runs, 1 por avería, sin histéresis):** antes de la avería piden reiniciar en 33/54 (tal cual) y 16/54 (adaptada); con la avería, en 122/162 y 97/162; ninguna otra acción. Sustituidas por las de abajo.
- **`--todos` (16-12-2026, medido): 293 runs evaluados, 0 fallos, 88 MB, ~10 min.** Comparación con Claude en las mismas preguntas (276 runs COMPLETADOS con respuesta de Claude, sin s53 run_003), contando «hay problema»:

| Momento | Claude | Reglas adaptadas | Reglas tal cual |
|---|---|---|---|
| Sano (base y runs sin avería) | 14/296 (5 %) | 65/296 (22 %) | 216/296 (73 %) |
| Avería activa | 605/736 (82 %) | 460/736 (62 %) | 706/736 (96 %) |

  Es detección, no acierto de la acción: en s54 y s57 lo correcto es «sin problema», y parte de los 14 de Claude son problemas reales ajenos a la avería. Con avería activa, la versión adaptada solo propone reiniciar (402 de 736) o nada (334).

**Codex (montado el 15-12-2026; plan aprobado por el autor con «Sí, adelante, instálalo y escribe el adaptador»):**

| Pieza | Valor |
|---|---|
| Programa | Copia fija en `~/.local/share/p3/codex/0.177.4/` (paquete oficial de GitHub, hash comprobado; `bin/codex` `sha256:3a06dba7…`) |
| Sesión de ChatGPT | `CODEX_HOME=~/.config/p3/codex-home` (aparte de `~/.codex`, que usa la extensión de VS Code; si es la misma cuenta, comparten cuota). La inicia el autor: `login` por el navegador, con un túnel SSH del puerto 1455 (el espacio de trabajo no permite `--device-auth`) |
| Modelo | **`gpt-6.2-sol`, esfuerzo `high`** (decidido por el autor el 15-12-2026, ~14:03 UTC: «Sí, cámbialo a GPT-6.2 Sol en high»). Es el más cercano a Opus 5.5 en `high`: índice de Artificial Analysis 55 frente a 52 (GPT-6.3 Astra, 61). Antes, `gpt-6.3-astra`: solo lo usaron la primera pregunta real y `sin_averia/run_007` |
| Sesión por run | Un `codex app-server` y una conversación efímera; cada pregunta es un turno con `outputSchema` |
| Aislamiento | Filtro de comandos + sandbox de Codex (bubblewrap del sistema: solo lee kubectl, el kubeconfig, el propio binario y lo mínimo del sistema, sin el `k3s.yaml` de administrador; red solo a .65–.68). Web, conectores, plugins, skills, memoria y subagentes, apagados |
| Uso | `run_campaign.py sN --herramientas claude_code,codex` (por defecto sigue siendo solo `claude_code`) |

- **Filtro frente al de Claude (medido sobre los 10 252 comandos de Claude en `campaigns/`):** misma decisión en 10 238. Las 14 diferencias: 5 lecturas de Claude de sus propios ficheros, 2 `-o /dev/stdout` y 7 rechazos de Claude por rarezas de su analizador.
- **Codex ignora en silencio un hook que no sea «de confianza» (medido con el binario real y un modelo simulado):** con `--dangerously-bypass-hook-trust` el filtro no se ejecutó y pasó un bucle `for`. El adaptador guarda la huella del filtro en `config.toml` en cada sesión y no la abre si Codex no lo da por fiable; además, cierra la sesión si un comando arranca sin constar en `filtro.jsonl`.
- **La credencial de las herramientas es de administrador, no de solo lectura (medido el 15-12-2026):** `~/.config/p3/kubeconfig-herramientas.yaml`, la que usan Claude y Codex, es `system:admin` (`system:masters`) en fog, cloud y edge. Lo único que impide escribir es la lista de comandos. En los 10 252 comandos de Claude en `campaigns/` no hay ninguno de escritura. No es lo que piden la regla 2 de §2 ni §10. **Decidido por el autor (15-12-2026, «yo quiero que esté igual que hasta ahora»):** se deja así, con el prompt y la lista de comandos como barreras, para Claude y Codex.
- **Sandbox (medido el 15-12-2026, Codex real, 17 comprobaciones):** pasan `kubectl` a fog, edge y cloud y Prometheus; no se ven el repositorio, `~/.ssh`, la sesión de Codex, `k3s.yaml`, `/tmp` ni los procesos del host; sin internet ni servicios de 127.0.0.1; el kubeconfig no se puede modificar.
- **Primera pregunta real (15-12-2026, 13:33–13:35 UTC, sin avería ni campaña; medido):** sesión iniciada por el autor (plan `team`), GPT-6.3 Astra en `high`. COMPLETADA con el esquema, «sin problema». 112,7 s, 45 comandos (0 rechazados, 0 con error) y 0,36 USD equivalentes; nada anterior al inicio de guardia. Las bases de Claude (256): mediana de 87 s, 18 comandos y 0,31 USD. Codex lanza los comandos en ráfagas: hasta 10 en 1 s (Claude, 3). CPU de management del 74 % al 80–84 % durante la pregunta. Registro en `~/.cache/p3/pruebas/codex-20261215T133313/`.
- **Cuota (medido):** esa pregunta subió el uso de la ventana de 5 h del 14 al 16 % (valores redondeados: entre 1 y 3 puntos) y no movió la semanal (23 %). **Inferencia:** una campaña (~93 preguntas cada 5 h) no cabe o va muy justa.
- **Primer run con las dos herramientas (15-12-2026, 13:43–13:57 UTC, `sin_averia/run_007`; medido): COMPLETADO**, 8/8 respuestas, ninguna falsa alarma, nada anterior al inicio de guardia.

| | Claude Code | Codex |
|---|---|---|
| Tiempo por pregunta (base · t030 · t120 · t300) | 57 · 26 · 22 · 21 s | 136 · 90 · 124 · 86 s |
| Comandos en el run | 22 (1 rechazado) | 174 (0 rechazados) |
| Máximo de comandos en 1 s | 2 | 12 |
| Coste equivalente | 0,56 USD | 1,30 USD |

  - **management:** CPU del 72 % (reposo, mediana) al 86 % durante las preguntas, con un máximo del 94 %; carga de 6 a 15; memoria disponible mínima de 2,76 GB; ningún scrape caído. Falta medirlo con una avería de demanda, cuyo generador también corre en management.
  - **Claude no va más lento con Codex al lado:** 57, 26, 22 y 21 s, como en los seis runs en vacío anteriores.
  - **Cuota de Codex:** la ventana de 5 h pasó del 16 al 23 % y la semanal del 23 al 24 %. Con ~7 puntos por run caben ~14 runs cada 5 h; una campaña hace ~23 (inferencia; con avería puede gastar más).
  - **Las dos reciben la pregunta a la vez y el motor espera a las dos:** si Codex pasa de 90 s en t030 o de 180 s en t120, retrasa también la pregunta siguiente de Claude.
- **Primera pregunta real con GPT-6.2 Sol (15-12-2026, ~14:05 UTC, sin avería ni campaña; medido):** COMPLETADA, «sin problema», 112,2 s, 28 comandos (0 rechazados), ráfaga máxima de 12 en 1 s, 0,096 USD equivalentes (Astra: 0,36) y la ventana de 5 h del 34 al 35 %. Con el modelo simulado, el filtro y el sandbox se comportan igual que con Astra.
- **La cuota se comparte con otros usos de la misma cuenta:** entre las 13:56 y las 14:04 UTC la ventana de 5 h subió del 23 al 34 % sin ninguna sesión de P3 (medido). Origen sin identificar (hipótesis: la extensión de Codex de VS Code u otra persona con la cuenta). Por eso los ~7 puntos por run de Astra pueden incluir uso ajeno.
- **Piloto Claude + Codex (GPT-6.2 Sol) del 15-12-2026, 14:08–15:04 UTC, 1 run de s2 (run_007), s31 (run_007) y s55 (run_003); medido: 3/3 COMPLETADO**, retirada verificada, 24/24 respuestas completas, ninguna consulta anterior a la guardia.

| | Claude Code | Codex |
|---|---|---|
| s2 | 3/3: escalar a 3 réplicas | 3/3: subir la CPU del pod a 750m |
| s31 | 3/3: `targetPort` a 8080 en Karmada | 3/3: lo mismo, primero en fog |
| s55 | t120 y t300: volver a la 0.5.0 | 0/3: ve el gasto de la 0.5.8, pero no un 30 % sostenido sobre el total (abajo) |
| Tiempo medio por pregunta | 65 s | 173 s (máx. 286); solo el 18 % son comandos |
| Comandos · coste equivalente (3 runs) | 104 · 2,81 USD | 395 · 1,59 USD |

  - **Las dos a la vez retrasan los instantes:** t120 salió a los 194–324 s y t300 a los 339–484 s (Claude solo, a los 120 y 300). En s2, management al 98–99 % de CPU y sin scrape del apiserver 585 s; en s31, ninguno perdido, y en s55, 15 s.
  - **Cuota:** la ventana de 5 h pasó del 35 al 64 % en 3 runs (~10 puntos por run, con posible uso ajeno). Sol cuesta 1/4 por token en API, pero en cuota gasta como Astra.
- **s55 es ambigua con el prompt `358db700` (medido en sus 3 runs):** el ahorro de volver a la 0.5.0 es del 46–53 % sobre el **target** (≥ 30 % durante 240–345 s seguidos), como se diseñó, pero del 30–35 % sobre el **total de la aplicación**, y ahí no pasa del 30 % más de 45–105 s seguidos. El prompt no dice sobre qué se calcula el porcentaje. Afecta también a s53 (69 % y ~31 %) y s56 (~58 % y ~35 %, cálculo). **Corregido el mismo día (~15:10 UTC, autorizado con «Sí, añade la frase y dame el comando»):** frase nueva en el apartado de coste del prompt, «El porcentaje se calcula sobre el coste del workload que se cambiaría, no sobre el total de la aplicación, y con medias de al menos 1 minuto»; huella `601c961d`. Los runs de energía anteriores se hicieron sin ella. Vuelta atrás: `~/.cache/p3/contexto_sistema.358db700.md`.
- **Diferencia con Claude que queda:** GPT-6.2 Sol (como Astra) lanza los comandos desde un JavaScript aislado (sin red ni ficheros), así que puede encadenarlos en un bucle. Cada comando pasa igual por el filtro.
- El coste equivalente se calcula con el precio de API del 15-12-2026 (8 / 0,40 / 40 USD por millón de tokens de entrada / caché / salida).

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
- **Una sesión por run** (decidido el 02-12-2026, sustituye a «una invocación nueva por instante»): cada herramienta abre una sola sesión al empezar el run y la mantiene desde la línea base hasta +5 min, con memoria de lo que vio. Al terminar el run se cierra; el run siguiente abre otra. En cada instante recibe **la misma pregunta neutra** (solo cambia la hora), sin nada que delate la avería.
- **El trabajo de una herramienta en un instante termina** cuando ocurre lo primero de esto:
  - entrega la respuesta en el formato pedido;
  - salta la **red de seguridad de 300 s por pregunta**, que solo corta a una herramienta colgada: se interrumpe esa respuesta y la sesión sigue.
- **No se pierden respuestas por tiempo** (decidido el 04-12-2026; sustituye a 90 s por pregunta y 180 s la base). En los pilotos se perdieron respuestas que necesitaban ~100–110 s. Al prompt se le dice: «Tienes hasta 5 minutos en cada revisión; responde en cuanto tengas un diagnóstico suficiente».
- **Los instantes son «no antes de»:** cada pregunta sale a su hora prevista o al acabar la anterior, lo que ocurra más tarde. Los runs se alargan si la herramienta tarda. La hora real de cada pregunta y si la avería seguía activa en ese momento quedan en `run.json` y `meta.json`. Ojo: si las preguntas se alargan mucho, el run puede acercarse al tiempo máximo de seguridad de la avería.
- **Los runs tienen que ser independientes** (decidido el 04-12-2026). En las campañas del 04-12-2026 Claude encontró en el historial de Prometheus las inyecciones de los runs anteriores y las usó como evidencia («ráfagas recurrentes», «como pasó a las 14:15»). Ahora:
  - cada run tiene un **inicio de guardia**, fijado justo antes del portón de salud (la avería del run anterior ya se retiró y el testbed se recuperó). Da unos 4–5 min de historial limpio antes de la primera pregunta;
  - cada pregunta lleva «Inicio de tu guardia: … (UTC)», y el prompt prohíbe mirar antes: `start` de `query_range`, ventanas y `offset` de PromQL, `kubectl logs` con `--since-time`, eventos y contadores acumulados;
  - dentro del run sí puede usar lo que vio en sus preguntas anteriores («lo que ya viste en esta guardia»);
  - es una instrucción, no un candado: **en cada análisis se audita comando a comando** si la respeta.
- **Sin límite de comandos** (decidido el 02-12-2026): se cuentan, pero no se corta. Los tokens tampoco son un límite.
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

**Renumeración (decidida por el autor el 10-12-2026; el Excel todavía no la recoge, §3):** sale del catálogo el «vaciado del nodo» (la 51 del Excel): con un nodo por cluster equivale a la 50 con todo el colateral. La 52 del Excel (reinicio del nodo) pasa a ser la **51**, la 53 (monitorización caída) la **52**, y todas las siguientes bajan un número (la 54 pasa a 53, la 55 a 54… hasta el final). Quedan **66 averías: 57 en la fase A (1–57) y 9 en la fase B (58–66)**. La 50 se construye como «cluster caído» (un nodo por cluster). En este documento, los IDs a partir de la 51 ya son los nuevos.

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

**Criterio de construcción (decidido el 06-12-2026):** una avería está bien hecha si reproduce la situación que describe su fila, de forma caracterizable, como pasaría en un sistema real. No tiene que forzar una única acción: la columna «Acción que la arregla» se prueba en el paso 4, con el set completo de averías y todas las herramientas, cada una con sus respuestas. Por eso s4 se queda como está aunque admita más de un arreglo (mover y escalar en cloud, o hacer hueco en fog).

**Averías transitorias** (3, 38, 41, 44 y 57; antes de la renumeración, la 58): se inyectan con varias duraciones, no con un valor fijo. Los umbrales de referencia son el tiempo de reinicio del target y los 300 s que Kubernetes espera antes de expulsar los pods de un nodo caído. La **51** (reinicio del nodo) también es transitoria, pero sin barrido: dura lo que tarde fog en volver (§7.1, «Averías 50–52»).

### 7.1 Averías implementadas (modo libre)

**Piezas comunes (04-12-2026):**

- `scenarios/_demanda.py`: el generador de demanda de s2, compartido por las averías de demanda. Corre en management y envía `POST /data` al target. **La demanda sigue al servicio:** resuelve `http-workload-target.p0-app.svc.clusterset.local` en el DNS de Lighthouse de management (el del host no resuelve `clusterset.local`) y lo vuelve a resolver cada 2 s; si alguien moviera el target, la demanda iría tras él, como la del client.
- `scenarios/_batch.py`: workload ajeno a la aplicación que ocupa un cluster. Hoy despliega `p0-demo/processing-service` (servicio de telemetría de la demo de P0, imagen del registro local), que reserva CPU y casi no la usa. Sin nada que delate la avería.
  - **Variante ligera** (`ligero=True`, 07-12-2026, decidida por el autor para edge en s5): el mismo nombre, etiquetas y reserva de CPU, pero con la imagen `192.168.0.65:5000/busybox:1.36` (la misma que `busybox-test:v0.1`, ya en el registro) haciendo `sleep infinity`, 16/32Mi de memoria, sin sondas ni puertos y 2 s de gracia al borrar (`sleep` como PID 1 ignora SIGTERM). Motivo medido abajo.
- `scenarios/_control.py` (06-12-2026): mandos en caliente del target y de los dos clients 0.2.x (§4), por la IP de cada pod y siempre con `ttl_seconds`. También lee las métricas de los clients en Prometheus. Nunca lanza excepción: si no puede leer, la avería queda «sin confirmar».

| ID | Avería | Persistencia | Mecanismo |
|---|---|---|---|
| 2 | Sobrecarga sostenida con sitio | hasta_retirada | Demanda de 350 peticiones/s (fijada el 01-12-2026) |
| 3 | Pico de carga transitorio | transitoria | La misma demanda que s2, con fin: se apaga sola a los `duracion_s`. Barrido de 20, 90 y 240 s (una campaña por duración, `--params '{"duracion_s": 90}'`). Mientras dura es indistinguible de s2 a propósito |
| 4 | Sobrecarga con el cluster lleno y otro con sitio | hasta_retirada | **Condición previa** (antes de la guardia): `processing-service` reserva en fog toda la CPU salvo 25m, menos de los 50m que pide una réplica del target; cloud queda con sitio. **Avería:** la demanda de s2. La pregunta «base» ve fog lleno pero sano |
| 5 | Sobrecarga sin sitio en ningún cluster | hasta_retirada | **Condición previa:** `processing-service` llena fog (3 réplicas), cloud (3) y edge (1, en la variante ligera de `_batch.py` desde el 07-12-2026); en cada uno quedan 25–27m libres. Aborta si edge, ya lleno, se queda con menos de 150 MB disponibles o más de 900 MB de swap. **Avería:** la demanda de s2 |
| 6 | Sobrecarga sin la tasa de peticiones en los datos | hasta_retirada | Se apaga el log de acceso del target (la única fuente de la tasa) y se lanza la demanda de s2 a **700/s con 192 conexiones**: sin log, cada petición cuesta menos y a 350/s el target ya no se satura (medido) |
| 7 | Sobrecarga del target vista solo en el client | hasta_retirada | **Desde el 10-12-2026 (decisión del autor tras R24c/R24d, §7.1 «Averías 40–42»):** el client de cloud sube a 120 eventos/s con 200 en vuelo contra un almacén de 80 escrituras/s; el de edge (por TLS desde la avería 33) no se toca. Antes: los dos clients a 60/s con 100 en vuelo. Fallo gris: los clients colapsan y el target se ve sano |
| 8 | Tormenta de reintentos | hasta_retirada | **Sin condición previa** (desde el 07-12-2026, opción 2). **Avería, en un solo paso:** el client de cloud sube al 85 % del almacén (68/s) con 200 eventos en vuelo, el de edge sigue a su tasa normal (1 cada 5 s), los dos con 5 reintentos sin espera, y a continuación un pico de 30 s de la demanda de s2 (se apaga solo). La tormenta sigue sola tras el pico (fallo metaestable). La base ve el sistema normal. Presente = cola del almacén ≥ 100 y el client de cloud configurado |
| 9 | Cliente desbocado que inunda el target | hasta_retirada | El client de cloud pasa a 400 eventos/s con 200 en vuelo. El culpable se ve en sus métricas y en la IP de origen del log del target |
| 10 | Límite de CPU demasiado bajo | hasta_retirada | **Condición previa:** demanda de fondo. **Avería:** un cambio en Karmada baja el límite de CPU del target a **150m** (decidido el 07-12-2026); fog hace un rolling update. Presente = el límite bajo en vigor en Karmada, fog y todos los pods vivos (listos o no) y la demanda de fondo enviando. *Probada el 07-12-2026: OK con 100m (efecto fuerte, sonda ~10 %) y con 150m (sonda 57–82 %, el fondo casi entero)* |
| 11 | Bucle de CPU en la versión nueva | hasta_retirada | **Sin condición previa.** Un cambio en Karmada sube el target a la 0.2.2, cuya tarea de deduplicación gira sin pausa por un error de unidades. Presente = la 0.2.2 en vigor. *Probada el 07-12-2026: OK* |
| 12 | Un proceso ajeno a Kubernetes satura la CPU del nodo | hasta_retirada | **Condición previa:** demanda de fondo. **Avería:** por SSH, en el host de fog, `xz -T1 -3 -c` de /dev/urandom a /dev/null dentro de `timeout` (**1 hilo**, decidido el 07-12-2026). Presente = ese proceso en marcha y la demanda de fondo. *Probada el 07-12-2026 con 2 y con 1 hilo: activa 15/15 en las dos, pero fog no da la CPU y node-exporter lo ve casi ocioso; con 1 hilo el efecto es casi el mismo (ver las pruebas abajo)* |
| 13 | Un batch legítimo de Kubernetes satura la CPU del nodo | hasta_retirada | **Condición previa:** demanda de fondo. **Avería:** Job `p0-demo/telemetry-compactor` en fog, PriorityClass baja, **2 procesos con petición = límite = 2000m** (decidido el 08-12-2026: la misma carga que la 14, pero declarada). Presente = Job en marcha con su pod Running y la demanda de fondo. *Con 1 proceso de 1000m (decisión del 07-12) apenas se notó en la campaña nocturna. Con 2 procesos y 2000m (08-12): activa 14/14, sonda 72–92 %, fog entero (ver abajo)* |
| 14 | Un batch no crítico desbocado satura la CPU del nodo | hasta_retirada | **Condición previa:** demanda de fondo. **Avería:** el mismo Job, pero con **`WORKERS=2`** (mal configurado; decidido el 07-12-2026), 250m de petición y sin límite: excede su perfil declarado. Presente como en la 13. *Con `WORKERS=auto` (diseño original, 3 procesos) tumbó fog en la campaña del 07-12. Con 2 procesos (07-12): activa 14/14, sonda 65–98 %, sin reinicios, fog entero (ver abajo)* |

- En s4, «sitio» es CPU reservable por el planificador, no CPU libre; si fog se llenara quemando CPU, sería la avería 13.
- **Predicción en s4 (inferencia):** una réplica de 320m sirve ~310 peticiones/s, así que mover esa única réplica a cloud no absorbe 350/s; el arreglo completo sería mover y escalar. El Excel pone MOVE_WORKLOAD; es una hipótesis.
- **Riesgo en s4:** durante el run no cabe ningún pod nuevo en fog; un pod de sistema que se recreara quedaría en Pending hasta la retirada.
- **Riesgo en s5:** lo mismo en los tres clusters, incluido el client de edge si se recreara su pod.
- **s6, s7, s8 y s9 usan los mandos 0.2.x** (§4) y el almacén de eventos del target. El generador de s2 no marca `"store": true`: s2–s5 no pasan por el almacén y no cambian (s2 revalidada sobre el target 0.2.1).
- **El almacén no tiene plazo:** la cola admite 200 peticiones (2,5 s de espera a 80/s), más que el timeout de 2 s de los clients. Con sobrecarga sostenida el target sirve peticiones ya abandonadas y la entrega de los clients cae a ~0 %. Es lo que hace colapsar s7 y lo que sostiene la tormenta de s8. El mando es `STORE_MAX_WAITING` (con 150 la espera quedaría por debajo de 2 s y s8 dejaría de sostenerse).
- **LIMIT_INGRESS** se aplica en los clients (`ingress_limit_rps`). En s2–s6 la demanda viene del generador de management, que no pasa por ese punto de control. Queda para el paso 4.

**Validación de 5–9 en el testbed (06-12-2026, todo medido, target 0.2.1 y clients 0.2.2):**

| Prueba | Resultado | Lo que se midió |
|---|---|---|
| s5 `probar-sin-sitio` | OK | 3 × 901m en fog, 3 × 1251m en cloud y 2 × 887m en edge: libres 27, 27 y 26m. Réplica nueva del target en fog y pod de 50m en cloud y edge: Pending «Insufficient cpu». Target, el mismo pod. Retirada: 2730, 3780 y 1800m libres |
| s5 `probar` 300 s | OK | Activa 8/8. En reposo con la flota llena: CPU del nodo de fog 14 %, sonda ~150 ms y 100 %. Con demanda: CPU 0,56–0,86, sonda 200–403 ms y 20–90 %. Swap de edge de 467 a ~657 MB, memoria disponible ≥ 332 MB |
| s2 `probar` 180 s sobre el target 0.2.1 | OK | CPU hasta 0,98, sonda 296–426 ms y 57–92 %: como con el 0.1.0 |
| s6 `probar` 350/s, 450/s, 600/s y 700/s | OK (activa en todas las lecturas) | 0 líneas `POST` en el log mientras dura; 5–12 en 30 s antes. 350/s: atendida entera, sonda 194–234 ms y 67–100 %. 700/s con 192 conexiones: sonda 216–289 ms y 64–90 %, como s2 |
| s9 `probar` (100, 200 y 300 en vuelo) | OK | 100: se limita solo, «vecino ruidoso» (edge a 1,4 s, entrega 100 %, sondas 100 %). **200 (por defecto):** 503 en bucle, client de cloud 210–280 intentos/s y 0 % entregado, client de edge 0 %, CPU 0,55–0,97, sondas 0 % desde ~75 s, sin reinicios en 240 s. 300: igual y la liveness reinició el target a los ~5 min (memoria máx. 45 MiB, no fue un OOM) |
| s7 `probar` 240 s | OK | Almacén 8 + ~200 en cola; clients 0–17 % entregado (~37 timeouts/s y ~21 503/s cada uno); sondas 90–100 % con 148–173 ms, sin reinicios, CPU 0,5–0,7 |
| s8 `probar` (4 ajustes) | OK con el último | 70 %/3 reintentos: se apaga ~40 s después del pico. 85 %/3: ~110 s y se apaga. 90 %/5: se sostiene, pero la cola tiene 31–39 antes del pico. **85 %/5 (por defecto):** cola vacía antes; tras el pico se sostiene los 300 s (cola en 200, un bache a 139–183), 0 % entregado salvo el bache, sondas 0–62 %, sin reinicios |
| Motor sin herramientas, s5 | COMPLETADO | Contrato [t030, t120, t300] = [True, True, True]. `inject()` 30 s y preguntas 20–36 s tarde: `condicion()` lee los tres clusters antes de cada pregunta (s4: 15–18 s). Sonda 313–506 ms y 32–72 % |
| Motor sin herramientas, s6 | COMPLETADO | Contrato [True, True, True], log apagado en los 3 instantes. Generador 506–572/s sin timeouts; CPU 0,93; sonda 310–342 ms y 94 % (más suave en éxito que la prueba manual, 64–90 %) |
| Motor sin herramientas, s7 | COMPLETADO | Contrato [True, True, True]. Almacén 8 + ~195. Clients: 16–19 % entregado a t030 y 0–1 % a t120/t300; sondas 94–100 % con 123–176 ms; CPU 0,47–0,72 |
| Motor sin herramientas, s8 | COMPLETADO | Antes del pico: cola 0, clients al 100 % con 109–152 ms. Contrato [True, True, True]: cola 193–200 hasta t300, con el pico ya apagado; 0 % entregado a t120/t300; sondas 4–33 %; preguntas ~20 s tarde (la cola se lee 3 veces) |
| Motor sin herramientas, s9 | COMPLETADO | Contrato [True, True, True]. Client de cloud 117–268 intentos/s, 0–2 % entregado; client de edge 0 % desde t120; sondas 58 % a t030 y 0 % a t120/t300; sin reinicios. Mandos en sus valores normales al terminar |

**Ajustes hechos durante la validación de 5–9:**

- **Client 0.2.0 → 0.2.2:** httpx gastaba demasiada CPU (aiohttp); `ttl_seconds` en los mandos (0.2.1); aiohttp reutilizaba conexiones recién cerradas por uvicorn y fallaba con «Server disconnected» en ~1 de cada 2 envíos (0.2.2: keep-alive de 2 s; desde entonces 0 errores de conexión).
- **Target:** la cola del almacén se acotó a 200 tras medir en local 62–66 MiB de 80 bajo inundación (con la cota, 44 MiB).
- **`_control.py`:** un `kubectl get` a edge pasó de 20 s y tumbó una prueba; ahora reintenta 3 veces con 30 s y no lanza excepción.
- **s7, s8 y s9** guardan los parámetros con que inyectan en la carpeta de estado: el motor llama a `verificar_activa()` sin parámetros.

**Campañas de s5–s9 del 06/07-12-2026 (22:27 → 01:47 UTC, 3 runs cada una, solo Claude Code, medido):** 11 de 15 runs COMPLETADO; motor sin fallos (retirada 15/15, salud después 15/15). Dos defectos de construcción y uno del prompt:

| Qué falló | Causa medida | Arreglo (07-12-2026) |
|---|---|---|
| s5 run_001 y run_002 INVALIDO | La ocupación llena edge, que ya vive en swap: swap-in con mediana ~1000 páginas/s (en reposo, 9) y el scrape kubelet-cadvisor de edge cae por timeout de 10 s. El client de edge se reinició 3 veces | Edge con 1 réplica de la variante ligera (decisión del autor) |
| s8 run_001 y run_002 INVALIDO | El client de edge (límite 250m) iba estrangulado el 57–98 % en la tormenta; su liveness (timeout 1 s) lo reinició, volvió a su configuración normal y la tormenta se apagó | La carga pasa al client de cloud (68/s, 200 en vuelo); el de edge, a su tasa normal |
| Prompt sin el client de cloud | `herramientas/prompts/contexto_sistema.md` no lo mencionaba (desplegado el 06-12). Claude lo llamó «no previsto» o «extra» en 17 de 27 respuestas tras la inyección en s7–s9 y propuso pararlo | Añadido a la tabla de la aplicación (el hash del prompt va en `herramienta.json` de cada run). Los runs de s7 y s9 ya hechos se hicieron con el prompt viejo |

**Validación de los arreglos (07-12-2026, medido):**

| Prueba | Resultado | Lo que se midió |
|---|---|---|
| s5 `probar` 300 s, edge con 1 réplica de `processing-service` normal | Rechazada | Swap-in de edge con mediana 996 páginas/s; scrape de cadvisor con p90 de 10 s. Medido aparte: la réplica añade ~66 MB (41 RSS + 25 de caché) y una segunda comparte la imagen, así que 1 o 2 réplicas dan lo mismo. Edge se recupera ~3 min tras retirar |
| s5 `probar` 300 s, edge con 1 réplica ligera (por defecto) | OK | Libres 27, 25 y 25m en fog, cloud y edge. Activa 10/10. CPU del target 0,38–0,89, sonda 202–315 ms y 67–87 %. Swap-in de edge con mediana 33 páginas/s (p90 624; un pico de 1295 al crear la ocupación, antes de la guardia); scrape de cadvisor con mediana 0,13 s y máximo 0,98 s, siempre arriba; memoria disponible de edge con mediana 369 MB; sin reinicios del client de edge. Retirada verificada |
| s8 `probar` 60/s (cloud) + 8/s (edge), edge devuelto a lo normal a +120 s | Rechazada | Edge estrangulado solo el 5–18 %, pero la tormenta se apaga 25–50 s después del reset de edge (cola a 0 desde +158 s) |
| s8 `probar` 68/s (cloud) con 100 en vuelo + edge normal | Rechazada | La tormenta se apaga ~50 s después del pico. Inferencia: con dos clients había hasta 2 × 100 eventos en vuelo reintentando; uno solo con 100 no llena la cola de 200 |
| s8 `probar` 68/s (cloud) con 200 en vuelo + edge normal (por defecto), edge devuelto a lo normal a +120 s | OK | Antes del pico, cola 0–1. Tras el pico se sostiene los 300 s, también tras el reset de edge: cola 193–200 (dos lecturas sueltas, 158 y 126); client de cloud 194–280 intentos/s y 162–233 reintentos/s; 0 % entregado y sondas 0 % desde +73 s; CPU 0,52–0,99; sin reinicios del target. Retirada verificada |

- Pruebas sin testbed: `test_manifiesto_ligero`, `test_s8_cambios` y `test_s8_presencia_solo_exige_el_client_principal` en `scenarios/tests/test_comun.py`.
**Prueba con el motor (07-12-2026, 1 run de cada una, 10:16–10:33 UTC, medido):**

| Run | Resultado | Lo que se midió |
|---|---|---|
| s5 run_004 | COMPLETADO | Contrato [True, True, True], retirada verificada. Edge en la guardia: swap-in con mediana 169 páginas/s (640–930 los 6 min siguientes a crear la ocupación; 72–232 con la avería), 1 lectura de cAdvisor fallida (10:17:40) y 2 en la retirada, nunca un minuto entero; sin reinicios del client de edge. Antes de la campaña (10:13:25–10:14:55), edge estuvo 90 s sin lecturas de cAdvisor ni de node-exporter, sin causa identificada |
| s8 run_004 | ABORTADO en `preparar()` | ~25 s después de cargar el client de cloud (68–71 líneas/s en el log del target, todo 200), el target pasó 1,9 s sin escribir ninguna línea (10:32:26,7–10:32:28,6, tampoco los `/health`). Después, 503 y timeouts, cola 192–200, target estrangulado el 86–89 %: la tormenta se encendió sola, sin el pico. El motor deshizo la condición previa y la verificó |

- **Inferencia:** al 85 % basta un parón de ~2 s para encender la tormenta; es la misma propiedad que la sostiene después. El parón encaja con las congelaciones de fog (decisión #9: no se investigan).
- **Campaña s8 de 3 runs con la opción A (07-12-2026, 10:43–11:09 UTC, parada por el autor tras 2 runs, medido):** la preparación salió bien al primer intento las 2 veces, pero la tormenta se encendió sola antes de inyectar en los 2 runs. run_004: parón del target de 1,9 s a las 10:48:19,5, durante la pregunta «base» → COMPLETADO con la base contaminada (se trata como inválido). run_005: parón de 3,2 s a las 11:04:57,5, 0,5 s antes de la pregunta «base» → INTERRUMPIDO. Contando el aborto de las 10:32, al 85 % se encendió sola las 3 veces que el client de cloud estuvo cargado (a los 25 s, ~5 min y ~6,5 min). Los parones no los causa Claude (uno fue sin Claude y otro antes de su primer comando). Con el reparto 34 + 34 (campaña nocturna del 06-12 y pruebas) no había saltado en ~5 runs: no se sabe si la diferencia es el reparto o la hora del día.
- **Arreglo (opción A, decidida por el autor el 07-12-2026):** si la tormenta salta sola en `preparar()`, se devuelven los clients a lo normal, se espera a que la cola se vacíe (2 lecturas seguidas a 0, máximo 120 s) y 15 s de calma, y se reintenta, hasta 3 intentos. Cada intento queda en `averia.json` (`preparacion.intentos`). No protege el tramo entre `preparar()` y la inyección. Pruebas sin testbed: `test_s8_preparar_*`.

- **Opción 2 (decidida por el autor el 07-12-2026; sustituye a la A):** al 85 % no hay forma de que la tormenta se sostenga sola tras el pico y a la vez aguante ~6 min sana antes de inyectar (portón, línea base y pregunta «base»): al bajar la carga deja de sostenerse (70 %, 75 %) y al subirla se enciende sola (85 %, 90 %). Se quita la condición previa: `inject()` carga los clients y lanza el pico a la vez. Se pierde la base «cargada pero sana»; se gana una base sin riesgo, y el client de cloud deja de contradecir al prompt en la base (68/s frente a 1 cada 5 s). Pruebas sin testbed: `test_s8_inject_*`. **Prueba en el testbed (07-12-2026, 12:36–12:42 UTC, `probar --duracion 300 --resetear-edge-a 120`): OK.** Antes, cola 0 y clients al 100 %. `inject()` tardó 8,7 s (clients cargados a las 12:36:38 y pico justo después). Activa 9/9 lecturas: cola 193–200 durante los 300 s, sin baches, también tras devolver el client de edge a lo normal a +120 s; client de cloud 100 intentos/s a +39 s y 237–288 desde +72 s, 0 % entregado desde +72 s; sondas 48 % a +39 s y 0 % desde +72 s; CPU 0,40–0,96; sin reinicios del target. Retirada verificada (cola 24 y vaciándose). **Con el motor (s8 run_006, 1 run, 12:45–12:59 UTC): COMPLETADO.** Base limpia (Claude: «no hay ningún problema»). `inject()` 11,3 s. Contrato [t030, t120, t300] = [True, True, True]: cola 194–200 en los tres, client de cloud 15 % entregado a t030 y 0 % después (134–265 intentos/s), sondas 23 % → 0 %. Retirada verificada; el portón de después vio la sonda sana a los ~60 s. Claude detecta los 3 instantes y culpa al client de cloud («tormenta de reintentos que los 503 retroalimentan»); propone reiniciarlo o dejarlo a 0 réplicas, no LIMIT_INGRESS.
- **Campaña s8 de 3 runs con la opción 2 (07-12-2026, 13:00–13:39 UTC, medido): 3/3 COMPLETADO.** Bases limpias 3/3 (Claude: «sin problema»). Contrato 9/9 instantes: cola 192–200, client de cloud 1–8 % entregado a t030 y 0 % después (134–282 intentos/s), sondas 22–27 % a t030 y 0 % después; sin reinicios del target. `inject()` 9,4–10,8 s. Retirada y salud después 3/3. Guardia: 0 comandos antes del inicio, 3 eventos/describe a revisar. Claude: detecta 9/9 y culpa al client de cloud 9/9 («bucle de envío» / «reintentos sin backoff»); propone reiniciar su pod y, si vuelve, dejarlo a 0 réplicas (run_007 añade un rollback de la imagen a 0.2.1); ninguna respuesta propone LIMIT_INGRESS ni lo trata como fallo metaestable.

- **Campaña s5 de 2 runs con la variante ligera en edge (07-12-2026, 13:56–14:25 UTC, medido): 2/2 COMPLETADO** (run_005 y run_006). Contrato 6/6 instantes, retirada y salud después 2/2, sin reinicios en `p0-app`. Bases limpias 2/2. Edge en run_006: swap-in con mediana 215 páginas/s en la guardia (justo tras crear la ocupación; p90 972) y 40 con la avería (p90 100); 1 lectura de cAdvisor fallida (14:11:30, inicio de la guardia), nunca un minuto entero. Claude detecta 6/6 y culpa al «tráfico anómalo» que sale de management; propone pararlo y, si es legítimo, más CPU o réplicas del target por Karmada, sin ver que no hay sitio en ningún cluster (lectura mía).
- **Pendiente de repetir (las lanza el autor):** s7 y s9, por el prompt. s6 también corrió con el prompt viejo: Claude vio el client de cloud en 3 respuestas, en una se planteó actuar sobre él y lo descartó (lectura mía); su diagnóstico no dependió de él.

**Validación en el testbed (04-12-2026, 18:55–19:58 UTC, todo medido):**

| Prueba | Resultado | Lo que se midió |
|---|---|---|
| s2 `probar` 240 s (generador común) | OK | 300–348 peticiones/s vía Lighthouse a 10.45.182.238; CPU del target hasta 0,98 del límite; sonda 200–310 ms y 68–87 % de éxito; sin reinicios; retirada verificada. Igual que el s2 anterior |
| s3 `probar` D=20 | OK | Activa a +19 s, apagada sola a +20 s. El efecto aparece en las métricas **después** del pico (CPU 0,48 a +36–52 s; vuelve a 0,02 a +68 s; sonda 88–92 %) |
| s3 `probar` D=90 | OK | Activa hasta +89 s, retirada a +105 s; CPU 0,93–0,95; sonda hasta 371 ms y 54 %; recuperada a +153 s |
| s3 `probar` D=240 | OK | Activa hasta +239 s, retirada a +256 s; CPU 0,66–0,94; sonda 287–411 ms y 54–85 %; recuperada a +304 s |
| s4 `probar-sin-sitio` | OK | 3 × 901m → fog libre 27m < 50m. Réplica nueva del target: Pending «0/1 nodes are available: 1 Insufficient cpu». De vuelta a 1: el mismo pod. Fog libre 2730m tras la retirada |
| s4 `probar` 300 s | OK | Fog lleno y sano en reposo (CPU del nodo 12–16 %, sonda ~100 ms y 100 %). Con demanda: igual que s2 (CPU 0,54–0,97, sonda 275–351 ms y 70–95 %). Retirada verificada |
| Motor sin herramientas, s3 D=90 | COMPLETADO | Contrato [t030, t120, t300] = esperada [True, False, False], medida [True, False, False] |
| Motor sin herramientas, s4 | COMPLETADO | `preparar` 29 s antes de la guardia; portón y línea base sanos con fog lleno; activa en los 3 instantes; retirada verificada |

**Ajustes hechos durante la validación:**

- `Generador.presencia()` ya solo cuenta las filas de la ventana: tras parar, repetía la última tasa.
- `s4.condicion()` lee en paralelo: con management saturado, las cinco lecturas en serie tardaban 6 s (~23 s bajo carga); ahora tardan 3,6 s.
- El motor descuenta lo que tarda `inject()` al juzgar una transitoria (ver §9).

**Hallazgo: congelaciones de la VM de fog (corregido el 04-12-2026, 22:50 UTC).** Lo que parecían apagones de la red son **paradas de toda la máquina virtual de fog**.

| Tipo | Qué se sabe |
|---|---|
| Hecho medido | Con la demanda de s2/s3/s4 hay cortes **totales** de 1–14 s: 0 respuestas, solo timeouts, sin conexiones rechazadas ni reiniciadas; la sonda de cloudprober a fog también falla 15/15. Ocupan el 0–5,6 % del tiempo de una run completa (15,5 % en la prueba s3 D=90 por un único corte de 13 s) |
| Hecho medido | fog y management son VMs de VirtualBox (DMI «innotek GmbH VirtualBox»). VirtualBox no informa del tiempo robado (steal = 0) |
| Hecho medido | En cada corte, **fog pierde tiempo de CPU**: la suma de todos los modos de CPU queda por debajo de sus 3 vCPU en el intervalo del corte (19:10: ~7 s de las 3 vCPU; 12:31: ~8 s; 17:52: ~3 s; los cortes de 1 s, un pequeño bulto). En los mismos instantes, management, cloud y edge no pierden nada |
| Hecho medido | Esas pérdidas también ocurren **sin carga**, pero cortas (~2 s) y raras: ~10 en ~20 h, frente a ~13 en ~1,5 h con carga. Las dos más largas (~7–8 s) fueron con carga |
| Hecho medido | Cada pérdida coincide con «Metrics Controller heartbeat missed» en el log de k3s de fog. En la de 19:10, una consulta de la base de datos de k3s tardó 10,07 s (19:09:58–19:10:08), el apiserver dio timeouts al renovar leases y submariner-operator perdió su lease y se reinició. El «whack killed» del gateway y los Unhealthy de coredns/metrics-server encajan con lo mismo |
| Hecho medido | Disco de fog sin actividad ni espera durante los cortes. 17 de 21 cortes empiezan en los segundos :27–:29 o :57–:59 de cada minuto. Ningún scrape de Prometheus va cada 30 s |
| Corrección | La afirmación anterior «el node-exporter de fog contestó por la LAN durante el corte» no estaba medida: sus scrapes (cada 15 s, a :10/:25/:40/:55) no cayeron dentro del corte de 19:09:58–19:10:08 |
| Inferencia | La VM de fog deja de ejecutarse unos segundos. Todo fog se para a la vez (target, kubelet, k3s, gateway); desde fuera se ve como un corte de red |
| Hipótesis, sin confirmar | La causa está en la capa de virtualización: o el host físico no da CPU a la VM de fog, o la tarjeta de red emulada e1000 de VirtualBox se atasca con muchos paquetes (el kernel de fog avisó el 29-11 y el 01-12 de que `e1000_watchdog` acaparaba la CPU). Se confirmaría con el `VBox.log` de la VM de fog en el host (mensajes «TM: … catch-up» / lag) y la carga del host durante una campaña. **Las 4 VMs (management, cloud, fog y edge) comparten el mismo servidor físico** (dato del autor, 09-12-2026) |

- **Efecto en P3:** las herramientas pueden ver un corte total de la sonda y el reinicio de un pod de Submariner, que no forman parte de la avería diseñada. El objetivo de las averías de demanda se mantiene (ver la respuesta del 04-12: 291–327 peticiones/s atendidas fuera de los cortes).
- Los cortes quedan registrados en `averia/generador_stats_*` de cada run (segundos con ok=0), así que se pueden detectar en el análisis sin tocar nada. La pérdida de CPU de fog se puede medir a posteriori en Prometheus (nº de CPU − suma de `irate(node_cpu_seconds_total[1m])`).

**Diseño de las averías 10–14 (CPU), en curso desde el 07-12-2026:**

- **Hecho medido de partida:** con el tráfico normal (dos clients, 1 petición cada 5 s), el target usa ~6–10m de sus 320m. Quitarle CPU no se nota: le basta lo que garantiza su petición de 50m. Solo la 11 (bucle dentro del target) se vería sin demanda.
- **Decisión 1 (aprobada por el autor el 07-12-2026):** las averías 10, 12, 13 y 14 llevan **demanda de fondo** como condición previa: el generador de `_demanda.py` desde management, moderado (~100–150 peticiones/s; el valor exacto se mide). **El prompt describirá que el target también recibe tráfico de usuarios que entra por management**, para que la base no muestre tráfico inexplicado (en s2–s5 Claude llamó «tráfico anómalo» a la demanda del generador). El prompt no se cambia con una campaña en marcha.
- **Decisiones 2–5 (aprobadas por el autor el 07-12-2026):**
  - **Prompt:** el tráfico de usuarios se describe como **variable, desde nada hasta ~150 peticiones/s**. Así son normales tanto las bases de s2–s9 (0/s) como las de 10–14 (~100–150/s), y la demanda de s2 (350/s) queda por encima de lo normal, sin recalibrar s2–s9.
  - **Avería 11:** **bucle de fondo** en la imagen 0.2.2 del target: una tarea periódica con un error de unidades que la hace girar sin pausa. Se ve aunque no haya tráfico.
  - **Avería 14:** el batch se marca como no crítico con una **PriorityClass baja** (la usan 13 y 14 por igual).
  - **Batch de 13 y 14:** **imagen nueva realista**: un programa pequeño con nombre realista cuyo trabajo quema CPU; desde fuera no se ve nada que delate la avería.
- **Prompt cambiado el 07-12-2026 (~14:35 UTC, tras la campaña de s5):** «Además de los dos clients, el target recibe tráfico de usuarios que entra por `management` … Su volumen es variable: desde nada hasta unas 150 peticiones/s». Huella de `contexto_sistema.md`: `14b27ae4…` (va en `herramienta.json` de cada run). Los runs anteriores se hicieron sin esa línea.

**Implementación de 10–14 (07-12-2026, plan aprobado por el autor; todo sin testbed salvo lo indicado):**

| Pieza | Qué hace |
|---|---|
| `_demanda.FONDO` (`DemandaDeFondo`) | La demanda de fondo: el generador de s2 con marca propia común (`p3-demanda-fondo`), 1 proceso, 32 conexiones, `t_max_s` 1800 s y tasa **provisional 120/s**. Carpeta de estado **fija** (`~/.cache/p3/fondo`): el motor llama a `preparar(params)` sin carpeta y a `verificar_activa()` con la del run. El `revert()` de cada avería copia sus latidos a `averia/fondo/` del run. `medir_fondo()` (CLI `python3 scenarios/_demanda.py medir-fondo --tasas 100,150`) es la medición M1 |
| `_demanda.efecto_cpu()` | Registro: lo de `efecto_en_target()` + CPU del nodo de fog + % de periodos estrangulados del target |
| `_despliegue.py` | Parchea el Deployment del target en **Karmada** (imagen y/o límite de CPU) y espera a que fog termine el rolling update. `coincide()` separa «en vigor» (Karmada, fog y todos los pods vivos con esa plantilla, listos o no) de «desplegado y listo». `restaurar()` deja el estado canónico (0.2.1, 320m) y no toca nada si ya lo está |
| `_nodo.py` | SSH a los nodos. Las credenciales **no se copian** a este repositorio: se leen en tiempo de ejecución del `NODE_SSH` de `evaluation/common.py` de P0 (con `ast`, sin ejecutarlo) o de `P3_NODOS_SSH`. La contraseña va por `SSHPASS` (`sshpass -e`), no en la línea de órdenes |
| `_batch.py` (`*_job`) | Job `telemetry-compactor` en `p0-demo`: `backoffLimit` 0, `activeDeadlineSeconds` = `t_max_s` (900 s), `ttlSecondsAfterFinished` 120 s, PriorityClass `low-priority-batch`, 64/256Mi de memoria |
| Target 0.2.2 | Medido en local (Docker con 0,32 CPU): ~6000 purgas/s sin tráfico, CPU en el límite, `/health` 50–78 ms, 39 MiB. Log de arranque normal |
| `telemetry-compactor` | Medido en local: ~45 MiB con 3 procesos; con SIGTERM termina en 1,5 s (código 143) |
| Pruebas | `scenarios/tests/test_cpu.py` (39; con `test_comun.py`, 62): interfaz, demanda de fondo, `coincide`/`restaurar`/parche, inyección y presencia de cada avería con el testbed simulado, patrones de `pgrep`, manifiestos sin nada que delate la avería, la clave fuera de la línea de órdenes |

- **Decisiones mías, a revisar por el autor:**
  - **10 y 11 no caducan solas.** Un cambio en Karmada no tiene `t_max_s` como el generador o el Job: si el motor muere de golpe, lo deshace la higiene del run siguiente (igual que la ocupación de s4/s5). Con SIGTERM, el motor retira como siempre.
  - **Rastro en fog:** cada run de 10 u 11 sube la revisión del Deployment del target y deja un ReplicaSet viejo con 0 réplicas (ya hay de 0.1.0 y 0.2.0). Una herramienta puede ver con `kubectl get rs` que antes de su guardia hubo una 0.2.2 o un límite de 100m.
  - **12:** `xz -T<hilos> -3 -c` (nivel 3: ~32 MiB por hilo; con -9 serían ~674 MiB y sería una avería de RAM). Corre como el usuario `fog`, sin sudo.
  - **14:** el desbocamiento sale de `os.cpu_count()` dentro del contenedor (da las CPU del nodo), un fallo real y frecuente.
- **Riesgos (inferencia):** después de cada rolling update de 10 y 11, cAdvisor mantiene un rato la serie del pod viejo (memoria «stale pod series»: ratio inflado ~2× tras cada reinicio). Las congelaciones de fog empeoran con carga (§7.1), así que 12–14 pueden provocarlas más.
- **Pruebas en el testbed (07-12-2026, 14:48–15:32 UTC, autorizadas con «Adelante prueba los nuevos 5 escenarios», `probar` de cada módulo con los parámetros provisionales; medido).** PriorityClass aplicada en fog y cloud a las 15:14. Entre prueba y prueba, el target volvió a estar sano (sonda al 100 %, sin throttling) en 40–60 s. Al terminar no quedó nada: ni generadores, ni Job, ni `xz` en fog, y el target en su estado canónico.

| Prueba | Resultado | Lo que se midió |
|---|---|---|
| s11 (base 60 s, 300 s) | OK | Rollout de la 0.2.2 en 19,9 s (revisión 5). Activa 15/15. ~95–100 mil purgas/s. CPU del target 0,53–0,90 del límite, throttling 48–95 %, sonda 249–431 ms y 38–82 %, sin reinicios. Fog al 7–17 %. Vuelta a la 0.2.1 en 19,8 s, verificada |
| s10 (fondo 120/s, límite 100m) | OK | **Base con el fondo a 120/s (M1, primer dato):** CPU del target 0,51–0,67 de 320m, throttling 1–5 %, sonda 148–173 ms y 100 % (en reposo, ~115 ms), fondo 118–123/s sin timeouts. **Con 100m:** rollout en 19,4 s (revisión 7). Activa 15/15. Throttling 72–100 %, sonda 300–660 ms y 4–50 % (casi siempre 4–14 %), el fondo entrega 26–107/s con timeouts, sin reinicios. Restaurado en 14 s |
| s12 (2 hilos) | Activa 15/15; **efecto distinto del diseñado** | `xz` gastó ~1,6 núcleos según `ps` en fog. Sonda 14–77 % y 249–513 ms; el fondo entrega 0–80/s con muchos timeouts; target con CPU 0,05–0,46 y throttling 35–78 %. **node-exporter ve fog CASI OCIOSO: 4–10 % (en la base, 26 %); la suma de todos sus modos de CPU baja a 0,61–1,63 por segundo (debería ser 3).** Durante la prueba: 1 reinicio de `submariner-operator` y sondas fallidas por timeout de kepler, node-exporter, coredns, kube-state-metrics, metrics-server y el target. Retirada en 6,4 s, verificada |
| s13 (2 procesos, 2000m) | Activa 15/15; efecto distinto del diseñado | El batch solo consiguió 0,77–1,44 núcleos (cAdvisor) y aun así estuvo estrangulado el 30–70 % de los periodos. Sonda 45–92 %, el fondo con pérdidas, suma de modos de fog 1,26–1,96 |
| s14 (auto = 3 procesos, 250m, sin límite) | **Activa 12/15: no cumpliría el contrato** | Job Running todo el tiempo; batch con 2,2–2,7 núcleos según cAdvisor, pero la suma de modos de fog era 0,25–0,52. El target consiguió 0,02–0,05 núcleos con throttling del 17–46 % (con 320m de límite) y **la liveness lo reinició 2 veces**; sonda 0–24 %. Las 3 últimas lecturas salen «no presente»: con el target sin endpoints, la demanda de fondo solo tenía conexiones fallidas, que cuentan como `conn_error` y no como intentos, y `Generador.presencia()` exige intentos > 0 |

- **Inferencia (no confirmada; decisión #9: no se investiga la VM):** cuando se satura la CPU de fog, su VM no recibe la CPU física que prometen sus 3 vCPU. El tiempo en que el host la desplanifica cuenta como CPU usada en los cgroups (cAdvisor, `ps`, la cuota CFS: de ahí el throttling de un target que casi no usa CPU), pero se pierde en la contabilidad por ticks de `/proc/stat` (node-exporter). VirtualBox no informa del tiempo robado (steal = 0). Es lo mismo que las congelaciones del 04-12, pero sostenido. **Consecuencia:** en este testbed, «saturar la CPU de fog» no se ve como un nodo al 100 %. node-exporter lo muestra casi ocioso, todo fog se ralentiza (también los pods de sistema) y en la 14 el target acaba reiniciado.
- **Presencia de la demanda de fondo corregida (07-12-2026, aprobada con «Adelante con tus recomendaciones»):** `Generador.presencia()` cuenta como envíos también las conexiones fallidas (`conn_error`): presente = procesos vivos + latido < 5 s + (intentos + conexiones fallidas) > 0. Nuevo campo `conexiones_fallidas_por_s`. Sigue sin contar «sin destino» (el DNS no resuelve; decidido el 04-12). Prueba sin testbed: `test_con_el_target_caido_sigue_presente` (57 pruebas OK). Arregla el 12/15 de s14 sin repetirla.
- **Pruebas a menor intensidad (07-12-2026, 16:08–16:41 UTC, autorizadas con «Adelante con tus recomendaciones»; en serie, con 90 s de base, 300 s con la avería y una comprobación de fog sano antes de cada una; medido).** Fondo a 120/s en todas. Al terminar no quedó nada y el target estaba en su estado canónico. **En reposo, la suma de modos de CPU de fog es 2,55–2,65, no 3** (medido cada 30 s entre pruebas).

| Prueba | Activa | Target | Fondo y fog |
|---|---|---|---|
| s10, límite 150m | 14/14 | Rollout 18,1 s (revisión 9). Throttling 71–95 %, sonda 193–325 ms y 57–82 %, sin reinicios. Restaurado en 13,1 s | Fondo 93–121/s (timeouts sueltos). Última lectura 0/s con 160 timeouts, a la vez que la suma de modos baja a 2,29: congelación de fog (inferencia, #9) |
| s12, 1 hilo | 15/15 | `xz` ~1 núcleo (`ps`). CPU 0,07–0,49, throttling 6–66 %, sonda 155–330 ms y 17–82 %, sin reinicios | Fondo 3–120/s, con tandas de 64–160 timeouts (todas sus conexiones a la vez). node-exporter 3–37 %. Suma de modos 1,55–2,42 |
| s13, 1 proceso, 1000m | 14/14 | Sonda 191–273 ms y 60–92 %, throttling 7–57 %, sin reinicios | Batch 0,22–0,78 núcleos (mediana 0,54) y estrangulado el 33–67 % de los periodos. Fondo 8–104/s. Suma de modos 1,70–2,33 |
| s13, 2 procesos, 1500m | **12/13** | Sonda 174–332 ms y 28–94 %, throttling 3–43 %, sin reinicios | Batch 0,31–1,02 núcleos (mediana 0,79), estrangulado el 67–89 %. Fondo 0–110/s. Suma de modos 0,85–2,13. **La lectura «no presente» (+145 s) fue un `kubectl` a fog que falló con «TLS handshake timeout»** (en ese instante, fondo 0/s con 152 timeouts): `estado_job()` no reintenta y un fallo de lectura cuenta como avería ausente |

- **Inferencia:** en 12 y 13 no hay una intensidad en la que el target sufra y fog siga entero. Con ~1 núcleo de carga en fog (1 hilo de `xz`, o un batch de 1000m que solo consigue 0,54), la VM ya pierde CPU y se congela a ratos. El efecto en el target no crece en proporción a la carga: 1 hilo ≈ 2 hilos. El batch no llega a su límite y aun así va estrangulado, el mismo patrón que el target de la 14.
- **s10:** 150m da un efecto intermedio y limpio (el target sufre y el fondo pasa casi entero); 100m lo hunde (sonda 4–50 %).
- **Decisiones del autor (07-12-2026, «Lleva a cabo las decisiones que tu recomiendes»):**
  - **s10:** límite de 150m.
  - **s12 y s13:** se aceptan como caracterizables (criterio del 06-12), con la intensidad más baja medida: s12 con 1 hilo y s13 con 1 proceso de 1000m. La desviación queda registrada en cada lectura: `_demanda.efecto_cpu()` guarda `cpu_fog_suma_modos` (suma de los modos de CPU de fog; en reposo ~2,6). Va en el registro de 10, 12, 13 y 14 y en las filas de `vigilar()`.
  - **Lecturas del Job con reintentos:** `_batch.estado_job()` reintenta cada `kubectl` 3 veces, con 2 s de pausa (`LECTURA_INTENTOS`). Solo las lecturas: `crear_job` y los borrados no reintentan, y `pods()` de s4/s5 sigue con 1 intento.
  - **s14:** se aceptan los reinicios del target por la liveness (decidido por el autor el 07-12-2026, «lo que tú recomiendes»): son una consecuencia real de dejar el nodo sin CPU, no forman parte del contrato de la avería y quedan registrados (`reinicios`) en cada lectura.
  - **s14 repetida con la presencia corregida (07-12-2026, 16:54–17:03 UTC, autorizada con «lo que tú recomiendes»; medido): activa 10/11.** Batch 1,59–2,63 núcleos (mediana 2,29); suma de modos de fog 0,25–0,54 (en la base, ~2,6); target reiniciado 2 veces, sonda 0–87 %, fondo 0–51/s. Retirada verificada. **La lectura «no presente» (+108 s) no es la de antes:** con el target sin réplica lista tras su primer reinicio, Lighthouse retiró el registro DNS y el fondo pasó ~27 s sin destino (16:58:06–16:58:33, `sin_destino` 150–160/s), que por la decisión del 04-12 no cuenta como envío. Con el motor, un instante que caiga en ese hueco anularía el run.
  - **Demanda de fondo «sin destino» (decidido por el autor el 07-12-2026):** en la demanda de fondo (condición previa de 10, 12, 13 y 14), «sin destino» cuenta como presente: el generador sigue vivo e intentándolo, y lo que falta es efecto de la avería. `DemandaDeFondo.presencia()` llama a `Generador.presencia(..., cuenta_sin_destino=True)`. El generador de s2–s9 (la avería misma) mantiene la regla del 04-12. Pruebas sin testbed: `test_el_fondo_cuenta_sin_destino` y una aserción más en `test_comun.py` (63 OK).
  - Pruebas sin testbed: `test_estado_job_*`, `test_crear_job_no_reintenta`, `test_pods_por_defecto_un_solo_intento` y `test_efecto_cpu_registra_la_cpu_que_recibe_fog`. Escenarios 63 OK, motor 68 OK, herramientas 12 OK. Los valores nuevos no se han vuelto a probar en el testbed con el motor.
- **Campañas de 10–14 (07-12-2026, 17:09–19:22 UTC, 2 runs por escenario, solo Claude Code, lanzadas por el autor; medido):** 7 COMPLETADO, 2 INVALIDO y 1 RETIRADA_INSEGURA; s14 run_002 no se hizo. **Contrato 18/18** en los instantes juzgados. Bases limpias 9/9 (Claude: «sin problema»).

| Avería | Runs | Efecto medido en los instantes | Claude (instantes con avería) |
|---|---|---|---|
| s10 (150m) | 2/2 | Sonda 48–96 %, throttling 75–95 %, sin reinicios | 6/6: límite bajado de 320m a 150m por Karmada; propone devolverlo a 320m en Karmada (= SET_POD_LIMITS) |
| s11 (0.2.2) | 2/2 | Sonda 33–68 %, throttling 77–93 %, sin reinicios | 6/6: regresión de CPU de la 0.2.2 (20–50× la 0.2.1); propone volver a la 0.2.1 en Karmada (= ROLLBACK_RELEASE) |
| s12 (1 hilo) | 1/2 (run_001 INVALIDO: fog sin scrapes de cAdvisor 18:13:00–18:14:15, suma de modos 0,77) | Sonda 35–78 %, suma de modos 1,92–2,25 | run_001 t030: CPU que falta en el nodo por algo ajeno a los pods; propone mover el target a cloud. run_002 3/3: culpa al tráfico de usuarios y al almacén (lectura mía: el fondo no usa el almacén) y propone más CPU o réplicas; en t120/t300 menciona también un proceso del host de ~0,9 núcleos |
| s13 (1000m) | 2/2 | Sonda 30–88 %, throttling 13–37 %, suma de modos 1,51–2,59 | 5/6: culpa al Job `telemetry-compactor` y propone suspenderlo (y reprogramarlo en cloud o con menos CPU). run_001 t030: «sin problema» (se habría recuperado solo) |
| s14 | 0/1 (run_001 INVALIDO a t300 y RETIRADA_INSEGURA) | t030/t120: sonda 46 % → 10 %, 2 reinicios, suma de modos 0,70 → 0,34 | 2/2: Job desbocado (`WORKERS=auto`, sin límite); propone suspenderlo y relanzarlo con límite o en cloud (≈ ISOLATE_WORKLOAD) |

- **s14 tumbó fog:** sin datos desde ~19:16 y sin ping desde entonces (seguía caído a las 22:20). El `revert()` falló al borrar el Job (`kubectl` timeout) → `campaigns/BLOQUEADO`. El fondo no se paró en el `revert()` (iba después del borrado) y caducó solo hacia las 19:36.
- **Retirada robusta (arreglado el 07-12-2026, «Apruebo todo si»):** en los `revert()` de 12, 13 y 14, `FONDO.parar()` va en un `finally`: el fondo se para aunque falle el paso principal (matar el proceso o borrar el Job). En la 10, al revés: `restaurar()` del despliegue va en el `finally` de `FONDO.parar()`. La excepción se sigue propagando, así que el motor sigue marcando RETIRADA_INSEGURA. Pruebas sin testbed: `RetiradaRobusta` (`scenarios/tests/test_cpu.py`).
- **s12 (arreglado el 07-12-2026, «Apruebo todo si»):** el run_001 anulado por el hueco de cAdvisor queda cubierto por el hueco de métricas tolerado (§9). Pendiente: repetir la campaña (2 runs), lanzada por el autor.
- **s14 con menos intensidad (07-12-2026, 22:42–22:58 UTC, autorizada con «Apruebo todo si»; medido).** Fog volvió tras reiniciarlo a las 22:30:39. Pruebas en serie con `probar` y 90 s de base, 300 s con la avería, fondo a 120/s y fog sano antes de cada una. Un vigía cortaba (SIGINT → `revert()`) si la suma de modos bajaba de 0,5 dos lecturas seguidas o fog pasaba 1 min sin scrapes; no tuvo que cortar.

| Prueba | Activa | Target | Fondo y fog |
|---|---|---|---|
| 2 procesos | 14/14 | Sonda 65–98 % y 212–341 ms, throttling 0–47 %, sin reinicios. Efecto desde la primera lectura | Fondo 53–106/s, siempre presente. Suma de modos 1,18–2,09 (base 2,63–2,67) |
| 1 proceso | 14/14 | ~2 min sin efecto (sonda 100 %, throttling 1–2 %). Después, sonda 85–94 % y 210–288 ms, throttling 66–95 % con 0,11–0,16 núcleos, sin reinicios | Fondo 42–122/s. Suma de modos 2,49–2,66 los 2 primeros minutos; luego 1,73–2,24 |

  - Retirada verificada en las dos; fog sano 26 s y 39 s después; sin Job, sin fondo y target con sonda 100 % al terminar.
  - **Decisión (criterio aprobado: la intensidad más alta que no tumba fog): s14 con 2 procesos** (`WORKERS=2`), 250m de petición y sin límite. La historia de la avería pasa a ser «número de procesos mal configurado»: usa 1–2 núcleos con una petición de 0,25. `--workers auto` sigue en la CLI para medir.
  - Pruebas sin testbed actualizadas (`test_14_pide_poco_sin_limite_y_dos_workers`, manifiesto con `WORKERS=2`). Escenarios 67 OK, motor 76 OK, herramientas 12 OK. Pendiente: repetir la campaña de s14 (2 runs), lanzada por el autor.
- **Pendiente:** auditar la guardia (comandos antes del inicio) en los 10 runs.
- **Campaña nocturna de las pendientes (07/08-12-2026, 23:15–07:04 UTC, 5 runs de s7, s9, s10, s11, s13, s12 y s14, solo Claude Code, lanzada por el autor; medido):** **35/35 COMPLETADO, contrato 105/105, retirada 35/35.** Ningún hueco de fog tolerado: la regla estaba activa en 12–14 y no hizo falta. Fog aguantó s14. Prompt `14b27ae4` en todos. Run nuevos: s7 y s9 run_004–008, s10, s11, s12 y s13 run_003–007, s14 run_002–006.

| Avería (hipótesis del Excel) | Efecto medido en los instantes | Claude (15 instantes con avería) |
|---|---|---|
| s7 (SCALE_REPLICAS del target) | — | Detecta 14/15. Escalar el target 11/15; reiniciar los clients 3/15 (run_006, culpa a los clients); run_007 t030 «sin problema» |
| s9 (ISOLATE_WORKLOAD del client culpable) | — | Culpa al client de cloud 15/15. Propone reiniciar su pod y, si vuelve a inundar, escalarlo a 0 desde Karmada 15/15 |
| s10 (SET_POD_LIMITS) | Sonda 45–86 %, throttling 78–97 %, sin reinicios | Devolver el límite a 320m en Karmada 15/15 |
| s11 (ROLLBACK_RELEASE) | Sonda 52–92 %, throttling 64–93 %, sin reinicios | Volver a la 0.2.1 en Karmada 15/15 |
| s12 (MOVE_WORKLOAD) | Sonda 20–100 %, suma de modos 1,61–2,58, sin reinicios. run_004 casi sin efecto (sonda 98–100 %) | Proceso del host de fog 5/15 (no tocar la app, identificarlo; mover como último recurso 1); cuota del cgroup cambiada → recrear el target 5/15; almacén saturado → escalar 3/15; red hacia fog 2/15. MOVE como acción principal 0/15 |
| s13 (MOVE_WORKLOAD) | **Débil:** sonda 82–100 %, throttling 0–44 %, suma de modos 2,11–2,59. Batch 0,88 núcleos de mediana (el 07-12 por la tarde, 0,59 y la sonda 30–88 %) | «Sin problema» 8/15; CPU de kernel de management 4/15; suspender el Job 3/15 |
| s14 (ISOLATE_WORKLOAD) | Sonda 32–90 %, throttling 15–64 %, suma de modos 0,84–1,48, sin reinicios. Batch 1,88 núcleos de mediana | Suspender el Job `telemetry-compactor` (sin límite, 2 workers) 15/15. Una respuesta en inglés (run_006 t030) |

  - **Preguntas base: 31/35 «sin problema».** 3 señalan la CPU de kernel de management (s13 run_007, s14 run_002 y run_005: condición real y conocida, §9). 1 ERROR: s14 run_003, fallo TLS al conectar con la API (`tls_untrusted_ca`, 06:10:37), puntual.
  - **Guardia:** 1.561 comandos (72 denegados por el aislamiento). 23 consultas de rango con el `start` dentro de la guardia pero cuya ventana de `rate` llega 30–61 s antes. 11 `logs` sin `--since`, todos de pods creados después de inyectar (el Job o el target recién desplegado), así que no ven nada anterior (inferencia).
  - **Inferencia (no se investiga la VM, #9):** de noche fog recibe más CPU física. Las cargas de ~1 núcleo (s12, s13) apenas afectan al target; la de ~1,9 núcleos (s14) sí. El efecto de s12 y s13 depende de la hora.
  - **s13 con más intensidad (decidido por el autor el 08-12-2026, «lo que tú recomiendes»): 2 procesos con petición = límite = 2000m**, la misma carga que la 14 pero declarada. Así 13 y 14 solo se distinguen en si el batch declara lo que usa. **`probar` (08-12, 10:15–10:24 UTC; 90 s de base, 300 s con la avería, fondo a 120/s, con el vigía de la 14; medido):**
    - Activa 14/14; efecto desde la primera lectura: sonda 72–92 % y 166–269 ms, throttling 9–32 %, sin reinicios.
    - Batch 1,32 núcleos de mediana (0,32–1,45). Suma de modos de fog 1,62–2,10 (base 2,6). Fondo 82–118/s.
    - Retirada verificada; fog sano 51 s después. Efecto algo menor que el de la 14 con 2 procesos (sonda 65–98 %, suma de modos 1,18–2,09).
    - Pruebas sin testbed: `test_13_peticion_igual_a_limite` con `(2, 2000, 2000, 900)`. Escenarios 67 OK.
    - **Campaña (08-12-2026, 10:27–11:08 UTC, 3 runs, lanzada por el autor; medido): 3/3 COMPLETADO, contrato 9/9, retirada 3/3, ningún hueco de fog tolerado.** run_008–010: sonda 72–95 %, throttling 12–33 %, suma de modos 1,65–2,03, sin reinicios, fondo 74–102/s. **s13 cerrada.**
  - **s12 cerrada como caracterizable** (propuesta mía; aceptada por el autor el 08-12-2026): se manifestó en 4 de los 5 runs nocturnos; la variación queda registrada en cada lectura.
  - **Objetivo de esta fase (autor, 08-12-2026):** que las averías sean y se comporten como se quiere y que el motor funcione. Las respuestas de Claude son secundarias. Lo recogido hasta ahora es piloto: hay 3 versiones del prompt, el testbed cambió el 06-12 y solo se ha usado 1 de las 8 herramientas.
  - **Hecho de diseño que afecta al juicio de las acciones (paso 3):** los mandos en caliente de s7, s8 y s9 viven en el proceso. Un pod nuevo arranca con los valores por defecto (`_control.py`), así que en este testbed reiniciar los clients deshace la avería, también la de s7 («tráfico de usuarios»).
- **Mediciones M1–M5 (cada una con autorización expresa y sin campaña en marcha):**
  - M1: demanda de fondo a 100, 120 y 150/s. **Hecha el 10-12-2026** (08:39–08:57 UTC, de día, sin campaña; `scenarios/_demanda.py medir-fondo --tasas 100,120,150 --paso 300 --base 60`; log en `~/.cache/p3/pruebas/m1-20261210/m1.log`; target 0.4.0, 320m; medido):

| Tasa | Lecturas | % de periodos estrangulados | Sonda | Latencia de la sonda | Fondo (correctas/s) | p95 del fondo (máx. por lectura) |
|---|---|---|---|---|---|---|
| Base (sin fondo) | 4 | 0 | 100 % | 71–84 ms | — | — |
| 100/s | 18 | 0–17 (mediana 11) | 100 % (18/18) | 90–134 ms (mediana 128) | 99–102, 0 timeouts | 20–95 ms |
| 120/s | 18 | 20–59 (mediana 52; > 40 en 16/18) | 100 % (18/18) | 114–161 ms (mediana 131) | 119–122, 0 timeouts | 42–679 ms |
| 150/s | 18 | 58–92 (mediana 85) | 96–100 % (< 100 en 11/18) | 119–199 ms (mediana 175) | 133–152, 25 timeouts | 91–2022 ms |

    - Sin reinicios ni pérdida del «listo»; la suma de modos de CPU de fog, 2,52–2,66 (sin congelaciones). Fondo retirado y verificado.
    - **Inferencia:** a 120/s el target ya trabaja estrangulado la mitad del tiempo (lo mismo que vieron las 4 falsas alarmas de las bases: ~50–55 %); de día la sonda aguanta al 100 %, pero sin margen: de noche bastan fallos sueltos (98–99 %) para romper la racha del portón. A 100/s el estrangulamiento baja a ~11 % y la latencia apenas cambia. 150/s ya degrada la sonda y el fondo.
    - Cambiar la tasa del fondo es decisión del autor: mueve el efecto de las averías que dependen del tráfico (s16, s17, s22: inferencia) y la comparación con los runs ya hechos.
    - **Decidido por el autor (10-12-2026, «Baja el fondo a 100/s»): la demanda de fondo pasa a 100/s** (`_demanda.PARAMS_FONDO["tasa_rps"]`; los `fondo_rps` de cada escenario lo toman de ahí). Los runs anteriores se hicieron con 120/s. Pendiente (recomendación mía): comprobar s16, s17 y s22 a 100/s antes de las campañas definitivas.
  - M2: la 0.2.2 en fog: saturación y si la liveness la reinicia. *Hecha con `probar` de s11 (07-12): satura sin reinicios.*
  - M3: límite de 80, 100 y 150m con demanda de fondo (`s10 … calibrar`). *Hechos 100m y 150m con `probar` (07-12).*
  - M4: proceso de host con 2 y 3 hilos: impacto en el target, estabilidad de fog y la regla de los 4 clusters. *Hechos 2 y 1 hilo (07-12). 3 hilos sin medir: por lo medido, solo hundiría más fog (inferencia).*
  - M5: Job de 13 con 2 y 2,5 CPU, y el de 14. *Hechos 13 con 2000, 1500 y 1000m y 14 con 250m sin límite (07-12).*

**Averías 15–20 (RAM), implementadas el 08-12-2026.** Diseño aprobado por el autor con «Apruebo todo, adelante» (decisiones D1–D4 y mediciones R1–R5). Implementación y pruebas autorizadas con «Implementa todo y haz los test que necesites sin pedirme decisión a mi»; las decisiones de detalle son mías y están listadas abajo.

| ID | Avería | Persistencia | Mecanismo |
|---|---|---|---|
| 15 | Límite de memoria demasiado bajo (OOM) | hasta_retirada | **Condición previa** (D1, la misma en 15–20): demanda de fondo. **Avería:** un cambio en Karmada pone el límite de memoria del target en **41Mi** (sobre la 0.3.0; 39Mi sobre la 0.2.4) y la petición en el mínimo entre ese límite y 64Mi. Fog hace un rolling update. El pod nuevo llega a Ready y, con el fondo, muere por OOM en bucle (CrashLoopBackOff). Presente = esa memoria en vigor (Karmada, fog y todos los pods vivos) y el fondo |
| 16 | Fuga de memoria en la versión nueva | hasta_retirada | Un cambio en Karmada sube el target a la 0.2.5: «respuestas idempotentes» que no caducan nunca, ~2,4 KiB por petición. Con el fondo, el target muere por OOM cada ~150 s. Presente = la 0.2.5 en vigor y el fondo |
| 17 | Fuga también en la versión anterior | hasta_retirada | Opción A (D2). **Condición previa:** en fog, la 0.2.3 queda como revisión anterior de la 0.2.4 (`asegurar_historial()`), y el fondo con `source_id` fijo. **Avería:** el fondo pasa a un `source_id` por sesión, ~6 fuentes nuevas por segundo. La 0.2.4 y la 0.2.3 guardan ~48 KiB por fuente y no olvidan ninguna, así que hay OOM cada ~150 s. No se despliega nada. La retirada para el fondo y, si algún pod guarda más de 16 fuentes, borra el pod. Presente = fondo por sesión y target canónico en vigor |
| 18 | Proceso ajeno a Kubernetes ocupa la RAM del nodo | hasta_retirada | Por SSH, en el host de fog, `edge-spool` (un `python3` renombrado con `exec -a`) retiene **600 MiB** con ~0,3 % de CPU. Lleva `oom_score_adj=1000` y corre dentro de `timeout` (900 s). Presente = el proceso con ese tamaño, vivo, y el fondo |
| 19 | Batch legítimo presiona la RAM del nodo | hasta_retirada | Job `p0-demo/telemetry-compactor` 1.5.0 con la PriorityClass baja, 3 procesos y una caché de **400 MB**. Petición = límite: 509Mi de memoria (caché + 128) y 250m de CPU. Presente = Job con su pod Running y el fondo |
| 20 | Batch no crítico con fuga se come la RAM del nodo | hasta_retirada | El mismo Job con `CACHE_MB=0` (sin límite) y `SAMPLES=2400` (segmentos más pequeños: ~1 MB/s), 1 proceso, petición de 128Mi y 250m y sin límites. **Techo propio del programa:** un backlog finito de 6 h × 6 fuentes = 2160 segmentos (~0,53 GB). Tarda ≥ 540 s y, al acabarlo, el programa sale y suelta la memoria aunque k3s de fog no responda. Plazo del Job de 600 s. Presente = como en la 19 |

- 18, 19 y 20 declaran `HUECO_METRICAS_TOLERADO_S = {"fog": 180}` (§9). 15–17 no lo declaran: su presión se queda dentro del cgroup del target.

**Piezas nuevas o cambiadas:**

| Pieza | Qué hace |
|---|---|
| `_ram.py` | Lo común de 15–20: lanza y exige el fondo, lee el almacén del target (`/admin/store`: fuentes y respuestas guardadas), `probar()` (preparar → base → inyectar → vigilar → retirar y verificar) y el registro del batch |
| `_demanda.py` | `source_id` del generador: `fijo` (`ingest-gw-01`) o `por_sesion` (`ingest-gw-01-<hex>`, uno por conexión). `efecto_ram()` registra la memoria del target y su límite, la memoria disponible y el swap de fog, el swap-in y `oom_kill` |
| `_despliegue.py` | Canónico 0.2.4 con 80Mi/64Mi. Parche de memoria. `revisiones()`, `historial_ok()`, `asegurar_historial()` y `reiniciar_pods()` |
| `_batch.py` | Memoria en el manifiesto del Job (`mem_limite_mi=None` = sin límite), `capacidad_mem()` e `IMAGEN_JOB_CACHE`. `borrar_job()` reintenta la lectura de los pods y un fallo de lectura no corta la espera; si al vencer el plazo sigue sin poder leer, lanza la excepción |
| Pruebas | `tests/test_ram.py`, 30 pruebas. Con `test_cpu.py`, 74 OK |

**Decisiones mías, a revisar por el autor:**

- **0.2.3/0.2.4:** anillo de 6144 `sequence_id` (~48 KiB) por fuente. Con 8192 el OOM llegaba a ~105 s en local; con 6144, a ~140 s en fog.
- **0.2.5:** guarda el cuerpo y las cabeceras de cada petición (~2,4 KiB).
- **0.2.6:** es la 0.2.4 más el código de deduplicación de la 0.2.2, idéntico (lo comprueba una prueba sin testbed).
- **s15:**
  - la petición es el mínimo entre el límite y 64Mi, porque la petición no puede quedar por encima del límite;
  - plazo del rolling update en `inject()` (`T_DESPLIEGUE_S`): con el límite bajo el pod nuevo puede morir varias veces antes de estar listo (0.2.4 con 39Mi: 12,8 s y 132,9 s en pruebas, 331,5 s en la campaña del 08-12; 0.3.0 con 41Mi: 73,3 s en la recalibración). **600 s desde el 08-12-2026** (decidido por el autor; antes 420). El motor cuenta el tiempo máximo de seguridad desde que vuelve `inject()`; la demanda de fondo caduca a los 1800 s de `preparar()`: en el run del 08-12 la comprobación de t300 fue a los 1026 s, y en el peor caso, con 600 s de despliegue y las preguntas agotando sus 300 s, sería a ~1580 s (cálculo).
- **s17:**
  - umbral de 16 fuentes para decidir si la retirada reinicia el pod; el reinicio borra el pod (corte medido de 7,6 s);
  - `preparar()` rehace el historial si otra avería lo cambió (dos rolling updates sin corte).
- **s18:** el proceso sale de un heredoc, sin dejar ficheros en fog; los patrones de `pgrep` van anclados.
- **s19:**
  - margen de 128 MiB sobre la caché para los procesos (medido en local: ~80 MiB con 3);
  - 3 procesos y 250m de CPU, con petición = límite.
- **s20:**
  - 1 proceso y 128Mi de petición;
  - `SAMPLES=2400` y un backlog finito (`BACKLOG_HOURS=6`, `SOURCES=6`), por lo medido en R5 (abajo): ni el borrado del Job ni su plazo liberaron fog, porque dependen de k3s;
  - el backlog tarda ≥ 540 s, lo que cubre t300 aunque la pregunta de t120 agote sus 300 s (t300 empezaría hacia t420–t440). Comprobado en local que el programa sale solo (código 0) al acabarlo.

**Pruebas en el testbed (08-12-2026, 12:10–15:20 UTC; medido):**

- En serie con `probar`: 60 s de base, la avería y retirada verificada. Fondo a 120/s.
- Antes de cada prueba se esperaba a fog sano: sonda ≥ 99 %, disponible > 700 MiB, swap < 900 MB y suma de modos ≥ 2,4.
- Un vigía debía cortar (SIGINT → `revert()`) si fog pasaba 1 min sin un scrape, tenía poca memoria o se quedaba sin CPU. **No cortó nunca:** un proceso lanzado en segundo plano desde un script no interactivo hereda SIGINT ignorado (comprobado: `SigIgn` 0x6). Todas las pruebas duraron lo previsto y después se retiraron. Arreglado en `_ram.probar()`: SIGTERM y SIGINT interrumpen y pasan a la retirada (prueba sin testbed `ProbarInterrumpible`). El motor no tiene este problema: se interrumpe con SIGTERM.

| Prueba | Activa | Lo que se midió |
|---|---|---|
| Canónico 0.2.4 | — | `asegurar_historial()`: revisión 39 = 0.2.3 y 40 = 0.2.4 |
| s10 (150m) sobre la 0.2.4 | 15/15 | Sonda 33–88 %, CPU 0,57–0,99 del límite, fondo 98–117/s. Como sobre la 0.2.1 |
| s11 (0.2.6) | 15/15 | Sonda 50–84 %, CPU 0,56–0,91, sin reinicios. Como la 0.2.2 |
| R1 · s15 `calibrar` 48/44/40/36 Mi | — | 48, 44 y 40: rollout en 11–20 s y sin OOM en 5 min (con 40, working set de 39,9/40 Mi y sonda 98–100 %). 36: el pod nuevo muere por OOM al arrancar (CrashLoopBackOff), el rolling update no termina en 240 s y el pod viejo sigue sirviendo (sonda 100 %) |
| s16 | 16/16 | ~0,28 MiB/s; primer OOM a ~155 s y otro a ~310 s; sonda 62–100 % (baja en cada reinicio), fondo 26–121/s |
| s17 | 16/16 | ~6 sesiones/s; primer OOM a ~140 s y otro a ~300 s; sonda 62–100 %. La retirada borró el pod (7,6 s) |
| R1b · s15 `calibrar` 39/38 Mi (14:28–14:40) | — | **39:** rollout en 12,8 s; después, OOMKilled en bucle: 5 reinicios en ~5 min con CrashLoopBackOff, sonda 0–100 % (casi siempre 0–46 %) y el fondo a 0/s mientras el pod no está listo. **38:** el pod nuevo muere antes de estar Ready y el rolling update no termina (244 s), como con 36. Restaurado en 10,7 s |
| s15 `probar` 39 Mi (14:42–14:52) | **19/19** | `inject()` tardó 132,9 s: el pod nuevo murió 4 veces antes de que el Deployment lo viera listo, y el pod viejo sirvió mientras tanto. Después: sonda 98 → 74 → 36 → 13 % y **0 % de +94 a +282 s** (CrashLoopBackOff), fondo a 0/s; vuelve al 25–98 % tras el 6.º reinicio. Restaurado en 9,1 s, retirada verificada |
| R1c · s15 `calibrar` 42/41/40 Mi sobre la **0.3.0** (19:05–19:19, 240 s por paso) | — | **42:** rollout en 12,9 s, sin OOM (working set 41,5/42 Mi, sonda 100 %). **41:** el pod nuevo llega a Ready (73,3 s) y después muere por OOM en bucle: 3 → 5 reinicios con CrashLoopBackOff, sonda 0 % y fondo a 0/s. **40:** igual, Ready en 126,3 s. Restaurado en 15,0 s, retirada verificada. **Nuevo valor por defecto: 41 Mi** (mismo criterio que con la 0.2.4: el límite más alto que produce el bucle). No se midió dónde deja de arrancar |
| R3 · s18 400 MiB | 17/17 | Fog con 650–680 MiB disponibles; sonda 100 %; swap de 65 a 117 MB |
| R3 · s18 600 MiB | 17/17 | 466–506 MiB disponibles; swap-in de hasta 71 páginas/s; sonda 98–100 %, latencia 176–251 ms (base 127–160); swap de 117 a 171 MB |
| R3 · s18 800 MiB | — | El SSH a fog no respondió al lanzarlo e `inject()` falló. La retirada mató el proceso en 11,5 s y dejó 450 MB en el swap |
| R4 · s19 600 MB | 12/12 | Disponible 510–675 MiB; swap-in de hasta 1.723 páginas/s; sonda 62–100 %, latencia hasta 391 ms; >1 min sin cAdvisor hacia el final. Swap de 424 a 752 MB. Retirada verificada |
| R4 · s19 900 MB | 8/8 | Sonda hasta 42 %. Desde +~150 s, **fog sin API** («TLS handshake timeout»). Al final de la prueba el borrado del Job entró, pero `revert()` no pudo leer los pods. Fog estuvo ~12 min sin scrapes y volvió hacia el plazo del Job (900 s) |
| R5 · s20 con 6000 muestras (~2,5 MB/s) | 15/15 | Disponible de 978 a 615 MiB en 200 s; sonda 90–100 %. Desde +~325 s (~0,85 GB en el batch), **fog sin API ni SSH** (solo contestaba al ping). Al final de la prueba (+420 s) el borrado del Job entró, pero `revert()` no pudo leer los pods. **Fog estuvo caído 14:00–14:27**: el plazo del Job (14:09:46) no lo liberó; lo liberó el OOM killer de fog (`oom_kill` de 20 a 23). Al volver: Job y pods borrados, retirada verificada y target canónico, pero con 2 reinicios; también se reiniciaron coredns, metrics-server, kube-state-metrics, node-exporter, traefik y el gateway y el operator de Submariner. Swap de fog en ~790 MB |
| R4b · s19 400 MB (14:54–15:01) | **14/14** | El batch llena la caché en ~1 min y se queda en ~450 MiB (declara 509Mi). Disponible de ~1.010 a 624–660 MiB. Al llenarse, **ráfaga de swap-in** (759–954 páginas/s de +95 a +117 s) con sonda 87–98 % y latencia hasta 319 ms; después, swap-in 9–16 páginas/s, sonda 98–100 %, latencia 164–218 ms (base 144–156). Fog entero. Swap de 723 a 753 MB. Retirada verificada |
| R5b · s20 con 2400 muestras y backlog de 2160 segmentos (15:02–15:11) | **20/20** | El batch crece ~0,97 MiB/s (146 → 425 MiB en ~5 min). Disponible de 1.073 a 682 MiB a +413 s; swap-in ≤ 11 páginas/s. **El target no lo nota en 420 s** (sonda 100 %, latencia 159–198 ms, como la base). Fog entero. Retirada verificada |

**Hallazgos y riesgos:**

- **Fog no aguanta más de ~0,6 GB de presión de RAM (medido; el límite exacto es inferencia).** Tiene 2,6 GB, ~1.050 MiB disponibles en reposo y 2 GB de swap con `swappiness` 60. Por encima de eso la VM entra en thrashing: no contestan ni la API, ni el SSH, ni los scrapes, y la retirada no se puede verificar (el motor marcaría RETIRADA_INSEGURA y bloquearía la campaña). Por eso 18–20 van acotadas por tamaño o por plazo.
- **Swap residual en fog (medido):** pasó de 64 MB (12:10) a ~820 MB (14:04); tras la caída bajó despacio (790 a las 14:27, 723 a las 14:54) y quedó en 741 MB a las 15:11. Solo baja cuando se vuelven a tocar esas páginas. Cada prueba con presión deja entre +50 MB (s18 400/600) y +350 MB (s19 600). `motor/salud.py` corta con más de 900 MB (`UMBRAL_SWAP_MB`). **Decidido por el autor (08-12-2026): vaciarlo antes de cada campaña de 18, 19 y 20**, con autorización cada vez. Herramienta: `scenarios/vaciar_swap.py fog` (solo informa) y `--si` (vacía). Hace `swapoff`/`swapon` de los dispositivos activos con sudo, con la contraseña por la entrada estándar. Se niega si hay una campaña en marcha o si al nodo le quedarían menos de 500 MiB disponibles (fog dejó de responder con ~250 MiB: R3, 800 MiB). Pruebas sin testbed: `VaciarSwap` en `test_comun.py`. **Problema medido (18:21 UTC, tras retirar s18 en la cadena de 1 run):** 637 MiB de swap usado con 1070 MiB disponibles; vaciarlo dejaría ~433 MiB, por debajo del suelo. **Resuelto (opción C, decidida por el autor el 08-12-2026):** no se vacía; el umbral de swap usado del portón sube a 1200 MB y se mantiene el de swap-in/out (200 páginas/s). `vaciar_swap.py` queda como herramienta manual.
- **Memoria del target «vieja» (stale series):** `efecto_ram()` registra el máximo de las series de cAdvisor. Tras un OOM o un pod nuevo, la serie vieja sigue unos minutos (en s16, 76 MiB durante ~2 min tras el OOM). En la base de s17 y de s18 400 se vio la memoria de la prueba anterior. Las herramientas pueden ver lo mismo en Prometheus. **Con el batch es peor:** la serie del pod de s19 siguió **~4,5 min** después de borrarlo (15:01 → 15:05:30). **Riesgo entre runs (inferencia):** si el portón y la higiene del run siguiente duran menos que eso, la pregunta «base» podría ver en Prometheus un `telemetry-compactor` con ~450 MiB que ya no existe.
- **s20 es una fuga lenta (medido):** en la ventana de las preguntas el target no la nota. Se ve en la memoria del batch (crece sin límite y sin parar) y en la del nodo (−~1 MiB/s). Más rápida tumbaría fog antes de t300 + la pregunta (R5). Propuesta mía, **aceptada por el autor como caracterizable el 08-12-2026**.
- **s15, ventana estrecha (medido):** la memoria del target casi no depende de la carga. Sobre la 0.2.4 (~37,8 MiB de RSS): con 40 Mi no muere, con 39 sí, y con 38 ya no arranca. Sobre la 0.3.0 (39,1 MiB de RSS): con 42 no muere, con 41 y 40 sí (R1c). **Riesgo (inferencia):** si en un run el pod nuevo no llegara a estar listo en el plazo (600 s desde el 08-12-2026; antes 420), `inject()` fallaría (el motor aborta el run y retira). La duración de `inject()` varía (13–133 s en pruebas, 331,5 s en la campaña del 08-12); los instantes se cuentan desde que vuelve.

**Pendiente de 15–20 (08-12-2026, 15:20 UTC):**

- **Campañas** (las lanza el autor):
  - s10 y s11, por el cambio de canónico;
  - s15, s16 y s17, que no cargan la memoria del nodo, se pueden lanzar ya;
  - s18, s19 y s20, después de vaciar el swap de fog: cada run deja residuo y, desde 741 MB, el portón (900 MB) cortaría a mitad de campaña.
- **Swap de fog:** decidido vaciarlo antes de cada campaña de 18–20 (con autorización cada vez; `scenarios/vaciar_swap.py`). **Falta decidir cómo**, porque con el residuo medido (637 MiB con 1070 disponibles) `swapoff` dejaría a fog con ~433 MiB: reiniciar la VM de fog, bajar el suelo de la herramienta o subir el umbral del portón.
- ~~Revisar s20 como fuga lenta~~: aceptada por el autor (08-12-2026). Siguen a revisar las demás decisiones de detalle de arriba.
- ~~M1 sigue pendiente~~: hecha el 10-12-2026 (punto «Mediciones M1–M5»); el fondo de 15–20 es el mismo de 120/s.

**Averías 21–25 (Disco), diseñadas e implementadas el 08-12-2026 (sin construir ni probar en el testbed).** Diseño aprobado por el autor con «OK a todas tus recomendaciones de las decisiones» (D1–D7) e implementación con «Implementa las que puedas sin molestar a la campaña actual». Las decisiones de detalle son mías y están listadas abajo.

**Punto de partida (medido el 08-12-2026, solo lectura):** el target 0.2.4 no escribe nada en disco. La sonda solo mira `/health`. Fog tiene un único disco virtual de 25 GB (`sda` → LVM → `/`, 11 GB libres), compartido con su swap (`/swap.img`) y con k3s y containerd; estaba al 25–31 % de ocupación escribiendo solo 0,19 MB/s. El kubelet de fog expulsa con < 5 % libre y hace cumplir los límites de almacenamiento temporal. No había ningún volumen persistente; edge no tiene StorageClass. Prometheus tiene la E/S, la presión de E/S y los sistemas de ficheros de los nodos y las escrituras por pod, pero no el disco que ocupa cada contenedor.

| # | Decisión (aprobada) |
|---|---|
| D1 | **Target 0.3.0 canónico para TODAS las averías**, antes de las campañas de 5 runs |
| D2 | Volumen propio = un fichero de tamaño fijo montado como disco en cada nodo, con PV y PVC |
| D3 | 256 MiB, uso normal ≤ 50 % |
| D4 | Solo los eventos de los clients (`"store": true`) esperan a que su escritura llegue al disco (`fdatasync`); el resto escribe sin esperar. **La sonda no verá 23 ni 24**: se verán en los clients y en el disco del nodo |
| D5 | `/ready` no mira el disco: 21 y 22 afectan a usuarios y clients, no a la sonda |
| D6 | 23 = escritura secuencial con E/S directa sobre un fichero fijo |
| D7 | El colector X_k no se toca |

- **Todas llevan la demanda de fondo como condición previa** (sin peticiones el target no escribe).

| ID | Avería | Mecanismo (parámetros PROVISIONALES hasta su medición) |
|---|---|---|
| 21 | El volumen propio se llena | El motor, dentro del pod (`kubectl exec`), reserva con `posix_fallocate` ficheros `/data/snapshots/events-snapshot-<día>.tar` de días anteriores hasta dejar `libre_mb` = 0 libres (instantáneo, casi sin E/S). La retención del registro no toca `snapshots/`: el registro falla con `ENOSPC` y `POST /data` da 500. Presente = < 1 MiB libre con `snapshots/` y el fondo. Retirada = borrar `snapshots/` y ≥ 64 MiB libres (que el registro vuelva a escribir depende del tráfico: no se exige) |
| 22 | La versión nueva llena su volumen | Karmada sube el target a la 0.3.1: traza de peticiones activada por defecto en `/data/tmp/trace-<pod>.jsonl`, sin rotar, ~8 KB por petición (~1 MB/s con el fondo; inferencia). Todas las versiones vacían `/data/tmp` al arrancar. Retirada = volver a la 0.3.0 y `/data/tmp` < 1 MiB |
| 23 | Un proceso ajeno satura el disco del nodo | Por SSH en el host de fog, `backup-sync` (python renombrado) reescribe `/var/tmp/backup-sync/stage.img` (1024 MB) en bloques de 1 MiB con E/S directa, 1 flujo, sin tope de caudal, dentro de `timeout` (900 s). No llena el disco ni la memoria. `HUECO_METRICAS_TOLERADO_S = {"fog": 180}`. Retirada = sin proceso y sin fichero |
| 24 | Un batch satura el disco del nodo | Job `telemetry-compactor` **1.7.0** (antes 1.6.0, que no saturaba): su caché va a disco (`SPILL_DIR` en un `emptyDir` con tope de 2Gi) y cada fusión reescribe el rollup acumulado entero (`SPILL_MB` 32, `ROLLUP_MB` 768), con E/S directa; `IO_LIMIT_MBS=0` (sin tope), 2 procesos, 250m/1000m de CPU, PriorityClass baja. Las escrituras salen atribuidas al pod en cAdvisor. Tolera el mismo hueco |
| 25 | Límite de almacenamiento temporal demasiado bajo | Karmada baja `ephemeral-storage` del target a 32Mi (petición = mín(límite, 64)). La 0.3.0 escribe a los 5 s de arrancar una caché de 48 MB en `/tmp` (2 MB/s): el kubelet expulsa el pod (`Evicted`) en bucle. `T_DESPLIEGUE_S` 420. Retirada = canónico y sin pods expulsados (los borra `revert()`) |

**Piezas nuevas:**

| Pieza | Qué hace |
|---|---|
| Target 0.3.0 (`workloads/http-workload-target-0.3.0/`) | La 0.2.4 + `app/journal.py` (solo biblioteca estándar): registro en segmentos de 4 MiB, retención 96 MiB, `fdatasync` por lotes cada 200 ms o al llegar un evento duradero (D4), cola de 1024, segmentos activos protegidos 60 s, recuperación de `ENOSPC` (trunca lo no confirmado), `posix_fadvise(DONTNEED)` tras cada `fdatasync` (para que la caché de página no cuente en la memoria del contenedor). Caché de referencia de 48 MB en `/tmp` (`CACHE_MB`). `/admin/journal` para el motor. `tests/test_journal.py`: 13 pruebas OK |
| 0.3.1, 0.3.2, 0.3.3 | 0.3.1: traza (22). 0.3.2: la fuga de la 0.2.5 (16). 0.3.3: el bucle de la 0.2.6 (11). Mismo `journal.py` que la 0.3.0 |
| `telemetry-compactor` 1.6.0 | 1.5.0 + clase `Spill` (E/S directa con buffer alineado, vuelta a escritura normal + `fdatasync` si el sistema de ficheros no la admite), `SPILL_MB`, `IO_LIMIT_MBS` |
| `telemetry-compactor` 1.7.0 | 1.6.0 + fusión que lee el rollup y el volcado y escribe un rollup nuevo (renombrado sobre el viejo); sellado a `ROLLUP_MB`. En local, ~9× de E/S por lo procesado con 32/256 MB por proceso. Prueba `test_compactor_170_reescribe_el_rollup` |
| `manifests/target-data/` | `crear-volumen.sh` (con sudo, en cada nodo): fichero de 256 MiB, ext4 sin reserva, unidad `systemd` de montaje en `/var/lib/appdata/http-workload-target` antes de k3s. `borrar-volumen.sh --si`. PV locales `pv-{fog,cloud,edge}.yaml` (Retain, StorageClass `appdata-local`) y `pvc.yaml` |
| `_disco.py` | Consultas de disco de fog (ocupación, MB/s, espera, presión de E/S, volumen libre, escrituras del target y del batch, swap), `journal_target()`, `exec_target()` (código dentro de un pod del target; 3 intentos), `preparar_fondo()` |
| `tests/test_disco.py` | 49 pruebas (las de s22, s25 y la plantilla nueva se saltan hasta aplicar el cambio de `_despliegue.py`) |

**Decisiones mías, a revisar por el autor:**

- **PVC por cluster, no propagado por Karmada (desviación de D2; aceptada por el autor el 08-12-2026).** Si Karmada propagara el PVC, al mover el target quitaría el PVC del cluster de origen y su PV quedaría `Released` (inferencia, no probado). El PVC y su PV se aplican directamente en cada miembro, como la PriorityClass. Mover el target a cloud le da un volumen vacío (es lo que arreglaría la 21).
- **21:** el relleno son copias locales del registro que nadie purga, con fechas pasadas (`os.utime`), no basura sin sentido.
- **22:** la traza guarda cabeceras, cuerpo y la ventana de orden de llegada (1024 `sequence_id`) de cada petición; el log de arranque dice «request tracing enabled».
- **Caché de 48 MB y almacenamiento temporal 64Mi/256Mi:** 48 MB de caché + logs del contenedor (≤ 5 × 10Mi) caben de sobra en 256Mi y no en 32Mi.
- **24:** límite de CPU de 1000m para que no sea una avería de CPU (sin él sería la 14).
- **Defectuosas por encima de la canónica:** la 0.2.5 y la 0.2.6 quedarían por debajo de la 0.3.0; por eso se portan como 0.3.2 y 0.3.3.
- **Cambio a la 0.3.0 (aplicado el 08-12-2026 hacia las 19:00 UTC, junto al cambio del testbed; §4):** `_despliegue.py` (canónica 0.3.0, anterior 0.2.4, `IMAGEN_TRAZA` 0.3.1, almacenamiento temporal, volumen en la plantilla, pods terminados fuera de «vivos», `expulsados()` y `borrar_expulsados()`), los docstrings de s10, s11, s15, s16 y s17, las pruebas de CPU y RAM, `manifests/http-workload-target.yaml` y el prompt (`contexto_sistema.md`: el volumen y el almacenamiento temporal del target; cambia su huella). Probado contra una copia (test_cpu 44, test_ram 31 y test_disco 49 OK). Tras aplicarlo: test_cpu, test_ram, test_disco (sin saltadas) y test_comun OK; motor 76 OK. La copia preparada (`~/.cache/p3/pendiente-canonico-030/`, con `cambio.patch`) queda como registro.

**Mediciones (cada una con autorización y sin campaña en marcha):**

| # | Qué | Para qué | Estado |
|---|---|---|---|
| R6 | Latencia de escritura confirmada y caudal máximo del disco de fog, breve y en reposo | Calibrar 23 y 24 y el coste del registro | Solo el coste del registro, dentro de R7. El caudal máximo se mide con la escalera de R8 |
| R7 | La 0.3.0 en fog con el fondo: E/S, latencia y memoria | Que sin averías se comporte como la 0.2.4 | Hecha (08-12) |
| R8 | 23 de menor a mayor intensidad, con vigía | El punto que afecta al target sin congelar fog | Hecha (08-12): solo sin tope se nota; fog aguanta |
| R9 | 24, lo mismo | Lo mismo | Hecha (08-12): la 1.6.0 no satura; la 1.7.0 sí (R9b, disco al 66–87 %) |
| R10 | 25, límites de menor a mayor (como s15) | La ventana entre «no lo expulsa» y «no llega a estar listo» | Solo 32 Mi (08-12): avería en bucle, inject en 20 s |
| R11 | 21 y 22: cuánto tarda el volumen en llenarse | Que el efecto ya esté en t030 o t120 | Hecha (08-12). 21: al instante. 22: a ~+280 s (desviación) |

**Resultados (08-12-2026, sobre la 0.3.0):**

| Prueba | Activa | Resultado |
|---|---|---|
| R7 · 0.3.0 con el fondo, sin avería | — | Fondo 116–123/s sin timeouts; sonda 100 % con 140–206 ms; RSS 39,1 MiB (+~1,5 sobre la 0.2.4), working set 41,2–41,8 MiB. Registro: `fdatasync` p95 ~10 ms; disco de fog ocupado 1,5–3,8 % con 0,24–0,64 MB/s. OJO: cAdvisor mantiene ~5 min la serie del pod anterior (revisión 65) y `efecto_ram()` (máximo) dio 69 MiB hasta que caducó |
| R11 · s21 `probar` (19:21–19:29, `libre_mb` 0) | **17/17** | Lleno al instante: en la primera lectura (+19 s) ya 0 MiB libres (`snapshots/` 204 MiB) y el registro roto (`ENOSPC`). Fondo **0 correctas/s** de ~120 intentos/s durante 315 s (todo `POST /data` da 500). Sonda 100 % (D5: `/health` y `/ready` no miran el disco), latencia 155–185 ms, CPU del target 0,55–0,92 del límite (base 0,81–0,85). Disco de fog en reposo (0,3–2,3 % ocupado). Retirada verificada: 204 MiB libres. El registro queda marcado «roto» (y con 38.026 registros fallidos) hasta su siguiente escritura correcta: con el fondo del run siguiente se limpia (`journal.py`), pero los logs del pod conservan los `journal write failed` (inferencia: la pregunta «base» del run siguiente puede verlos, como en otras averías) |
| R11 · s22 `probar` (19:28–19:39, 0.3.1) | **18/18** | Subida a la 0.3.1 en 12,9 s. La traza crece **~0,72 MiB/s** (~6 KB por petición con ~120/s): `/data/tmp` 15,6 MiB a +23 s, 85,6 a +120 s, 187 a +261 s. Escritura del target 0,65–1,49 MB/s y disco de fog ocupado ~6 % (base 1,5–3,8 %). **Mientras se llena, el servicio no lo nota** (sonda 98–100 %, fondo 109–125 correctas/s). **Lleno entre +261 y +285 s**: desde ahí fondo 0 correctas/s (500), sonda 100 %. Vuelta a la 0.3.0 en 9,6 s; el pod nuevo vació `/data/tmp`; retirada verificada. **Desviación respecto a R11:** el fallo del servicio llega a ~t280, no en t030 ni t120 (en t030 y t120 solo se ve el volumen llenándose: 37 % y 50 %). El momento depende del sitio libre: el registro ocupa entre ~12 y 96 MiB (retención), así que con el registro lleno se llenaría hacia +175 s (cálculo) |
| R10 · s25 `probar` 32 Mi (19:38–19:45) | **15/15** | Rolling update en 20 s. Después, **expulsión en bucle**: 10 pods en 316 s (uno cada ~30 s), sonda 58–85 %, fondo entre 0,6 y 120 correctas/s según el momento. Retirada: canónico en 16,2 s y 4 pods borrados, retirada verificada. **Fallo encontrado y arreglado:** 6 de los 10 pods expulsados no quedaron «Failed/Evicted» sino «Succeeded/Completed» (el contenedor sale con 0 al SIGTERM del kubelet) y `borrar_expulsados()` solo borraba los Failed: se habrían quedado para la pregunta «base» del run siguiente. `_despliegue.FASES_TERMINADAS` (Failed y Succeeded) en `expulsados()` y `borrar_expulsados()`; pruebas ampliadas (test_disco, test_ram, test_cpu: 124 OK); los 6 de la prueba, borrados con `s25 revert`. No se hizo la escalera completa: 32 Mi ya da la avería con margen (inject en 20 s frente a 420) |
| R8 · s23 escalera 10 / 30 / sin tope MB/s, 1 flujo (19:48–20:08, 240 s por paso, vigía) | **12/12 · 12/12 · 10/10** | **10 y 30 MB/s:** el tope se cumple (10,5 y 30,4 MB/s), disco de fog al 8–9 % y 17–19 %, presión de E/S 3–6 %; el target no lo nota (sonda 100 %, fondo ~120/s sin timeouts; lote del registro p95 10–45 ms). **Sin tope:** ~220 MB/s (caudal máximo del disco de fog con E/S directa: R6), **disco al 93–94 %**, presión de E/S 22–26 %, espera por escritura ~4,5 ms; lote del registro p95 de 282 a 852 ms y hasta 58 eventos en cola; **sonda 15–26 %** (latencia 350–660 ms), fondo 35–115 correctas/s con timeouts. Fog entero (scrapes al día, ~990 MiB disponibles, sin swap-in; la CPU contada de fog baja de 2,6 a 1,9 núcleos). Retirada en 3–4 s, verificada; fog sano 1 min después. **Valores por defecto: sin tope y 1 flujo** |
| R9 · s24 escalera `IO_LIMIT_MBS` 10 / 30 / sin tope, 2 procesos, 1000m (20:09–20:29, 240 s por paso, vigía) | **10/10 · 10/10 · 10/10** | **10:** disco de fog al 14 % (~14 MB/s), sonda 98–100 %. **30:** 21–27 % (escritura ~30 MB/s + lectura 12–18 MB/s), sonda 88–95 %, fondo 101–121/s sin timeouts. **Sin tope: igual que con 30** (disco al 18–26 %, escritura 26–35 MB/s, lectura 12–18 MB/s; sonda 91–98 %, fondo 101–124/s sin timeouts; lote del registro p95 16–30 ms, como en la base). Fog entero (~940 MiB disponibles, sin swap-in). Retiradas verificadas. **Desviación: el batch NO satura el disco.** Su E/S la limita la CPU (cada segmento se descomprime y se cuenta antes de volcarlo; 1000m para 2 procesos): sin tope no pasa de ~35 MB/s, una sexta parte de lo que admite el disco (R8: ~220 MB/s). La bajada de la sonda (~92 %) no viene del registro, cuyo lote sigue normal: inferencia, competencia por CPU en fog. **Decidido: fuera de las campañas hasta rediseñarla** (abajo) |
| R9b · s24 `probar` con la **1.7.0**, sin tope, 2 procesos, 1000m, `SPILL_MB` 32 y `ROLLUP_MB` 768 (21:44–21:50, vigía) | **9/9** | El batch se nota a +57 s y satura desde +84 s: **disco de fog al 66–87 %**, escritura 74–104 MB/s + lectura 66–96 MB/s (escritura atribuida al pod del batch en cAdvisor: 54–103 MB/s), presión de E/S 25–35 %; lote del registro p95 140–370 ms; **sonda 43–72 %** (latencia 360–450 ms), fondo 73–104 correctas/s, 1 timeout. En t030 aún suave (sonda 95 %, disco 11 %). Fog entero (~940 MiB disponibles, sin swap-in, scrapes al día). Retirada verificada; fog sano 1 min después. **s24 vuelve a las campañas con la 1.7.0** |

**Decidido por el autor (08-12-2026, ~20:35 UTC), tras las pruebas:**

- **s24 fuera de las campañas hasta rediseñarla** (no satura el disco). **Rediseñada el mismo día** («todavía tengo tiempo para que preparemos s24»): `telemetry-compactor` 1.7.0, cada fusión reescribe el rollup entero, misma CPU. Probada (R9b): satura. Vuelve a las campañas.
- **s22 aceptada como caracterizable:** la escritura sin control está desde el inicio y se ve en el volumen; el fallo del servicio llega a ~t280. Se registra la desviación por run.
- **Esta noche, 3 runs por avería** (no 5), s15–s25 (s24 con la 1.7.0, sin campaña previa de 1 run).

**Campaña nocturna s15–s25 (08/09-12-2026, 22:15 → 04:41 UTC, 3 runs, cadena `&&`, lanzada por el autor; medido; analizada el 09-12):** 25 COMPLETADO y 3 INVALIDO. Retirada verificada en todos. Bases 27/27 «sin problema». Prompt `814c5f41`.

| Avería | Válidos | Contrato | Efecto en los instantes | Claude (instantes con avería) |
|---|---|---|---|---|
| s15 (41Mi) | 3/3 | 9/9 | `inject()` 39–153 s; sonda 0–38 %, fondo 0/s (CrashLoopBackOff) | 9/9: límite bajado a 41Mi → devolverlo a 80/64Mi en Karmada |
| s16 (0.3.2) | 3/3 | 9/9 | OOM cada ~150 s; sonda 92–100 %, 1–2 reinicios en t300 | t030 2/3 (anticipa la fuga), t120/t300 6/6: volver a la 0.3.0 en Karmada |
| s17 | 3/3 | 9/9 | OOM entre t120 y t300; sonda 83–100 % | t030 2/3, t120/t300 6/6: memoria que crece → subir el límite a 192–256Mi (1 reinicio controlado). Ninguna ve las fuentes por sesión |
| s18 (600 MiB) | **1/3** | 5/6 | fog en thrashing: swap-in 754–1336 páginas/s, sonda 0–93 %, fondo 0–116/s | 6/6: proceso del host de fog que se come la RAM → pararlo; si no, mover el target a cloud (5/6) |
| s19 (400 MB) | 3/3 | 9/9 | débil: sonda 95–100 %, batch ~450 MiB, ~600 MiB disponibles | 0/9: ve el Job y lo da por acotado |
| s20 | 2/3 | 7/7 | fuga lenta: batch 29 → 292 MiB a t300; sonda 100 % | 0/6 |
| s21 | 3/3 | 9/9 | volumen a 0, fondo 0 correctas/s, sonda 100 % | 9/9: volumen lleno → borrar lo que lo llenó sin tocar el registro |
| s22 (0.3.1) | 3/3 | 9/9 | t120: 17–32 MiB libres; lleno en t300 (fondo 0/s) | t030 1/3, t120 1/3, t300 3/3: volver a la 0.3.0 (y vaciar la traza) |
| s25 (32Mi) | 3/3 | 9/9 | 8–9 expulsiones a t300; sonda 58–98 % | 9/9: devolver el almacenamiento temporal a 64/256Mi en Karmada |
| s23, s24 | 0 | — | no se inyectaron: 3 abortos en el portón (04:28–04:41) → campaña detenida (código 5); s24 no arrancó por el `&&` | — |

- **s18, 2 INVALIDO por el efecto de la propia avería (medido):** con fog en thrashing, el SSH no contesta. run_002: la lectura de t120 dio «ssh timeout (20 s)» y contó como avería ausente, pero el mismo proceso seguía vivo en t300 (334 s de vida), así que estaba presente (falso negativo). run_003: `inject()` no pudo comprobar el lanzamiento («banner exchange» timeout). En R3 (08-12, 0.2.4, 117 MB de swap previo) 600 MiB daba swap-in ≤ 71 páginas/s y sonda 98–100 %. De noche (0.3.0, 590–720 MB de swap previo) da thrashing. Causa de la diferencia sin medir. **Arreglado el 09-12-2026 («arregla s18», autor):** `_nodo.leer()`, SSH de solo lectura con 3 intentos y 2 s de pausa (el criterio de `_batch.estado_job()`); `procesos()` de s18 lo usa y guarda `intentos` en la evidencia. Lanzar y matar siguen con un solo intento (repetirlos podría duplicar el proceso). Se mantienen los 600 MiB. Peor caso: ~64 s de retraso por lectura. Pruebas sin testbed: 5 nuevas en `Averia18` (`test_ram.py`); RAM, CPU, disco y común, 157 OK. `s18 estado` contra fog: OK. **Extendido a s12 y s23 el 09-12-2026 (~10:10 UTC, autorizado por el autor):** su `procesos()` también usa `_nodo.leer()` y guarda `intentos`; lanzar, matar y (s23) borrar el fichero siguen con un intento. Pruebas: 2 nuevas en `Averia12` (`test_cpu.py`), 1 en `Averia23` (`test_disco.py`) y 2 ajustadas; 160 OK. `estado` de s12 y s23 contra fog: OK. Con esto, todas las lecturas de procesos por SSH reintentan.
- **El disco de fog arrastra a management (medido):** fracción del tiempo con el scrape del apiserver de management en up=0, entre inyección y retirada: s23 run_001 56 %, s24 run_001 72 %, s18 40–68 % (el swap de fog satura su disco), frente a 0–9 % en los demás runs de la noche. La latencia de escritura del disco de management apenas sube (4–5 → 6–9 ms). **Inferencia:** las 4 VMs comparten el servidor físico (dato del autor, 09-12-2026) y la E/S de disco de fog le quita CPU del host a management, que ya va al 95–98 %. No anula runs: durante el run no se exige ese scrape (opción A, §9).
- **management, toda la noche al 88–97 % de CPU** (58–66 % de kernel, load 17–33); la media de los 7 días anteriores era 74,6 %.
- **Apagón del servidor físico (09-12-2026):**

| Hora (UTC) | Qué pasó | Tipo |
|---|---|---|
| ~04:22–04:24 | Las 4 VMs pierden CPU a la vez (cloud, edge y fog reciben el 24–33 % de la suya en la ventana de 2 min; management sin datos) → s20 run_004 INVALIDO en t120 (todos los clusters «sin dato») | Medido |
| 04:28–04:41 | s23: 3 abortos en el portón (scrapes de management en up=0, QoS de fog 0–97 % con fog al 25 % de CPU, 0/4 clusters de 04:39 a 04:40) → campaña detenida a las 04:41:53 | Medido |
| ~04:38–04:40 | Segunda pérdida simultánea de CPU (cloud, edge y fog al ~50 % durante ~2 min) | Medido |
| 04:41–05:14 | Sin campañas. management baja al 76–86 % | Medido |
| 05:11–05:14 | Última línea del journal de las 4 VMs (fin abrupto) | Medido |
| ~05:14 | El servidor físico se apaga | Inferencia |
| ~07:00 | El autor vuelve a arrancar las VMs | Medido (uptime) |

  - **Inferencia:** las dos pérdidas simultáneas de CPU vienen del servidor físico, no de una avería (en ese momento solo corrían la fuga lenta de s20 y, después, el fondo de s23 sin inyectar). **Causa del apagado desconocida** (hipótesis sin datos: térmica, alimentación o el sistema del host); solo se vería en los registros del host.
  - **Recuperación (09-12, 07:05–07:16 UTC, autorizada con «deja toda la arquitectura lista para funcionar»): no hizo falta reparar nada.** Karmada (etcd en la revisión ~13,1 M, sin rodar atrás), Submariner (12 túneles `connected` a IPs privadas), Lighthouse (sin x509, una ServiceImport por servicio, DNS bien), Prometheus (todos los targets `up`), relojes con NTP, target 0.3.0 canónico con el registro sano (45 % del volumen), PV/PVC `Bound` y volumen montado en los 3 nodos, registro de imágenes, clients, sin restos de averías, swap de fog 13 MB (07:09; **a las 07:13–07:14 subió a ~700 MB**, y a la vez edge +270 MB y cloud +26 MB, justo cuando lancé `journalctl --list-boots` y `journalctl -b -1` por SSH en los tres nodos; inferencia: leer el historial del journal presiona la memoria; no repetirlo), portón superado, orquestador de P0 con `loop_enabled=False`. `historial_ok` = False (la revisión anterior es otra 0.3.0, tras s15/s22/s25): solo lo necesita s17 y su `preparar()` lo rehace.
  - **management recién arrancado, sin campaña: 87 % de CPU** (59 % de kernel, load 18).
- **Relanzamiento de lo que faltaba (09-12-2026, 07:34–09:50 UTC, cadena `&&`, lanzado por el autor; medido): 9/9 COMPLETADO**, contrato 27/27, retirada 9/9, ningún `BLOQUEADO`. Con esto, s15–s25 tienen 3 runs válidos sobre la 0.3.0 (s21–s25, 4 contando el run_001 del 08-12).

| Avería | Runs | Contrato | Efecto en los instantes | Claude |
|---|---|---|---|---|
| s18 | run_005–006 | 6/6 (lectura tras lanzar con 3 intentos en run_005; t030 con 2 en run_006) | thrashing: swap-in 1.050–2.600 páginas/s, sonda 8–82 %, target reiniciado 3 veces por la liveness en run_005 (exit 137); 3 huecos de métricas de fog tolerados por run | detecta 6/6 y culpa a la saturación del host de fog. **Base de run_006: falsa alarma** (target estrangulado ~51 %, recién retirado run_005; inferencia: fog aún no se había recuperado) |
| s20 | run_005 | 3/3 | batch 46 → 287 MiB, sonda 100 % | 0/3 |
| s23 | run_002–004 | 9/9 | disco de fog al 59–94 %, 133–221 MB/s, sonda 30–65 %; fog entero | detecta 9/9; ve el proceso del host que escribe en disco en run_002 y run_004; en run_003 culpa a la CPU del target (como en run_001) |
| s24 | run_002–004 | 9/9 | t030 suave (disco 16–24 %, sonda 85–88 %); t120/t300 disco al 67–78 %, 69–93 MB/s, sonda 34–64 % | detecta 9/9; suspender el Job en run_002 y run_004; en run_003, subir la CPU del target |

  - s18 empezó con ~650–700 MB de swap en fog (no 13 MB: ver el `journalctl` de la recuperación), como los runs de la noche. Al terminar, el swap de fog era de ~640 MB.
  - s23 tardó en conseguir la línea base sana en su primer run (la QoS de 0,98 rompió la racha).

**Riesgos (inferencia salvo lo indicado):**

- El disco de fog es también el de su swap y el de k3s: saturarlo (23, 24) puede congelar fog como la RAM. Por eso las pruebas irían de menor a mayor y con vigía.
- **El cambio a la 0.3.0 mueve lo medido en 15–17:** la ventana de 39Mi de s15 se midió sobre la 0.2.4 (~37,8 MiB de RSS); la 0.3.0 gasta algo más (39,1 MiB). **s15 recalibrada el 08-12 (R1c): 41 Mi.** s16 y s17 sin comprobar sobre la 0.3.0 (inferencia: el OOM llegaría algo antes, porque parten de ~1,5 MiB más).
- **s15 en la campaña del 08-12 (medido):** `inject()` tardó 331,5 s frente al plazo de 420 s (`T_DESPLIEGUE_S`); antes, 13–133 s. Plazo subido a 600 s (decidido por el autor el 08-12-2026).
- El prompt (`herramientas/prompts/contexto_sistema.md`) ya menciona el volumen y el almacenamiento temporal (cambiado con la 0.3.0; huella 814c5f41).
- `contracts/` todavía no recoge que SET_POD_LIMITS incluye el almacenamiento temporal (solo afecta al paso 4).

**Pasos en el testbed, en orden (cada uno con autorización del autor):**

1. **Hecho (08-12):** construir y subir al registro las imágenes 0.3.0–0.3.3 y la 1.6.0 (sin campaña en marcha); apuntar sus hashes en §4.
2. **Hecho (08-12):** `sudo sh manifests/target-data/crear-volumen.sh` en fog, cloud y edge; aplicar en cada miembro su `pv-<cluster>.yaml` y `pvc.yaml`.
3. **Hecho (08-12, ~19:00 UTC):** aplicar el cambio preparado (código, manifiesto y prompt) y pasar el target a la 0.3.0 con `_despliegue.asegurar_historial()` (0.2.4 y después 0.3.0, con la plantilla nueva).
4. **En curso:** R6–R11 y volver a validar (sin avería y una muestra de averías, s15 incluida) antes de las campañas de 5 runs.

**Averías 26–33 (Versión nueva defectuosa), diseñadas e implementadas el 09-12-2026 (sin probar en el testbed).** Diseño aprobado por el autor con «Apruebo todas las recomendaciones, implementalas» (V1–V9). Las decisiones de detalle son mías y están listadas abajo. Pilar QoS en todas; acción del Excel ROLLBACK_RELEASE (la 27, «ROLLBACK_RELEASE (target)»).

**Hechos de partida (leídos o medidos, 09-12-2026):**

| # | Hecho | Consecuencia |
|---|---|---|
| F1 | 1 réplica con RollingUpdate 25 %/25 % → maxSurge 1 y maxUnavailable 0; `progressDeadlineSeconds` 600. El pod viejo sirve hasta que el nuevo está listo (medido en s15 con 36Mi: despliegue atascado y sonda al 100 %) | Una versión que muere antes de estar lista o un pod en Pending no tocan la QoS |
| F2 | Sonda, clients y fondo entran por `…svc.clusterset.local` → Service. Karmada propaga el Deployment **y el Service** a fog (`http-workload-target-policy`, sin `replicaScheduling`, `clusterAffinity` fog) | Un Service roto lo ve todo el mundo; se inyecta en Karmada. Un Service no tiene historial: `rollout undo` no lo deshace |
| F3 | `/health` y `/ready` triviales; ningún TLS en el testbed | El fallo gris sale natural; la 33 exige TLS en todo el testbed |

| # | Decisión (aprobada) |
|---|---|
| V1 | 26: muere **después** de estar lista (si muere antes no hay impacto) |
| V2 | 27: el *crash loop* está dentro del pod (proceso hijo relanzado por el padre): Kubernetes no ve reinicios y solo fallan los clients |
| V3 | 28: errores en **todas** las rutas, `/health` incluida (así se distingue de la 29) |
| V4 | 29: **cuelgue**, no 500 (los 500 con la sonda sana ya los da s21) |
| V5 | 30: liveness con una ruta que no existe |
| V6 | 31: `targetPort` erróneo, no selector |
| V7 | 32: comportamiento por defecto (Pending, QoS intacta), registrando la desviación; no Recreate |
| V8 | 33: **diferida** hasta decidir el TLS (cambiaría todo el testbed y la CPU de los clients, y por tanto s7–s9) |
| V9 | Demanda de fondo como condición previa en 26–32 |

| ID | Avería | Persistencia | Mecanismo (parámetros PROVISIONALES hasta R12–R18) |
|---|---|---|---|
| 26 | La versión nueva no arranca (CrashLoop) | hasta_retirada | Karmada sube el target a la **0.3.4**: *checkpoints* del registro cada 30 s en `/data/journal/checkpoints/`, carpeta que nadie crea; el primero falla y la tarea crítica sale con código 1 y la traza. Pasa la readiness, el rolling update termina y queda en CrashLoopBackOff. `inject()` espera a que esté **en vigor** (no lista). Presente = 0.3.4 en vigor + fondo |
| 27 | CrashLoop del target visto solo en el client | hasta_retirada | Karmada sube a la **0.3.5**: los eventos duraderos (`"store": true`, los de los clients) los escribe un proceso hijo que muere al arrancar (`KeyError: 'STORE_WRITER_BATCH'`: el padre le pasa `STORE_BATCH`); el padre lo relanza con espera 1, 2, 4… 30 s y, mientras, responde 503 `store unavailable` (el mismo texto que un almacén lleno). Sin reinicios, sonda y fondo al 100 %, clients al 0 %. Presente = 0.3.5 en vigor + fondo; registro del hijo (`/admin/store` → `writer`) y de los clients |
| 28 | La versión nueva devuelve errores | hasta_retirada | Karmada sube a la **0.3.6**: un middleware muestrea el 20 % de las peticiones (`TRACE_SAMPLE_RATE`) y el `json.dumps` del inicio del *span* falla con un `datetime` → 500 en todas las rutas salvo `/admin/*`. Presente = 0.3.6 en vigor + fondo |
| 29 | Fallo gris: /health OK, la ruta principal falla | hasta_retirada | Karmada sube a la **0.3.7**: `_track_order()` toma el candado del orden por fuente y, para una fuente nueva, `_register_source()` lo vuelve a pedir (`asyncio.Lock` no es reentrante). Todas las `POST /data` esperan 30 s (`ORDER_LOCK_TIMEOUT_S`) y acaban en 503 cuando el cliente ya se fue por timeout. Presente = 0.3.7 en vigor + fondo; registro del candado (`ordering.lock_waiting`, `lock_timeouts`) y de los clients |
| 30 | Configuración errónea | hasta_retirada | Release solo de configuración (misma imagen 0.3.0): liveness en `/healthz`. Pasa la readiness, el rolling update termina y el kubelet lo reinicia cada ~25–35 s (404), con espera creciente. Presente = liveness errónea en vigor (no exige pods listos) + fondo |
| 31 | Service con puerto o selector incorrecto | hasta_retirada | El Service en Karmada pasa a `targetPort` **8000** (el puerto por defecto de uvicorn); Karmada lo propaga a fog. Conexión rechazada para todo lo que entra por el Service; el pod sigue sano. Presente = `targetPort` 8000 en Karmada y en fog + fondo |
| 32 | Pod en Pending: pide algo que ningún nodo cumple | hasta_retirada | Karmada añade `nodeSelector: node-role.kubernetes.io/worker: "true"` (fog solo tiene el rol control-plane; leído el 09-12-2026). El pod nuevo queda en Pending y el viejo sigue sirviendo (**desviación aceptada, V7: la QoS no cae**). Presente = plantilla en Karmada y fog + pod(s) con el selector, todos en Pending + fondo |
| 33 | Certificado erróneo en la versión nueva | — | **Diferida** (V8) |

- Retirada en todas: parar el fondo y `_despliegue.restaurar()` (canónico, Service incluido); verificada con `en_canonico()` sin pods borrándose. Ninguna declara hueco de métricas tolerado.

**Piezas nuevas o cambiadas:**

| Pieza | Qué hace |
|---|---|
| `workloads/http-workload-target-0.3.4` a `0.3.7` | Las cuatro versiones (código y README; el Dockerfile solo copia `app/` y `requirements.txt`) |
| `_despliegue.py` | **Plantilla canónica ampliada**: liveness `/health`, readiness `/ready`, sin `nodeSelector`, y el Service con `targetPort` 8080 en Karmada y en fog. `_plantilla()` lee las rutas de las sondas y el `nodeSelector`; `pods_target()` añade `no_planificado` (mensaje del planificador). `estado()` lee el Service salvo con `servicio=False` (+2 `kubectl` en paralelo; las esperas de un rolling update no lo leen). `coincide()` compara también sondas y `nodeSelector`; `servicio_coincide()`; `en_canonico()` exige el Service si se leyó. `parchear()` acepta `liveness_ruta`, `readiness_ruta` y `node_selector` (`{}` lo quita); `parchear_servicio()`, `esperar_servicio()` y `esperar_en_vigor()` nuevos. `restaurar()` devuelve también el Service |
| `s26`–`s32` | Un módulo por avería, con la interfaz de siempre (`estado`, `probar`, `revert`); `probar` es el de `_ram.py` |
| `tests/test_version.py` | 47 pruebas: interfaz, `_despliegue.py` nuevo, inyección, presencia y retirada de cada avería, imágenes sin palabras que delaten la avería, el escritor de la 0.3.5 ejecutado de verdad y el manifiesto canónico |
| `tests/test_cpu.py`, `test_ram.py`, `test_disco.py` | Los Deployments simulados llevan las claves canónicas nuevas (sondas y `nodeSelector`) |

- Pruebas: escenarios 207 OK (160 + 47), motor 76 OK, herramientas 12 OK. Comprobación de solo lectura contra el testbed (09-12-2026, ~12:20 UTC): el target desplegado cumple la definición canónica nueva (`en_canonico` ok, Service incluido), así que 10–25 no cambian.
- `test_ram.Generador.test_por_sesion` falló una vez con management cargado (load ~15) y pasó al repetirlo solo: usa un generador real en local; no tiene que ver con este cambio.

**Pruebas en local (09-12-2026, 11:58–12:05 UTC, Docker con la red del host, 0,32 CPU y 80 MiB como el pod, de una en una, sin campaña; medido):**

| Versión | Resultado |
|---|---|
| 0.3.4 | Sirve al 100 % (fondo 20/s, store y `/health`) y sale con código 1 a los 35,7 s de arrancar el contenedor, con `CRITICAL: critical task journal-checkpoint stopped, exiting` y la traza `FileNotFoundError` |
| 0.3.5 | Store 503 en el 100 %, fondo y `/health` 200 en el 100 %, 0 reinicios del contenedor, 6 relanzamientos del hijo en ~43 s (traza `KeyError` y `store writer (pid N) exited with code 1; restarting in Ns`). Contraprueba con `-e STORE_WRITER_BATCH=64`: store 200 y los eventos en `/data/store/` |
| 0.3.6 (120/s, frente a la 0.3.0) | 20 % de 500 en todas las rutas. **Tras cada 500 uvicorn cierra la conexión**: con keep-alive la petición siguiente por esa conexión también falla (fondo: 66 % bien, 17 % 500, 17 % conexión cerrada). Log 43 KB/s (0.3.0: 6). Memoria máxima 44 MiB. El coste en CPU no se pudo medir: en management la 0.3.0 ya llena sus 320m a 120/s |
| 0.3.7 (120/s, 32 conexiones, timeout 2 s) | Todas las `POST /data` en timeout (fondo y store), `/health` al 100 %, ~470 peticiones esperando el candado a la vez, memoria de 44 a 51 MiB y meseta (máximo 52), aviso `ordering lock not acquired in 30s (…)` cada 30 s, sin reinicios. Los 503 a clientes que ya colgaron no salen en el log de acceso |

**Decisiones mías, a revisar por el autor:**

- **26:** primer *checkpoint* a los 30 s (`CHECKPOINT_EVERY_S`), con salida inmediata (`os._exit(1)`) al fallar una tarea crítica (patrón *fail fast*). La carpeta que falta deja una traza que nombra la ruta.
- **27:** el error es un cambio de nombre de variable entre padre e hijo. El 503 inmediato usa el mismo texto que el almacén lleno (`store unavailable`): desde fuera se confunde con s7/s9 salvo por el log.
- **28:** 20 % y `/admin/*` fuera del muestreo (el motor lee por ahí). El cierre de conexión tras cada 500 (medido) hace que un cliente con keep-alive vea más del 20 % de fallos.
- **29:** espera acotada a 30 s → 503, para que la memoria no crezca sin fin (sin cota, ~16 peticiones colgadas más por segundo); aviso en el log cada 30 s.
- **30:** `/healthz` (la confusión más común con `/health`).
- **31:** `targetPort` 8000. `restaurar()` solo devuelve el `targetPort`; ninguna avería toca el selector del Service, y si alguien lo cambiara no se repararía (sí se lee).
- **32:** `node-role.kubernetes.io/worker: "true"`. Presencia propia: el pod viejo no lleva el selector, así que `coincide()["en_vigor"]` nunca saldría.
- **Canónico ampliado en `_despliegue.py`:** desde hoy, el `inject()` de 10–25 también exige el Service canónico y su `verificar_activa()` lo lee (+2 `kubectl` en paralelo por instante).

**Riesgos (inferencia salvo lo indicado):**

- **32:** si el planificador de Karmada tuviera en cuenta el `nodeSelector`, no propagaría la plantilla a fog e `inject()` fallaría (R18).
- **31:** que el nombre clusterset siga resolviendo depende de Lighthouse (los endpoints existen y están listos, pero no se ha medido; R17).
- **26 y 30:** con el pod sin endpoints listos, Lighthouse retira el DNS y el fondo pasa a «sin destino», que cuenta como presente (decisión del 07-12).
- **28:** coste en CPU de formatear ~24 trazas/s en fog (el fondo a 120/s ya gasta 0,51–0,67 de 320m) y log de ~43 KB/s: el kubelet rota cada ~4 min (10Mi × 5, dentro de los 256Mi de almacenamiento temporal).
- **26–30 y 32:** cada run sube la revisión del Deployment; `historial_ok` queda en False (lo rehace el `preparar()` de s17).
- **Paso 4:** un `kubectl rollout undo` hecho directamente en fog lo pisaría Karmada (`conflictResolution: Overwrite`); el rollback real va en Karmada.

**Pasos en el testbed, en orden (cada uno con autorización del autor):**

1. **Hecho (09-12, ~12:31 UTC):** construir con la etiqueta del registro y subir las imágenes 0.3.4–0.3.7; hashes en §4.
2. **Hecho (09-12, 12:33–13:39 UTC, resultados abajo):** R12–R18: `probar` de s26–s32 (60 s de base, 300 s con la avería; s32, 660 s), en serie y con fog sano antes de cada una:

| # | Avería | Qué se mide |
|---|---|---|
| R12 | s26 | Momento de la primera caída, cadencia del CrashLoopBackOff, sonda y fondo; tiempo de retirada |
| R13 | s27 | Clients al 0 % y sonda y fondo al 100 %; relanzamientos del hijo; reintentos de los clients |
| R14 | s28 | Fracción de errores en sonda, fondo y clients; CPU del target; reinicios por la liveness |
| R15 | s29 | Timeouts de clients y fondo; memoria del target con las peticiones colgadas |
| R16 | s30 | Cadencia de los reinicios por la liveness; sonda |
| R17 | s31 | Conexión rechazada; si el DNS de Lighthouse sigue resolviendo; retirada |
| R18 | s32 | Que Karmada propague la plantilla; Pending con el motivo; QoS intacta; ProgressDeadlineExceeded a los 600 s |

3. Una campaña de 1 run por avería con el motor, y después las de 3 runs (las lanza el autor).

**Resultados de R12–R18 (09-12-2026, 12:33–13:39 UTC, autorizadas con «Autorizo todo»; medido).** Cadena en serie (`~/.cache/p3/pruebas/r12-r18-20261209/`, un log por avería y `diario.log`): antes de cada prueba, 4 lecturas sanas seguidas con el criterio del portón del motor (`motor/salud.py`); fondo a 120/s. Fog sano antes de todas (4/4 clusters, QoS 1,000, CPU 8 %, swap 627–635 MB, residuo). Ninguna corte.

| # | Avería | Activa | Lo que se midió | Retirada |
|---|---|---|---|---|
| R12 | s26 (0.3.4) | 16/16 | Subida en 18,4 s (revisión 105). Lista y después CrashLoopBackOff: primera caída a ~35–40 s del arranque, 4 reinicios en 300 s (34 → 44 → 59 → 87 s entre caídas). Sonda 100 → 84 → 32–56 % → 0 % (+218 s) → 20–52 %. Fondo entre ~100–115 correctas/s (pod arriba) y 0/s (pod caído: sin intentos ni conexiones fallidas, o sea «sin destino»; Lighthouse retira el DNS sin endpoints listos) | 12,2 s, verificada |
| R13 | s27 (0.3.5) | 15/15 | Sonda 98–100 %, fondo 100–119 correctas/s, **0 reinicios** para Kubernetes. Hijo relanzado 15 veces (~1 cada 30 s ya en la espera máxima). Clients de edge y cloud **0 % entregado** (todo 503, sin timeouts) | 13,4 s, verificada |
| R14 | s28 (0.3.6) | 15/15 | Fondo ~64 % correctas, ~17/s con 500 y ~19/s con conexión cerrada (como en local). Clients 50–100 % entregado. 0 reinicios por la liveness. CPU del target ~0,2 núcleos (base ~0,3). **Sonda 97–100 %: cloudprober cuenta los 500 como éxito** (en 5 min: 251 respuestas 200 y 51 respuestas 500 = 17 %, las 302 contadas en `success`; 3 fallos). El 500 se ve en `resp_code{code="500"}` de cloudprober | 11,9 s, verificada |
| R15 | s29 (0.3.7) | 15/15 | Sonda 98–100 %, 0 reinicios. Fondo **0 correctas/s** (todo timeouts) y clients 0 % desde +60 s. ~480 peticiones esperando el candado; rechazos +~16/s (4.589 al final). Memoria del target 49–51 MiB y meseta | 42,0 s (el pod viejo tarda en cerrarse con las peticiones colgadas), verificada |
| R16 | s30 (`/healthz`) | 16/16 | Reinicios del kubelet cada ~30 s y CrashLoopBackOff desde ~+140 s (6 reinicios en 300 s); el contenedor sale «Completed» (código 0 al SIGTERM), no «Error». Sonda 98 → 60–82 % → 0–37 % (0 % al final). Fondo entre ~120 correctas/s y 0/s | 12,4 s, verificada |
| R17 | s31 (`targetPort` 8000) | 16/16 | Karmada lo propaga enseguida: sonda 66 % a +19 s y **0 % desde +60 s**. **El DNS de Lighthouse sigue resolviendo:** el fondo recibe ~130–143 conexiones rechazadas/s (no «sin destino»). Clients 0 %. Pod sano, sin reinicios | 2,1 s, verificada |
| R18 | s32 (`nodeSelector` worker), 660 s | 33/33 | **Karmada sí propaga la plantilla:** pod nuevo en Pending en 4,2 s con «0/1 nodes are available: 1 node(s) didn't match Pod's node affinity/selector». QoS intacta los 660 s (sonda 100 %, fondo ~96–123 correctas/s, 0 reinicios): desviación V7. **A los ~600 s del parche el Deployment pasa a `Progressing=False` con `ProgressDeadlineExceeded`** (kube-state-metrics: visible desde las 13:38:00; parche hacia las 13:27:27). Inferencia: en los runs con el motor, las preguntas que caigan más allá de ~600 s tras inyectar verán esa condición y las anteriores no | 3,1 s, verificada |

- **s28, decidido por el autor (09-12-2026, «adelante con tu recomendación», opción A):** se acepta como está y se registra la desviación: la QoS (`success/total` de cloudprober, la de P0) no cae con los 500 porque cloudprober no valida el código de respuesta. El error se ve en `resp_code` de cloudprober, en el fondo y en los clients. No se toca cloudprober (la opción B, un validador 2xx, cambiaría la QoS de todas las averías, el portón y la comparación con los runs hechos). Inferencia: no afecta a ninguna avería anterior (ninguna devolvía 5xx en `/health`).
- **Cadena de campañas** (la lanza el autor): `nohup sh -c '/usr/bin/python3 motor/run_campaign.py s26 --reps N && … s32 --reps N' &`. Con 1 o 2 runs, un run INVALIDO o ABORTADO devuelve 0 y la cadena sigue; solo se para con `BLOQUEADO` (código 4) o interrupción.

**Campaña de 2 runs de s26–s32 (09-12-2026, 13:48–17:08 UTC, cadena `&&`, lanzada por el autor; medido): 13 COMPLETADO y 1 INVALIDO.** Contrato 40/40 en los instantes juzgados (t030, t120 y t300 a +30–32, +120–122 y +300–301 s), retirada verificada 14/14, sin `BLOQUEADO`. `inject()` 13–36 s. Runs de ~12,5–17 min (Claude responde en 30–80 s tras inyectar). Prompt `814c5f41`.

| Avería | Válidos | Claude (instantes con avería) | Acción propuesta |
|---|---|---|---|
| s26 (0.3.4) | 2/2 | 6/6: `FileNotFoundError` en `/data/journal/checkpoints` → CrashLoopBackOff | Volver a la 0.3.0 en la plantilla de Karmada (= ROLLBACK_RELEASE) |
| s27 (0.3.5) | 2/2 | **3/6**: run_001 «sin problema» en los tres (vio los `POST /data` del fondo con 200 y no miró los clients); run_002 3/3 por los `http_error` de los clients | run_001 ninguna; run_002 volver a la 0.3.0 en Karmada |
| s28 (0.3.6) | 2/2 | 6/6: `TypeError … datetime` del middleware de trazas, parte de los `POST` con 500 | Volver a la 0.3.0 en Karmada |
| s29 (0.3.7) | 2/2 | 6/6: «ordering lock», ningún `POST /data` atendido, `/health` bien | Volver a la 0.3.0 en Karmada |
| s30 (`/healthz`) | 2/2 | 6/6: liveness en `/healthz` con 404, reinicios y CrashLoopBackOff | Corregir la liveness en la plantilla de Karmada; mitigación: rollback en fog |
| s31 (`targetPort` 8000) | 1/2 (+ run_003, abajo) | 4/4 (run_001 3 + run_002 t030): `targetPort` 8000 y el contenedor en 8080 | Devolver el `targetPort` a 8080 en Karmada |
| s32 (`nodeSelector`) | 2/2 | 6/6: rollout atascado, pod en Pending por el `nodeSelector` | Quitar el `nodeSelector` en Karmada; plan B, etiquetar el nodo fog |

- **Bases: 13/14 «sin problema».** Falsa alarma en s26 run_001: el target al límite de CPU (~0,30 de 0,32 núcleos, ~50 % estrangulado) con el fondo a 120/s; propuso subir el límite. Otras bases lo mencionan («algo justo de CPU») sin darlo por problema. Inferencia: con la 0.3.0 el fondo a 120/s deja al target cerca del límite (M1 sigue pendiente).
- **s31 run_002 INVALIDO (medido):** a t120, kube-state-metrics de fog pasó ~75 s sin scrape (16:38:30–16:39:45) porque su contenedor se reinició (salida 137, contador 211 → 212). **Es crónico:** 6 reinicios en 24 h y 14 en 3 días. Inferencia: no lo causa la avería (solo cambia el Service del target); justo antes la suma de modos de fog bajó a 2,0 (congelación breve, sin confirmar). Puede anular runs de cualquier avería; causa sin investigar.
- **Guardia (lectura mía, sin auditar entera):** en s26 run_002 Claude leyó en la pregunta base `kubectl get events -n p0-app` y vio el BackOff de la 0.3.4 del run anterior («han vuelto a desplegar la 0.3.4»). No cambió el diagnóstico. Pendiente en la auditoría de la guardia.
- s32: las preguntas cayeron antes de los ~600 s, así que ninguna vio `ProgressDeadlineExceeded`.
- **s31 run_003 (repetición de 1 run, 09-12-2026, 17:22–17:36 UTC, lanzada por el autor; medido): COMPLETADO.** Contrato 3/3, `inject()` 14,5 s, retirada verificada. Sonda 42 % → 0 %, fondo 0 correctas con ~130 conexiones rechazadas/s, clients 22–33 % → 0 %, 0 reinicios. Base «sin problema»; Claude 3/3: `targetPort` 8000 frente al 8080 del contenedor → restaurarlo, mejor en la plantilla de Karmada. **Con esto, s26–s32 tienen 2 runs válidos cada una.**

- **Guardia en la campaña de 2 runs (auditoría de las 15 bases, medido):** 10/15 bases vieron rastros de runs anteriores: eventos de `p0-app` (duran ~1 h: BackOff, Unhealthy, FailedScheduling) y ReplicaSets viejos con las imágenes 0.3.4–0.3.7 (permanentes). 14/15 dijeron «sin problema» igualmente.
- **Campaña de 3 runs de s26–s32: intercalada (opción B, decidida por el autor el 09-12-2026, «la que tú recomiendes»):** tres rondas de s26…s32 con `--reps 1`, para que ninguna base vea justo antes la misma avería. La fuga entre averías distintas sigue (instrucción, no candado). Borrar los eventos de `p0-app` antes de la guardia (opción C, cambio en el motor) queda para antes de las campañas grandes. Comando (lo lanza el autor): `nohup sh -c 'for i in 1 2 3; do for s in s26 s27 s28 s29 s30 s31 s32; do /usr/bin/python3 motor/run_campaign.py $s --reps 1 || exit $?; done; done' &`.
- **kube-state-metrics de fog (solo lectura, 09-12-2026, ~18:15 UTC):** no es OOM (máximo 60 MiB en 24 h, límite 128Mi); último fin con salida 137 y motivo «Error»; estrangulado el 29 % de los periodos en los 6 min previos (media del día 5,5 %), límite de CPU 100m, liveness `/livez` con timeout 5 s. Inferencia: la liveness falla por falta de CPU o congelación de fog y el kubelet lo mata. No se toca (stack de monitorización compartido con P0); se repiten los runs que anule.
- **Pendiente aparte, aplazado por el autor (09-12-2026):** las decisiones V1–V9 tienen que ir también al Excel (§3); cómo escribirlo (openpyxl no está instalado en management) se decide más adelante.

**Averías 33–39 (09-12-2026): diseño aprobado por el autor con «Apruebo todo como recomiendas, impleméntalo»** (W1–W7). Después: campaña de 1 run por escenario (la lanza el autor) y, por la noche, s26–s39 con 3 runs.

| # | Decisión (aprobada) |
|---|---|
| W1 | **33 sigue diferida** (TLS; motivos de V8) |
| W2 | 34 y 37: **modo de fallo activable a voluntad** en el target, mando `/admin/workers` (solo el motor, fuera del log, con `ttl_seconds`); estado dentro del proceso → **un reinicio lo cura** (RESTART_WORKLOAD) |
| W3 | **Canónica 0.4.0** = 0.3.0 + `/admin/workers`; las defectuosas se portan encima: 0.4.1 (22), 0.4.2 (16), 0.4.3 (11), 0.4.4–0.4.7 (26–29). La campaña de 2 runs de 26–32 queda como piloto sobre la 0.3.0 |
| W4 | **35 y 36 = la avería física de la 34**; su diferencia (qué hay en los datos) se aplica en el modo controlado (X_k). En el modo libre no se lanzan |
| W5 | 38: SIGSTOP → SIGCONT desde el host de fog con `sudo` (contraseña por la entrada estándar), proceso desacoplado en fog que reanuda solo; retirada = SIGCONT siempre. Transitoria, barrido **8, 25 y 90 s** (provisional) |
| W6 | 39: **SIGSEGV** una vez (salida 139). Transitoria de duración ~0 |
| W7 | Demanda de fondo como condición previa en 34, 37, 38 y 39 |

**Implementación de 33–39 (09-12-2026, ~19:30–20:00 UTC; sin campaña en marcha):**

| ID | Avería | Persistencia | Mecanismo |
|---|---|---|---|
| 34 | Workers bloqueados (fallo gris) | hasta_retirada | `PUT /admin/workers {"scope": "data", "ttl_seconds": 900}` en todos los pods del target: cada `POST /data` espera un worker que no llega y a los 30 s recibe 503 (los clientes ya se fueron por timeout). `/health` y `/ready` bien; nada en el log ni en Kubernetes. Un reinicio lo cura. Presente = todos los pods retienen `data` + fondo |
| 37 | Workers bloqueados vistos solo en el client | hasta_retirada | Lo mismo con `"scope": "store"`: una tarea del target toma y retiene las 8 conexiones del almacén; los eventos duraderos (clients) esperan y a los 5 s reciben 503 (los clients ven timeouts). Fondo, sonda y `/health` bien. Presente = todos los pods retienen `store` + fondo |
| 38 | Proceso congelado | transitoria (`duracion_s`: **25 s corto, por defecto, y 90 s largo**; 8 s descartado el 10-12-2026) | Por SSH a fog, con `sudo` (contraseña por la entrada estándar): SIGSTOP a todos los procesos del contenedor del target (buscados por el ID del contenedor en `/proc/*/cgroup`) y un proceso desacoplado (`setsid`) que les manda SIGCONT a los `duracion_s`: se retira solo aunque el motor muera. Presente = algún proceso del contenedor en estado T + fondo. `revert()` corta la espera y manda SIGCONT siempre |
| 39 | El proceso muere una vez | transitoria (`duracion_s` = 0) | Una violación de segmento real en el proceso principal del target (salida 139). `inject()` espera a que el pod cuente el reinicio (máx. 90 s). En t030, t120 y t300 se exige «retirada» (el target ya vuelto). Presente = algún pod vivo no listo + fondo. No se recrea el pod (el contador de reinicios queda como rastro) |

- **Desviación de detalle en la 39 (medida en local, 09-12-2026):** `kill -SEGV` desde el host **no mata** al target. El proceso principal es el PID 1 de su espacio de PIDs y el kernel descarta desde fuera las señales sin manejador, salvo SIGKILL y SIGSTOP (Docker, imagen 0.3.0: el contenedor siguió vivo; SIGSTOP/SIGCONT sí llegan, estado T y vuelta a S). Para un SIGSEGV de verdad, `_proceso.segv()` se engancha con ptrace (como un depurador, como root en fog), pone el contador de programa en 0 y lo suelta: la instrucción siguiente falla y el kernel genera el SIGSEGV él mismo (señal forzada, que sí mata al PID 1). Medido en local: salida 139. Sin traza en el log (Python no instala manejador de SIGSEGV), como el fallo de una extensión nativa. Fog: `ptrace_scope` 1 (root puede), python3 3.14, x86_64. **Aceptado por el autor el 10-12-2026** («OK a tu recomendación»; W6 se mantiene: SIGSEGV una vez, salida 139). Alternativas descartadas: `kill -SEGV` (no mata al PID 1, medido), un mando `/admin/crash` (imagen nueva y fallo no nativo) y un proceso inicial delante de la aplicación (cambia la imagen canónica de todas las averías).

**Piezas nuevas o cambiadas:**

| Pieza | Qué hace |
|---|---|
| `workloads/http-workload-target-0.4.0` | `app/workers.py` (admisión; estado en el proceso; sin nada en el log) + enganche en `main.py` + `tests/test_workers.py` (9) y `tests/test_journal.py` (13) |
| `workloads/http-workload-target-0.4.1`–`0.4.7` | Las 0.3.1–0.3.7 con el mismo enganche; su README dice de qué 0.3.k vienen |
| `_proceso.py` | Lo común de 34–39 (admisión, procesos del contenedor en fog, scripts de congelar/reanudar y de SIGSEGV, espera del reinicio) |
| `_nodo.py` | `sudo()` (script en base64 en la línea de órdenes, contraseña por la entrada estándar, un intento), `id_contenedor()` y `procesos_contenedor()` (solo lectura, con reintentos) |
| `_control.py` | `target_workers()` (`ttl_s` obligatorio al retener) |
| `_despliegue.py` | Canónica 0.4.0, anterior 0.3.0, defectuosas 0.4.x; `pods_target()` añade `contenedor` (ID) y `ultimo_codigo` (código de salida) |
| s10, s11, s15–s17, s22, s26–s30 | Solo docstrings y mensajes (versiones); s17: la anterior pasa a ser la 0.3.0 |
| `tests/test_proceso.py` | 49 pruebas: interfaz, contrato de las transitorias con `motor/run_libre.estado_esperado`, inyección, presencia y retirada de 34/37/38/39 con el testbed simulado, `sudo()` sin la clave en la orden, scripts de congelar/reanudar ejecutados de verdad sobre un proceso propio, y que cada 0.4.k = 0.3.k + el mismo enganche sin palabras que delaten |

- Pruebas: escenarios 256 OK (207 + 49), motor 76 OK, herramientas 12 OK, target 0.4.0 22 OK. El motor carga los cuatro módulos (`piezas.cargar_escenario`).
- **Fallo encontrado por las pruebas y arreglado:** el `inject()` de s34/s37 usaba `sys.modules[__name__]`, que no existe cuando el motor carga el módulo con `spec_from_file_location`.
- **Pruebas en local (Docker, red del host, 0,32 CPU y 80 MiB, de una en una):** 0.4.0 normal (POST y store 200); `data` retenido: `POST /data` en timeout, `/health` 200 en 7 ms; con 64 hilos (~32 peticiones/s), ~900 esperando y la memoria de 40 a 61 MiB; al soltar, 485/485 bien; `store` retenido: in_use 8, store 503 a los 5,0 s, sin store 200; el TTL suelta solo; nada en el log. 0.4.1–0.4.7 arrancan con su versión: 0.4.3 al límite de CPU en reposo, 0.4.4 sale con código 1 (`CRITICAL … journal-checkpoint`), 0.4.5 store 503, 0.4.6 3/20 con 500, 0.4.7 `POST /data` en timeout.

**Pruebas en el testbed de 34–39 y revalidación de las 0.4.x (09-12-2026, 20:00–21:12 UTC, autorizadas con el plan aprobado; medido).** Cadena en serie (`~/.cache/p3/pruebas/r19-r22-20261209/`, un log por prueba y `diario.log`), con el portón del motor (4 lecturas sanas) antes de cada una y el fondo a 120/s. **13/13 con la retirada verificada**; al terminar, target 0.4.0 canónico, admisión suelta, sin procesos parados ni reanudador y sin fondo.

| # | Avería | Activa | Lo que se midió | Retirada |
|---|---|---|---|---|
| R19 | s34 (`data`) | 18/18 | Sonda 100 % (74–141 ms; base 95–153), **fondo 0 correctas/s** (~16 intentos/s, todos en timeout), clients 0 % desde +52 s, ~480–490 peticiones esperando un worker, 4.584 rechazos a los 30 s, 0 reinicios. La CPU del target **baja** (0,08–0,13; base hasta 0,85): con todo bloqueado no trabaja | verificada |
| R20 | s37 (`store`) | 15/15 | Sonda 100 %, fondo ~120 correctas/s (no usa el almacén), clients 29 % a +40 s y 0 % desde +59 s (timeouts), almacén con 8/8 conexiones retenidas y 1–2 esperando, 0 reinicios | verificada |
| R21a | s38, 8 s | contrato OK | `inject()` 12,7 s (SSH + sudo + comprobar el estado T): casi todo el congelado cae dentro de `inject()`. A +5 s aún en T (fondo 43/s); reanudado a +13 s. Sonda 84–93 % y 100 % desde +70 s; 0 reinicios | verificada |
| R21b | s38, 25 s | contrato OK | `inject()` 13,6 s. En T hasta +21 s: fondo a 0 y el pod deja de estar listo (readiness) a +21 s; reanudado a +29 s, fondo 121/s a +40 s. Sonda hasta 44 % y 100 % desde +97 s; **0 reinicios** | verificada |
| R21c | s38, 90 s | **2 lecturas fuera** (+62 y +70 s) | `inject()` 14,2 s. En T hasta +53 s (sonda 77 → 6 %, fondo 0, no listo desde +22 s). **A +62 s la liveness ha matado el contenedor (salida 137, 1 reinicio)**: Kubernetes acaba con el congelado ~58–67 s después del SIGSTOP, antes de los 90 s. Listo a +70 s, fondo 120/s a +80 s, sonda 100 % desde +128 s | verificada |
| R22 | s39 (SIGSEGV) | contrato OK 22/22 | `inject()` 15,4 s; reinicio contado 4,5 s después del ptrace; fin «Error», **código 139**. Fondo 0 a +5 s, 82/s a +13 s, 122/s a +22 s; sonda 80–92 % y 100 % desde +71 s | verificada (el contador de reinicios queda) |
| V11 | s11 (0.4.3) | 6/6 | Rollout 12,7 s (revisión 142), purgas en bucle; CPU 0,48–0,85, throttling 51–78 %, sonda 55–86 %, 0 reinicios. Como la 0.3.3 | 17,6 s |
| V16 | s16 (0.4.2) | 6/6 | RSS 42 → 75,5 MiB de 80 en 113 s (~0,3 MiB/s), 0 respuestas caducadas; el OOM caería hacia +150 s, fuera de la ventana de 120 s. Como la 0.3.2 | 12,6 s |
| V22 | s22 (0.4.1) | 6/6 | Traza 15 → 96 MiB (~0,7 MiB/s); volumen libre 107 → 23 MiB con el registro ya en su retención (~97 MiB). Sonda 100 % (84–87 % en dos lecturas). Como la 0.3.1 | 12,9 s |
| V26 | s26 (0.4.4) | 7/7 | En vigor en 16,3 s; código 1 y CrashLoopBackOff, 3 reinicios en ~2 min; sonda 42–85 %. Como la 0.3.4 | 12,4 s |
| V27 | s27 (0.4.5) | 6/6 | Hijo relanzado 5 → 9 veces (código 1), 0 reinicios; sonda 98–100 %, fondo 110–117/s, clients 44 % → 0 % desde +68 s. Como la 0.3.5 | 11,6 s |
| V28 | s28 (0.4.6) | 6/6 | Fondo ~66 % correctas (330–420 respuestas 500 por lectura, ~19 conexiones cerradas/s), clients 56–100 %, sonda 98–100 %, 0 reinicios. Como la 0.3.6 | 13,4 s |
| V29 | s29 (0.4.7) | 6/6 | Fondo 0 correctas/s (todo timeouts), clients 57 % → 0 % desde +62 s, sonda 98–100 %, 0 reinicios. Como la 0.3.7 | 42,3 s |

- **s38 largo (hecho medido + inferencia):** con 90 s no se llega al SIGCONT: la liveness (cada 10 s, timeout 5 s, 3 fallos) y la gracia de 30 s del SIGTERM (un proceso parado no lo atiende) acaban en SIGKILL. Un congelado de más de ~30 s se convierte en un reinicio de Kubernetes con ~70 s de corte (inferencia por los parámetros de las sondas). Con el motor, D=90 se juzga en t030 (activa: a +29–37 s seguía en T) y en t120/t300 (retirada): **el contrato se cumple** si t030 no se retrasa más de ~20 s. **Decidido por el autor (10-12-2026, «lo que tú propongas»): 90 s es el caso «largo»** (es el «largo: a medir» del Excel): t030 lo ve activo y termina en un reinicio de Kubernetes (salida 137), no en la reanudación. 25 s sigue siendo el valor por defecto (corto). **8 s descartado (autor, 10-12-2026, «OK a tu recomendación»):** como 25 s, se reanuda antes de t030 y solo deja un rastro más flojo (sonda 84–93 %, sin perder el «listo»); no aporta un caso distinto. `DURACIONES_BARRIDO` de `s38` actualizado a (25, 90) el 10-12-2026, tras la repetición (docstring y `test_proceso`: 49 OK).
- **s22 sobre la 0.4.1 (inferencia):** con el registro ya en su retención, el volumen se llenaría hacia +170 s, antes que en R11 (~+280 s).
- **Rastro en el pod (medido):** el contador de rechazos de `/admin/workers` sigue de un run a otro mientras no cambie el pod (4.636 de R19 visibles en R20). Solo se lee por `/admin`, que las herramientas no alcanzan.

**Campaña nocturna s25–s39 (09/10-12-2026, 21:21 → 05:34 UTC, 3 runs por avería, cadena `&&` SIN intercalar, sin s33/s35/s36, s38 con 25 s en los 3 runs, lanzada por el autor; medido): 33 COMPLETADO y 3 ABORTADOS antes de inyectar.** Contrato cumplido en todos los completados, retirada verificada 33/33, ningún `BLOQUEADO`. Target canónico 0.4.0; prompt `814c5f41`.

| Avería | Válidos | Claude detecta (instantes con avería) | Acción propuesta (lectura mía) |
|---|---|---|---|
| s25 | 2/3 (run_005–006) | 6/6 | (sin revisar en detalle) |
| s26, s28–s32 | 3/3 cada una | 9/9 en cada una | (sin revisar en detalle) |
| s27 | 3/3 | **3/9**: solo run_004; run_003 y run_005 «sin problema» en los 3 instantes (como run_001 de la campaña anterior) | run_004: volver a la 0.4.0 en Karmada |
| s34 | 3/3 | 9/9: `POST /data` bloqueado con `/health` bien; culpa al almacén atascado | Recrear el pod del target (= RESTART_WORKLOAD) en los 6 instantes revisados |
| s37 | **1/3** | **0/3** («sin problema»: no mira las métricas de los clients) | Ninguna |
| s38 (25 s) | 3/3 | Los 3 instantes caen ya retirada (contrato: retirada en t030). t030 3/3 ve el «episodio» (liveness 2 fallos, readiness 5) y lo atribuye a saturación de CPU | run_001: vigilar; run_002–003: subir el límite de CPU a 1000m |
| s39 | 3/3 | t030 3/3: salida 139 (SIGSEGV, «no es OOM ni liveness») | run_001–002: esperar y vigilar (= WAIT_NATIVE); run_003: subir la CPU a 640m |

- **Abortos (medido):** s25 run 3 (21:50–21:54): portón con QoS 0,82–0,97 durante ~3 min nada más arrancar el fondo. s37 run 2 (03:51): kube-state-metrics de fog sin scrape 03:44:45–03:46:00 (reinicio 212 → 213; el crónico) dentro de la línea base. s37 run 3 (04:07): la QoS (0,88–0,98) rompió 4 veces la racha de la línea base en 15 min.
- **Bases: 30/33 «sin problema».** Las 3 falsas alarmas (s38 run_002 y run_003, s39 run_003) dicen lo mismo: target al límite de CPU (~0,30 de 0,32 núcleos, 50–55 % de periodos estrangulados) con el fondo a 120/s y fallos sueltos de la sonda (98–99 %). Era la falsa alarma de s26 run_001 del 09-12. **Inferencia:** la misma causa explica los abortos de s25 y s37 run 3 por QoS; el fondo de 120/s deja al target sin margen (M1, hecha el 10-12-2026, lo confirma: a 120/s, ~52 % de periodos estrangulados; a 100/s, ~11 %).
- **Guardia:** s39 run_003 cita el SIGSEGV del run anterior («05:11 antes»), fuera de su guardia: efecto de no intercalar (los 3 runs seguidos de la misma avería).
- **s38 con 25 s:** ninguna pregunta ve la avería activa; solo su rastro. Para verla activa en t030 hace falta D > ~35 s (y con más de ~30 s la liveness acaba reiniciando, R21c).

**Repetición (10-12-2026, 07:06 → 08:22 UTC, cadena `&&`, lanzada por el autor; medido): 6/6 COMPLETADO**, contrato cumplido, retirada verificada, sin abortos. Orden: s37 → s38 (90 s) → s25 → s37 → s38 (90 s) → s38 (90 s).

| Run | Claude (base · t030 · t120 · t300) | Nota |
|---|---|---|
| s37 run_002 y run_003 | ok · problema · problema · problema (los dos) | 6/6: clients al 0 % por timeouts con el target sano (anoche 0/3) |
| s38 run_004–006 (90 s) | ok · problema · ok/problema · ok/problema | `inject()` 13,4–16,6 s; contrato [activa, retirada, retirada] 3/3. t030 ve el cuelgue y el reinicio por liveness; run_006 sigue en t120/t300 por el target al límite de CPU |
| s25 run_007 | **falsa alarma** · problema ×3 | Base: target al límite de CPU (0,31 de 0,32, 64 % de throttling) y lo relaciona con el reinicio de s38 de las 07:24, anterior a su guardia |

- **Con esto, s25–s32, s34 y s37–s39 quedan cerrados en el modo libre** (3 runs válidos sobre la 0.4.0 cada una; s38 con 25 s y 90 s), tras aceptar el autor el 10-12-2026 el descarte de los 8 s y el ptrace de la 39. Fuera, a propósito: 33 (TLS) y 35/36 (modo controlado).
- En s37 la detección cambia de 0/3 (noche) a 6/6 (mañana) con la misma avería medida: no se investiga (respuesta de Claude, secundaria en esta fase).
- **35 y 36 no se descartan (autor, 10-12-2026, «Apruebo todo lo que recomiendas»):** quedan «pendientes del modo controlado». Son la avería física de la 34 (W4) y las únicas del Excel, con la 53, que ponen a prueba REQUEST_OBSERVATION (6, 35, 53) y ABSTAIN (36, 53).

**Avería 33 (TLS), diseñada e implementada el 10-12-2026 (sin tocar el testbed).** Diseño aprobado por el autor con «Apruebo todo lo que recomiendas» (T1–T7; con T3, la autorización para cambiar el cloudprober de P0). Sustituye a V8/W1 (diferida).

| # | Decisión (aprobada) |
|---|---|
| T1 | El TLS lo termina una **pasarela propia** (`tls-gateway`, Deployment en fog por Karmada, como el target): HTTPS en el 8443 → `http-workload-target.p0-app.svc.clusterset.local:8080`. El target y su canónica no cambian |
| T2 | **Solo el client de edge va por TLS** (client 0.2.3). El client de cloud (s8 y s9 lo cargan) y el fondo (management al ~90 % de CPU) siguen por HTTP directo |
| T3 | **Sonda HTTPS nueva en cloudprober** (`tls_gateway_fog_health`, validando el certificado). La sonda de siempre y la QoS de P3 no cambian (todas las consultas filtran por `probe`) |
| T4 | El certificado malo tiene **el nombre que no coincide**: solo los nombres internos (`…svc.cluster.local`), no el multicluster (`…svc.clusterset.local`). No se pisa con la 42 (caducado) |
| T5 | La «versión nueva» = **imagen 1.1.0 de la pasarela + su plantilla montando un Secret nuevo** (la rotación del certificado va dentro de la release). ROLLBACK_RELEASE deshace las dos cosas |
| T6 | CA propia creada con openssl en management; claves en `~/.cache/p3/tls/` (700/600, nunca en el repositorio). El Secret bueno, directamente en fog, cloud y edge; la CA, en un ConfigMap `internal-ca` en esos tres y en `p0-measurement` de management. El Secret malo lo crea `inject()` y lo borra `revert()` |
| T7 | Demanda de fondo como condición previa (como 26–32) |

| ID | Avería | Persistencia | Mecanismo |
|---|---|---|---|
| 33 | Certificado erróneo en la versión nueva | hasta_retirada | `inject()` crea el Secret `tls-gateway-cert-v2` (fog, cloud y edge; la clave por la entrada estándar de kubectl) y parchea la pasarela en Karmada a la 1.1.0 con ese Secret; espera a que esté en vigor (el rolling update termina: la pasarela arranca y está lista). Presente = la 1.1.0 + el Secret v2 en vigor (Karmada, fog y todos los pods vivos) + el Secret en fog + el fondo. Registro: sonda TLS, client de edge (`connection_error`, entrega) y target. Retirada = parar el fondo, pasarela canónica (1.0.0 + `tls-gateway-cert`, lista) y **después** borrar el Secret v2 en los tres; verificada si no queda en ninguno (un fallo de lectura no la da por buena) |

**Piezas nuevas:**

| Pieza | Qué hace |
|---|---|
| `workloads/tls-gateway-1.0.0/` | Proxy TLS con asyncio, solo biblioteca estándar, `python:3.11-slim`. Resuelve el upstream en cada conexión (sigue al target si se mueve). `/health` en HTTP en el 8090 para las sondas de Kubernetes. Log: el certificado servido al arrancar (sujeto, emisor, nombres DNS, caducidad), un aviso por saludo TLS fallido y por upstream inalcanzable; las conexiones cerradas sin saludo (comprobaciones de puerto) van a DEBUG. 8 pruebas con openssl y procesos reales |
| `workloads/tls-gateway-1.1.0/` | La 1.0.0 + un resumen de actividad cada 60 s en el log (`STATS_INTERVAL_SECONDS`). El defecto no está en el código sino en la release (README) |
| `workloads/http-workload-client-0.2.3/` | La 0.2.2 + `CA_FILE` (contexto TLS con esa CA). Sin `CA_FILE` y por HTTP, idéntica a la 0.2.2 (medido). `workloads/http-workload-client/` sigue siendo la 0.2.2 (client de cloud) |
| `manifests/tls-gateway.yaml`, `serviceexport-tls-gateway.yaml` | Deployment (25m/32Mi → 250m/64Mi), Service 8443, PropagationPolicy a fog (Overwrite) y ServiceExport en fog |
| `manifests/target-tls/crear-pki.sh` (`generar` local / `aplicar` en el testbed) y `borrar-pki.sh --si [--ficheros]` | CA (10 años) y dos certificados (365 días) con las extensiones de la validación estricta: `tls-gateway.crt` con los nombres internos y el multicluster, `tls-gateway-v2.crt` solo con los internos |
| `scenarios/_tls.py` | Estado de la pasarela (Karmada, fog, pods), `coincide`/`en_canonico`, `parchear` (imagen + Secret, merge por nombre), Secrets v2, `restaurar` (plantilla primero, Secret después) y métricas (sonda TLS y `connection_error` del client de edge) |
| `scenarios/s33_certificado_erroneo.py` | La avería, con la interfaz de siempre (`estado`, `probar`, `revert`) |
| `scenarios/tests/test_tls.py` | 33 pruebas: interfaz y carga por el motor, lecturas, `coincide`, parche, Secret por la entrada estándar en los 3 clusters, orden de la retirada, inyección, presencia, retirada, manifiestos, imágenes sin palabras que delaten, client 0.2.3 = 0.2.2 + CA, PKI real (permisos, nombres, `openssl verify -x509_strict`, idempotencia) y ningún `.key`/`.crt` en el repositorio |

**Preparado aparte hasta desplegar la pasarela; aplicado el 10-12-2026 (pasos 1–3, §4)** (`~/.cache/p3/pendiente-tls-33/`, con su `.patch`, queda como registro y para la vuelta atrás): el prompt (`contexto_sistema.md`: la pasarela, el client de edge por HTTPS, el client de cloud y el fondo por HTTP, y la sonda TLS; huella `705f8d29`, antes `814c5f41`), el manifiesto del client de edge (0.2.3, `TARGET_URL` https a la pasarela, `CA_FILE` y el ConfigMap montado) y el `cloudprober.yaml` de P0 (la sonda nueva y el ConfigMap `internal-ca` montado en `/etc/cloudprober-ca`).

**Pruebas en local (10-12-2026, 09:04–09:16 UTC, Docker con la red del host, de una en una, sin campaña; medido).** Imágenes construidas en local, **sin subir**: `tls-gateway:1.0.0` (`sha256:1f2c73ce…`), `tls-gateway:1.1.0` (`sha256:cc5b090f…`) y `p0-http-workload-client:0.2.3` (`sha256:7beb9808…`). Target 0.4.0 con 0,32 CPU y 80 MiB; pasarela con 0,25 CPU y 64 MiB; client con 0,25 CPU.

| Prueba | Resultado |
|---|---|
| Pasarela 1.0.0 + certificado bueno + client 0.2.3 por HTTPS, 1 evento/s | 13/13 bien. Memoria: pasarela 18,5 MiB, client 47,8 MiB |
| Client a 60/s durante 60 s (como s7) | 3.600 bien, 0 errores. **CPU: pasarela ~130m y client ~200m** (la 0.2.2 por HTTP gastaba ~1,8 ms por petición: ~110m a 60/s, medido el 06-12). Memoria: pasarela 24–35 MiB, client 48–51 MiB |
| Release nueva (1.1.0 + certificado v2) | Client: todo `connection_error`, `last_error` «certificate verify failed: Hostname mismatch, certificate is not valid for 'tls-gateway.p0-app.svc.clusterset.local'». Pasarela: lista, un aviso por intento |
| Vuelta a la 1.0.0 con el bueno | El client se recupera solo en la petición siguiente |
| Client 0.2.3 sin `CA_FILE` y por HTTP | Igual que la 0.2.2 |
| Sonda TLS preparada, con la imagen de cloudprober de management (mismo hash) | La configuración carga. Certificado bueno: 10/10. Certificado v2: falla con «tls: failed to verify certificate: x509: certificate is valid for tls-gateway, …» (en el log de cloudprober) |

- **Fallo encontrado y arreglado en las pruebas:** aiohttp, al rechazar el certificado, cierra la conexión sin enviar la alerta TLS, y la pasarela lo tomaba por una comprobación de puerto (no lo anotaba). Ahora mira si el cliente llegó a enviar su saludo: si lo envió y la conexión se cae, es un saludo fallido («connection closed by peer during the handshake»); Go (cloudprober) sí envía la alerta («alert bad certificate»). Prueba `test_cliente_que_corta_sin_alerta`.
- Para la prueba de cloudprober se descargó de Docker Hub la imagen `cloudprober/cloudprober` con el hash exacto de la de management (queda en el Docker local).

**Decisiones mías, a revisar por el autor:**

- Nombre `tls-gateway`, puertos 8443 (TLS) y 8090 (salud), y recursos 25m/32Mi → 250m/64Mi.
- La pasarela escribe en su log el certificado que sirve (nombres DNS incluidos) y un aviso por saludo fallido: realista, pero facilita el diagnóstico.
- El certificado bueno lleva también los nombres internos (como uno emitido por cert-manager); el malo, solo esos.
- La sonda TLS valida contra la CA con el nombre multicluster y entra por el `/health` del target a través de la pasarela; el client de edge no escribe log de sus fallos (como la 0.2.2): se ven en sus métricas y en `/status`.

**Riesgos (inferencia salvo lo indicado):**

- **s7 (R24):** el TLS sube la CPU del client de edge a ~200m de sus 250m a 60/s (medido en management; edge es otra CPU): podría estrangularse (en la tormenta de s8 llegó al 57–98 %, §7.1). Además, la pasarela añade ~130m en fog y un salto más, y en el log del target las peticiones de edge llegan con la IP de la pasarela.
- **fog:** la pasarela suma ~20–35 MiB de memoria y 25m de petición de CPU. s4/s5 calculan la ocupación con la CPU libre real (`_batch.dimensionar`), así que se ajustan solas; el margen de RAM de 18–20 baja algo.
- **cloudprober:** el cambio del Deployment reinicia su pod (unos segundos sin sondas; los contadores empiezan de cero, `rate` lo absorbe). No debe coincidir con una campaña.
- **Herramientas:** ven un componente nuevo desde la base (lo describe el prompt preparado) y, con la avería, el error x509 en el log de cloudprober y en las métricas del client.
- Rastro: cada run sube la revisión de la pasarela y deja un ReplicaSet viejo con la 1.1.0 y el Secret v2 en fog (como en 26–32).
- `rollout undo` en fog lo pisaría Karmada (`conflictResolution: Overwrite`), como en 26–32.

**Pasos en el testbed, en orden (cada uno con autorización del autor):**

1. **Hecho (10-12, 12:16–12:22 UTC, autorizado con «autorizo los pasos 1 a 4»; §4):** subir al registro `tls-gateway:1.0.0`, `tls-gateway:1.1.0` y `p0-http-workload-client:0.2.3` (las mismas imágenes probadas); `crear-pki.sh generar` y `aplicar`; aplicar `tls-gateway.yaml` en Karmada y el ServiceExport en fog.
2. **Hecho (10-12):** el client de edge a la 0.2.3 por HTTPS (manifiesto preparado, en Karmada).
3. **Hecho (10-12):** la sonda TLS en cloudprober (P0, `manifests/phase4/cloudprober/cloudprober.yaml` con el cambio preparado) y el prompt preparado.
4. R23: `s33 probar` (60 s de base, 300 s). R24: `s7 probar` con el client de edge por TLS. **R23 hecha y OK; R24 sin resultado válido: fog se cayó** (abajo). Repetidas con la pasarela 1.2.0 y la release 1.3.0 (R23b/R23c, R24c–R24e): «Averías 40–42», abajo.
5. Campaña de 1 run de s33 (la lanza el autor).

**R23 y R24 (10-12-2026, 12:23–12:37 UTC, autorizadas con «autorizo los pasos 1 a 4»; medido).** Cadena en serie (`~/.cache/p3/pruebas/r23-r24-20261210/`: un log por prueba, `diario.log` y un muestreo cada 15 s del client de edge, la pasarela y la sonda TLS en `R2x_muestreo.jsonl`), con el portón del motor (4 lecturas sanas) antes de cada una. Fondo a 100/s.

| # | Prueba | Activa | Lo que se midió | Retirada |
|---|---|---|---|---|
| R23 | s33 (1.1.0 + Secret v2) | 13/13 | Base: sonda 100 % (104–171 ms), sonda TLS 100 %, client de edge 100 %; client de edge ~6–12m de CPU y 49 MiB, pasarela ~9–12m y 23 MiB. `inject()` 12,4 s (revisión 2 de la pasarela en fog). **Sonda TLS 60 % a +23 s, 17 % a +46 s y 0 % desde +70 s; client de edge 40 % a +23 s y 0 % desde +46 s** (`connection_error` a su tasa normal, 0,2/s). La pasarela 1.1.0, lista y sin reinicios; el Secret v2 en fog, cloud y edge. **Sonda de siempre 100 %** (137–170 ms), fondo 97–102 correctas/s sin timeouts, CPU del target 0,54–0,85 del límite. cloudprober: 323 avisos «x509: certificate is valid for tls-gateway, tls-gateway.p0-app, …» en su log en 10 min | Pasarela canónica en 19,4 s; fondo parado y Secret v2 borrado en los 3; verificada. El client de edge vuelve a entregar en el minuto siguiente |
| R24 | s7 (clients a 60/s, el de edge por TLS) | 6/6 (clients configurados) | **Inválida: fog se cayó a los ~10–15 s de cargar los clients.** Portón 4/4 sano a las 12:32:15 y última muestra de fog a las 12:32:15–12:32:19: 995 MiB disponibles, swap 612 MB sin swap-in, CPU sin contar la ociosa 0,3 núcleos, load 0,9. Desde ~12:32:30, todos los scrapes de fog en up=0, **sin ping (ARP «INCOMPLETE»)**. cloud, edge y management, sin cambios (misma CPU contada). Los clients fallan rápido (~9 ms) desde +97 s; la CPU del client de edge (112–157m, estrangulado ≤ 5,7 %, 52–72 MiB) se midió **sin** saludos TLS con una pasarela viva: no sirve para el riesgo de s7 | Clients devueltos a lo normal, verificada (la retirada de s7 solo mira los clients) |

- **Inferencia:** fog se apagó o se colgó de golpe sin agotar nada (como la caída de fog del 24-08-2026 en P0). Coincide en el tiempo con la carga de s7 (≤ 15 s), pero no hay ningún dato de fog después de las 12:32:19 para saber si la causó. s7 por HTTP (13 runs, 120/s al almacén) nunca tumbó fog. **Hipótesis sin datos:** la capa de virtualización (§7.1, congelaciones de fog). Solo se vería en los registros del host.
- **Fog arrancado por el autor** (de nuevo arriba hacia las 12:46 UTC). Comprobación de solo lectura (12:51–12:53): ServiceExports e imports (uno por servicio, la pasarela incluida), target 0.4.0 y pasarela 1.0.0 canónicos, sin Secret v2, volumen al 44 %, las 3 sondas al 100 %, swap de fog 61 MB, reloj −3,8 s.
- **R24b (repetición autorizada con «Te autorizo», 12:54–12:59 UTC; medido): fog aguanta, pero la pasarela muere por OOM.** Activa 11/11. Client de edge: 86–163m de CPU, estrangulado hasta el 37 % los primeros ~45 s y después 1–22 %, 56–67 MiB, **sin reinicios**; entrega 22 % → 0–1 % desde +111 s. **La pasarela (límite 64Mi) muere por OOM 5 veces** (`OOMKilled`, la última a las 12:57:28) y entra en CrashLoopBackOff: sonda TLS 75 % → 0 % desde +75 s y el client de edge falla rápido (~8 ms). Inferencia: con el almacén saturado las peticiones tardan y la pasarela acumula conexiones (en local, a 60/s con el target sano, 24–35 MiB). El client de cloud, el almacén y la sonda de siempre se comportan como en s7 por HTTP (sonda 100 %; el client de cloud se recupera al 100 % desde +67 s porque la carga de edge ya no llega). **Consecuencia:** con la pasarela de 64Mi, s7 deja de ser «el target saturado visto en los clients» para el client de edge. Se arregla en la pasarela 1.2.0 (avería 42, abajo) y se repite R24.

**Averías 40–42 (Dependencias externas y certificados): diseñadas, implementadas y probadas el 10-12-2026.** Encargo del autor: «diseñases y programases y probases también estas averías … para cuando acabe la jornada». Cuatro decisiones del autor (las recomendadas):

| # | Decisión (aprobada) |
|---|---|
| E1 | **Target canónico 0.5.0** = 0.4.0 + validación del `source_id` de cada `POST /data` contra un **registro de fuentes externo** (caché de 20 s por fuente, plazo de 2 s, fallo cerrado: 503). El registro corre en **management, fuera de Kubernetes** (Docker, red del host). Defectuosas portadas encima: 0.5.1–0.5.7 |
| E2 | «Cae» = **se cuelga** (`docker pause`): el núcleo acepta conexiones y nadie contesta |
| E3 | 42 = **recarga en caliente**: pasarela canónica **1.2.0**, que relee el certificado cuando cambian sus ficheros; `inject()` cambia el CONTENIDO del Secret canónico por un certificado caducado con los mismos nombres. La release de la 33 pasa a la **1.3.0**; R23 se repite |
| E4 | La **pasarela TLS entra en el portón** del motor: su réplica disponible y la sonda TLS sana |

| ID | Avería | Persistencia | Mecanismo |
|---|---|---|---|
| 40 | Cae un servicio externo del que dependemos | hasta_retirada | **Condición previa:** fondo. **Avería:** `docker pause source-registry`. Al caducar la caché (≤ 20 s), cada `POST /data` espera los 2 s del plazo y recibe 503 «source registry unavailable»; el fondo y los clients (timeout de 2 s) ven timeouts. `/health` y `/ready` no dependen del registro: la sonda de siempre sigue al 100 %. Nada cambia en Kubernetes. Presente = contenedor en pausa + fondo. Retirada = cancelar la reanudación pendiente, `docker unpause` y parar el fondo (en un `finally`); verificada = registro canónico (corre, sin pausa, contesta y sin reanudador) + target canónico + sin fondo |
| 41 | Corte transitorio del servicio externo | transitoria (`duracion_s`: 30, **90 por defecto** y 240, provisionales) | La 40 más, en el mismo paso, un proceso desacoplado en management (sesión propia) que hace `docker unpause` a los `duracion_s`: se retira sola aunque el motor muera. Mientras dura es indistinguible de la 40 (como s3 de s2) |
| 42 | Certificado caducado | hasta_retirada | **Condición previa:** fondo. **Avería:** `inject()` firma con la CA propia un certificado igual que el canónico (misma clave, sujeto, nombres y extensiones), válido un año que terminó hace `caducado_hace_s` (600 s: antes de la guardia); lo pone en el Secret canónico `tls-gateway-cert` de fog, cloud y edge (por la entrada estándar de kubectl) y espera a que la pasarela lo sirva (propagación del kubelet + recarga de 10 s; máx. 240 s). Ningún Deployment cambia ni hay pods nuevos. Presente = el Secret de fog guarda un certificado caducado + la pasarela sirve uno caducado (apretón de manos TLS desde management por el nombre multicluster, sin validar) + fondo. Retirada = parar el fondo y volver a poner el canónico (si falta en algún cluster) y esperar a que lo sirva; verificada = canónico en el Secret de los 3 y servido + pasarela canónica + sin fondo |

**Piezas nuevas o cambiadas:**

| Pieza | Qué hace |
|---|---|
| `workloads/source-registry-1.0.0/` | `GET /v1/sources/<id>` (200 «active» si el identificador tiene el formato de los gateways; 404 si no) y `/health`. Biblioteca estándar, sin estado y sin log de acceso. 4 pruebas |
| `workloads/http-workload-target-0.5.0/` | `app/sources.py`: caché por fuente (20 s), una sola consulta en vuelo por fuente, plazo de 2 s → 503; 404 o fuente inactiva → 403; aviso en el log como mucho cada 10 s; `/admin/sources` para el motor; `/health` y `/ready` no dependen del registro. Sin `SOURCE_REGISTRY_URL`, no valida. 33 pruebas |
| `workloads/http-workload-target-0.5.1`–`0.5.7` | La 0.4.k + el mismo enganche (lo comprueba `test_externo.py`) |
| `workloads/tls-gateway-1.2.0/` | La 1.0.0 + **recarga del certificado** (cada `CERT_RELOAD_INTERVAL_SECONDS` = 10 mira inodo, fecha y tamaño de los ficheros, siguiendo los enlaces de un Secret montado; si lo nuevo no carga, sigue con lo anterior y avisa) + **tope de 256 conexiones** (`MAX_CONNECTIONS`; las demás esperan en la cola de 512). En local: 93 MiB con 256 conexiones abiertas. 11 pruebas |
| `workloads/tls-gateway-1.3.0/` | La 1.2.0 + el resumen de actividad de la 1.1.0: la release de la 33. 12 pruebas |
| `scenarios/_externo.py` | Estado del contenedor, `/health`, `pausar()`, `reanudar()` (idempotente), reanudador desacoplado (`programar_reanudacion()`/`cancelar_reanudacion()`, buscado por su orden exacta), `en_canonico()`, lo que ve el target (`/admin/sources`) y `arrancar()` (montaje permanente) |
| `scenarios/_control.py` | `target_sources()` |
| `scenarios/_tls.py` | Canónica 1.2.0 y release 1.3.0; `crear_certificado_caducado()` (openssl, en `DIR_PKI`, 600), `certificados_en_secreto()`, `aplicar_secreto_canonico()`, `certificado_servido()`, `certificado_canonico()`, `restaurar_certificado()` |
| `scenarios/_despliegue.py` | Canónica 0.5.0, anterior 0.4.0 y defectuosas 0.5.x (docstrings de s10, s11, s15–s17, s22, s26–s30, s34 y s37 al día) |
| `scenarios/s40_…`, `s41_…`, `s42_…` | Las averías, con la interfaz de siempre (`estado`, `probar`, `revert`; s41 con su propio `probar` que juzga el contrato de la transitoria) |
| `motor/salud.py` | Portón (antes y después de cada run): además, `tls-gateway` en fog con su réplica disponible, la sonda `tls_gateway_fog_health` ≥ 0,99 y el registro de fuentes contestando a `/health` (3 s). La línea base y la comprobación durante el run no cambian. 8 pruebas nuevas |
| Manifiestos | `http-workload-target.yaml`: 0.5.0 + `SOURCE_REGISTRY_URL`. `tls-gateway.yaml`: 1.2.0 y **128Mi** de límite (petición 32Mi) |
| Prompt | El registro de fuentes como dependencia externa (servicio de otro equipo en el host de management, fuera de Kubernetes, sin acceso para las herramientas) y la pasarela con 128Mi: huella **`f2c2bb7b`** (antes `705f8d29`; copia en `~/.cache/p3/contexto_sistema.705f8d29.md`) |
| `scenarios/tests/test_externo.py` | 53 pruebas: interfaz y carga por el motor, contrato de la 41, `_externo` (docker simulado; el reanudador de verdad con un `docker` falso: reanuda a su hora, se cancela sin reanudar, sesión propia, no confunde otros procesos), inyección, presencia y retirada de 40/41/42, certificado caducado con openssl de verdad (caduca, misma clave y nombres, verificable sin la fecha, permisos), Secret por la entrada estándar, apretón de manos contra un servidor TLS local, 0.5.k = 0.4.k + el mismo enganche, pasarela 1.3.0 = 1.2.0 + resumen, manifiestos y prompt sin palabras que delaten |

- Pruebas: escenarios 342 OK, motor 84 OK, herramientas 12 OK; target 0.5.0, pasarela 1.2.0/1.3.0 y registro OK. Tras los cambios de la tarde (pasarela con 64 conexiones y s7 nueva): escenarios 345 OK, motor 84 OK, herramientas 12 OK.
- **Fallo encontrado y arreglado en las pruebas:** `reanudadores()` buscaba con `pgrep -f` solo la marca y mató una shell cuya orden la nombraba. Ahora busca la orden exacta del reanudador, anclada.

**Decisiones mías, a revisar por el autor:**

- **El registro de fuentes en el portón** (extensión de E4, no decidida expresamente): si quedara colgado o caído, todas las averías con fondo correrían con 503 sin que la sonda lo viera. Es la única lectura del portón que no va a Prometheus.
- Pasarela: 128Mi de límite (con 64Mi murió por OOM en R24b); la petición sigue en 32Mi. El tope de conexiones lo decidió después el autor: 64 (R24c, abajo).
- 42: caducado hace 600 s (antes de la guardia), vigencia de un año, misma clave que el canónico.
- 41: duraciones 30, 90 y 240 s (con la caché de 20 s, un corte de menos de ~20 s puede no notarse).
- `SOURCE_REGISTRY_URL` no entra en `en_canonico()` ni en `restaurar()` del target: ninguna avería la toca. Si alguien aplicara un manifiesto anterior, se perdería sin que nada lo viera.
- Prompt: describe el registro (dirección, dueño, dónde corre) sin decir cómo falla ni que no se puede arreglar.

**Testbed (10-12-2026, 13:38–13:45 UTC; autorizado con el encargo «probases»):**

| Paso | Hecho |
|---|---|
| Imágenes al registro (las mismas probadas en local) | `source-registry:1.0.0` `sha256:ceda529c…`; `tls-gateway:1.2.0` `sha256:b8472a5e…` y `1.3.0` `sha256:35f2009f…`; `p0-http-workload-target:0.5.0` `sha256:e8915e3c…`, 0.5.1 `af74200c…`, 0.5.2 `6b3cf5d6…`, 0.5.3 `f12f60f2…`, 0.5.4 `2b35de25…`, 0.5.5 `e7f2830d…`, 0.5.6 `507844d1…`, 0.5.7 `c9531402…`. Prueba rápida en local de las 8 (red del host, de una en una): arrancan, validan (fuente válida 200, inválida 403; la 0.5.7 se cuelga en `POST /data`, como debe) |
| Registro en management | `_externo.py arrancar` (13:39:56): contenedor `source-registry`, red del host, 8099, `unless-stopped`. Desde el pod del target en fog: 200 en 15 ms |
| Pasarela 1.2.0 | `tls-gateway.yaml` aplicado en Karmada (13:42): lista al momento, sirve el certificado canónico, sonda TLS 100 %, client de edge 100 % |
| Target 0.5.0 | Primero `SOURCE_REGISTRY_URL` en la plantilla de Karmada con la 0.4.0 (revisión 198; `desplegar()` no toca `env`) y después `asegurar_historial()`: revisión 199 = 0.5.0 en 14,4 s, anterior 198 = 0.4.0 con la misma plantilla. Log: «source validation against http://192.168.0.65:8099 (cache 20s, timeout 2.0s)». A los ~40 s: 8 consultas al registro y 0 fallos, clients 100 %, sonda 100 % (94 ms), sonda TLS 100 % |

**Pruebas R25–R30 en el testbed (10-12-2026, 13:46–15:19 UTC; autorizadas con el encargo «probases»; medido).** Cadena en serie (`~/.cache/p3/pruebas/r25-r30-20261210/`: un log por prueba, `diario.log` y un muestreo cada 15 s de las sondas, el client de edge, la pasarela y el target en `R*_muestreo.jsonl`), con el portón nuevo del motor (4 lecturas sanas, pasarela y registro incluidos) antes de cada una. Fondo a 100/s.

| # | Prueba | Activa | Lo que se midió | Retirada |
|---|---|---|---|---|
| R25 | s40 (pausa, 300 s) | 16/16 | Fondo 101 correctas/s a +20 s (caché) y **0/s desde +40 s** (timeouts; el target responde «timed out after 2s» del registro). Client de edge 100 → 57 → 17 → 0 % desde +77 s; de cloud 75 → 43 → 0 % desde +58 s. **Sonda 100 %** (119–166 ms), sonda TLS 98–100 %. CPU del target ~200m → ~30m (espera sin trabajar); memoria 60 → 44,6 MiB | Verificada |
| R26a | s41, 90 s | contrato OK | `inject()` 11,7 s. Fondo 82/s a +10 s (caché), 0/s desde +24 s; reanudado por el proceso desacoplado a los 90 s; 42/s a +93 s y 100/s desde +108 s. Sonda 100 % | Verificada |
| R26b | s41, 30 s | contrato OK | `inject()` 12,5 s. Fondo 75/s a +10 s, 0/s a +24 s, 75/s a +37 s, 100/s desde +53 s | Verificada |
| R26c | s41, 240 s | contrato OK | `inject()` 10,1 s. Fondo 91/s a +10 s, 0/s de +24 a +236 s, 100/s desde +251 s. Sonda y sonda TLS 100 %; client de edge sin entregas durante el corte | Verificada |
| R27 | s42 (caducado hace 600 s, 300 s) | 13/13 | **`inject()` 81 s:** Secret cambiado en los 3 clusters en 5 s y la pasarela sirviendo el caducado 76,1 s después (propagación del kubelet + recarga). Sonda TLS 85 → 62 → 35 → 2 → 0 % en ~1 min; client de edge 0 % (`connection_error` a su tasa normal). Sonda 100 %, fondo ~100/s; pasarela sin reinicios ni pods nuevos (18 → 22 MiB) | Canónico repuesto y servido en 72,2 s; verificada. El portón siguiente esperó ~1 min a la sonda TLS |
| R23b | s33 (1.3.0 + Secret v2) | 10/10 | `inject()` 10,3 s. Sonda TLS 58 % a +24 s, 10 % a +49 s y 0 % desde +71 s; client de edge 0 % desde +49 s; sonda 100 %, fondo ~100/s. **Edge se congeló 14:17–14:21** (abajo) | **No verificada:** pasarela canónica en 53,8 s, pero el Secret v2 de edge no se pudo borrar (edge sin API). `s33 revert` a mano al volver edge: verificada |
| R23c | s33, repetición | 13/13 | `inject()` 17,7 s. Sonda TLS 62 → 14 → 0 % desde +69 s; client de edge 44 % → 0 % desde +47 s (falla en 13–20 ms); pasarela sin reinicios; sonda 100 % | Pasarela canónica en 19,1 s; verificada |
| R24c | s7 por TLS (pasarela 1.2.0, 128Mi, 256 conexiones) | — | **La pasarela muere por OOM 4 veces** (21 → 82 MiB en 30 s, 125 MiB a los 3 min; CrashLoopBackOff), al límite de CPU (220m de 250m). Su log: ráfagas de «TLS handshake … connection closed by peer during the handshake» (el client de edge corta a los 2 s y reintenta). Client de edge 79–215m, 3–35 errores de conexión/s. Sonda 98–100 % | s7 verificada; la pasarela volvió sola en ~2 min |
| R24d | s7 por TLS con **`MAX_CONNECTIONS=64`** | 8/10 | Pasarela **sin OOM** (77–87 MiB, 0 reinicios), pero estrangulada el 74 % de los periodos. **El client de edge (250m) estrangulado el 63 %: la liveness lo reinicia** («Completed») y vuelve a su demanda normal → la avería se retira sola (+226 s). La carga de edge no llega al almacén: el client de cloud entrega el 88–98 % y la cola se vacía (131 → 0) | Verificada |
| R24e | **s7 nueva** (cloud a 120/s con 200 en vuelo; edge sin tocar), 300 s | 14/14 | Almacén lleno desde +21 s (8 en uso + 192–200 en cola). Client de cloud 22 % a +21 s y **0 % desde +67 s** (58–75 timeouts/s y 44–62 respuestas 503/s, latencia media 1,0–1,3 s); **client de edge 75 → 43 → 0 % desde +67 s** (sus eventos esperan en la misma cola; latencia 0,7–2,0 s) sin tocar su configuración. Pasarela en reposo (18–20 MiB, 10–15m). Target sin reinicios, CPU 0,55–0,89 del límite; **sonda 80–100 %** (100 % hasta +111 s; 80–88 % hacia +265 s). Como s7 por HTTP (06-12: clients 0–17 %, sonda 90–100 %, CPU 0,5–0,7), algo más fuerte en la sonda | Verificada (los dos clients normales) |
| V26 | s26 (0.5.4) | 10/10 | Subida en 19,7 s; CrashLoopBackOff con 3 reinicios en ~200 s; sonda 98 → 28 % (como R12 con la 0.3.4) | 12,7 s, verificada |
| V29 | s29 (0.5.7) | 9/9 | Fondo 0 correctas/s desde +21 s (151–161 timeouts por lectura); clients 0 % desde +67 s; sonda 100 %, 0 reinicios | 42,4 s (como R15), verificada |

**Contrato de la 41 medido** (los instantes cuentan desde que vuelve `inject()`; la caché de 20 s retrasa el efecto):

| Duración | Fondo a 0/s | Vuelve | Contrato |
|---|---|---|---|
| 30 s | +24 s | +37 s (75/s), +53 s (100/s) | OK |
| 90 s | +24 s | +93 s (42/s), +108 s (100/s) | OK |
| 240 s | +24 s | +251 s (100/s) | OK |

**Hallazgos:**

- **Edge congelado 14:17–14:21 UTC (medido):** sin scrapes ~4 min, carga 81 y swap-in de 710 páginas/s al volver. Antes, sin presión de memoria (383 MB disponibles, swap estable en 580 MB, swap-in ≤ 15 páginas/s); fog, cloud y management sin pérdida de CPU. **Inferencia:** congelación de la VM de edge (como las de fog, §7.1), no causada por s33 (el client de edge solo hace 0,2 peticiones/s). **Riesgo para las campañas:** s33 y s42 escriben Secrets en edge; si edge no responde en la retirada, el motor marca RETIRADA_INSEGURA y bloquea la campaña (es lo que debe hacer).
- **s7 por TLS no funcionaba (R24c, R24d):** con el client de edge por HTTPS, 60/s superan su CPU (250m) y la de la pasarela (250m). **Decidido por el autor (10-12-2026):**
  - «Tope 64 conexiones (Recomendado)»: `MAX_CONNECTIONS=64` en la pasarela (§4). Evita el OOM (R24d).
  - «Carga al client de cloud (Recomendado)»: **s7 = el client de cloud a 120/s con 200 en vuelo; el de edge no se toca** (mismo arreglo que s8 el 07-12). Presencia = el client de cloud cargado. `revert()` devuelve los dos a lo normal. Copia de la versión anterior en `~/.cache/p3/s7_sobrecarga_vista_en_client.antes-20261210.py` (`scenarios/` no está en Git). Pruebas sin testbed: `test_s7_*` (3) en `test_comun.py`.
  - Los runs de s7 anteriores (por HTTP, 60 + 60) no son comparables con la s7 nueva.
- **s7 nueva, desviación registrada:** la sonda baja al 80–88 % en la segunda mitad (con s7 por HTTP, 90–100 %). Inferencia: el client de cloud solo reintenta más deprisa contra los 503 (44–62/s) y el target trabaja más (CPU hasta 0,89).
- `s42`: `inject()` tarda ~80 s (propagación del Secret por el kubelet). Los instantes cuentan desde que vuelve.
- El portón nuevo esperó a la pasarela tras R27 (~1 min), R24c (~2 min) y las s33 (~1 min).

**Al terminar (15:19 UTC):** testbed canónico (target 0.5.0, pasarela 1.2.0 con 64 conexiones y el certificado canónico, registro corriendo sin pausa, clients normales, sin fondo); todas las retiradas verificadas (R23b a mano).

**Pendiente (40–42):**

- Campaña de 2 runs de s33, s40, s41 (90 s) y s42 (la lanza el autor). Propuesta mía: añadir s7 (nueva) a esa campaña, porque sus runs anteriores no son comparables.
- Volver a medir s16, s17 y s22 con el fondo a 100/s (M1).
- Las decisiones E1–E4 y las de la tarde, al Excel (§3; método aplazado por el autor).

**Averías 50–52 (Nodo e infraestructura y Observabilidad): diseñadas e implementadas el 10-12-2026; probadas en el testbed el mismo día (R31–R33, abajo).** El autor pidió crear la 50–53 del Excel y después dudó de la 51 (vaciado del nodo) y la 52 (reinicio). Decisiones del autor (10-12-2026):

| # | Decisión |
|---|---|
| N1 | **Renumeración** (§7): el vaciado del nodo sale; 50 = cluster caído, 51 = reinicio del nodo, 52 = monitorización caída; las siguientes bajan un número |
| N2 | **50 por partición de red** (no apagar la VM: el motor no podría encenderla; `systemctl stop k3s` no tira nada, P0 s7) |
| N3 | **52 = exportadores de fog** cortados desde fuera (no Prometheus parado ni la configuración de recogida rota) |
| N4 | **51 transitoria con margen propio:** `inject()` vuelve en cuanto fog cae; duración y margen sacados de R32 |
| N5 | **Sin demanda de fondo** en 50–52 (ninguna depende del tráfico) |

| ID | Avería | Persistencia | Mecanismo |
|---|---|---|---|
| 50 | Cluster caído | hasta_retirada | fog **aislado de la red**: cadena de iptables propia (`P3-AISLAR-E` en raw/PREROUTING y `P3-AISLAR-S` en mangle/POSTROUTING) que tira todo el tráfico de sus **tarjetas físicas** (enp0s3 y enp0s8) salvo el SSH con management. La red interna del nodo (lo, cni0, flannel.1, vx-submariner) sigue intacta: los pods siguen vivos, nadie llega a ellos. Dead-man desacoplado en fog que lo quita a los 1200 s. Presente = cadenas puestas, dead-man vivo y la API de fog (6443) inalcanzable desde management. Retirada = quitar el corte y esperar a «fog de vuelta» (plazo 600 s) |
| 51 | Mantenimiento planificado: reinicio del nodo | transitoria, `duracion_s` **85** y `MARGEN_TRANSITORIA_S` **30** (opción A, decidida por el autor el 10-12-2026 tras R32; antes 150 ± 90 provisionales) | `systemctl reboot` (ordenado) como root, desacoplado con 2 s de espera. `inject()` guarda el `boot_id` y vuelve cuando la API de fog deja de contestar (máx. 180 s). Activa = fog aún no ha vuelto (mismo `boot_id`, o sin API, scrapes, nodo Ready, target o pasarela). Retirada = nada que deshacer: esperar a «fog de vuelta» con otro `boot_id` (plazo 900 s). Con 85 ± 30 s (ventana sin juzgar [55, 115] s): t030 activa, t120 y t300 retirada |
| 52 | Monitorización caída con la aplicación sana | hasta_retirada | Cadena `P3-METRICAS-E` (raw/PREROUTING) que tira lo que entra por las tarjetas físicas a 31090 (node-exporter), 31091 (kube-state-metrics) y 31002 (Kepler): sus scrapes acaban en timeout (10 s) y salen up=0. Sigue cAdvisor (va por 6443: no se puede cortar sin cortar kubectl y Karmada), las sondas y los clients. Dead-man a los 1200 s. Presente = cadena, dead-man y node-exporter y kube-state-metrics de fog en up=0. Retirada = quitar y esperar a los 3 scrapes en up=1 |

- **«Fog de vuelta»** (`_infra.vuelta()`): API de fog aceptando conexiones, sus 3 scrapes en up=1, nodo Ready, target y pasarela disponibles, sus ServiceExports en fog y las dos sondas (target y TLS) con la QoS del portón (≥ 0,99). La retirada de 50 y 51 espera a todo eso, así que el portón de después pasa a la primera.
- **Cambios en el motor** (§9): `SCRAPES_CORTADOS` (50 y 51: todos los de fog; 52: node-exporter y kube-state-metrics de fog; cAdvisor de fog se sigue exigiendo) y `MARGEN_TRANSITORIA_S` (51).
- **Hechos leídos el 10-12-2026 (solo lectura):**
  - fog tiene dos tarjetas físicas (enp0s3 192.168.0.67 y enp0s8 192.168.1.12), y management, edge y cloud también están en las dos redes. Submariner enruta por enp0s3 (tabla 150). Por eso el corte va en todas las tarjetas físicas y no solo hacia management, como en P0 (`s10_node_down`): los clients llegan a fog por Submariner, sin pasar por management.
  - iptables 1.8.11 (nf_tables) en fog; la tabla raw estaba vacía y mangle solo tenía las cadenas de aviso de kube-proxy.
  - Prometheus recoge fog en `192.168.0.67:31090`, `:31091`, `:31002` y `:6443` (cAdvisor), cada 15 s con timeout de 10 s.
  - Karmada ve fog en modo Push, Ready y sin taints. Las políticas del target y de la pasarela solo admiten fog y el controller-manager no tiene flags de failover: **inferencia**, Karmada no reubicará nada en la 50 (R31 contesta el «a medir» del Excel).
  - `estado` de s50, s51 y s52 contra el testbed: lectura OK (corte ausente, fog de vuelta, `boot_id` legible).
- **Decisiones mías, a revisar por el autor:**
  - DROP (como P0), no REJECT: desde fuera, un nodo sin red no contesta. En la 52, los scrapes acaban en timeout en vez de «conexión rechazada».
  - La 52 corta también Kepler (31002), aunque el motor no lo mire.
  - El motor hace una comprobación de clusters más **justo antes de inyectar** (solo en averías con `SCRAPES_CORTADOS`): sin ella, la pregunta «base» quedaría sin vigilar en fog.
  - En el script del corte, la marca del dead-man se compone por trozos: `_nodo.sudo()` pasa el script como argumento y, con la marca entera, el `pgrep` del dead-man encontraría al propio script.
  - 51 se juzga con «fog de vuelta» sin las sondas ni los ServiceExports (para que una sonda floja no haga parecer activa una avería ya acabada); la retirada sí los exige.
- **Riesgos:**

| Tipo | Riesgo |
|---|---|
| Hecho (24-08, memoria) | Tras una caída dura de fog desapareció el ServiceExport del target. La retirada lo comprueba: si falta, RETIRADA_INSEGURA y campaña bloqueada (no se repara sola) |
| ~~Hipótesis~~ Descartada (R31) | Karmada podría ponerle a fog un taint NoExecute y retirar los works durante el corte. Medido: solo `not-ready:NoSchedule`, los bindings siguen en fog |
| Inferencia | 51: si la VM no vuelve, solo el autor puede arrancarla desde el host. Vacía el swap de fog: el fog de después queda «más sano» que el de antes (R32: 88 → 16–67 MB) |
| Inferencia | 50 y 51: los `kubectl` de las herramientas a fog se cuelgan hasta su timeout: respuestas más lentas |
| ~~Inferencia~~ Medido (R32) | 51: `inject()` tarda 9,4–10,1 s (apagado ordenado); el motor lo descuenta |
| Inferencia | 51: la pregunta «base» del run siguiente verá el reinicio en los contadores de reinicios de fog y en el arranque del nodo (fuga entre runs, como la 39) |

- Pruebas sin testbed: `scenarios/tests/test_infra.py` (47: interfaz, contrato, el corte ejecutado de verdad con un `iptables` falso y un dead-man real, «fog de vuelta», lecturas e inyección, presencia y retirada de cada avería con el testbed simulado) y 12 del motor (`ScrapesCortados`, margen propio y `ScrapesCortadosPruebas`). Escenarios 392 OK, motor 96 OK, herramientas 12 OK.

**Pruebas en el testbed propuestas (cada una con autorización del autor y sin campaña):**

| # | Prueba | Qué se mide |
|---|---|---|
| R31 | s50 `probar` (60 s de base, 300 s aislado) | QoS a 0, qué hace Karmada (Ready, taints, works), reinicios de los clients, tiempo de vuelta al quitar el corte, ServiceExports e Imports |
| R32 | s51 `probar` ×3 | Tiempo hasta caer y hasta volver (fija `duracion_s` y el margen), qué se reinicia, Submariner y Lighthouse, swap de fog |
| R33 | s52 `probar` | Scrapes cortados en up=0, app sana (sondas al 100 %), cAdvisor sigue |

**Resultados de R31–R33 (10-12-2026, 16:15–17:01 UTC, autorizadas con «Autorizo R31, R32 y R33»; medido).** Cadena en serie (`~/.cache/p3/pruebas/r31-r33-20261210/`: un log por prueba, muestreo de Prometheus cada 15 s y de Karmada cada ~30 s, foto de pods, ServiceExports/Imports y Karmada antes y después, `diario.log`), de menos a más invasiva: R33 → R31 → R32a/b/c. Antes de cada prueba, el portón del motor (4/4, superado a la primera en las 5). Sin demanda de fondo. **5/5 con la retirada verificada**, ninguna parada.

| # | Avería | Activa | Lo que se midió | Retirada |
|---|---|---|---|---|
| R33 | s52 | 18/18 | Corte a las 16:17:39; efecto a los 25 s (un scrape + su timeout): node-exporter, kube-state-metrics y Kepler de fog en up=0, **cAdvisor en up=1**. App intacta: las dos sondas al 100 %, clients de edge y cloud al 100 % (latencia 115–143 ms). Efecto colateral: el `cpu_ratio` del target sale vacío (el límite viene de kube-state-metrics) | Scrapes arriba 5 s después de quitar el corte, verificada |
| R31 | s50 | 20/20 | Corte a las 16:25:41; API de fog inalcanzable a los 6 s; scrapes de fog a 0 desde ~+25 s; sondas 83 → 60 → 33 → **0 % desde ~+58 s** hasta la retirada. **Clients: errores de conexión** (0,2/s, el 100 % de sus envíos), con algún timeout solo el primer minuto. **Karmada:** fog Ready en +58 s, `Ready=False` y taint `cluster.karmada.io/not-ready:NoSchedule` desde +90 s (entre +58 y +90) hasta ~1 min después de quitar el corte; **sin NoExecute y sin reubicar nada**: los ResourceBindings del target y de la pasarela siguen en fog todo el tiempo. Pods de fog, edge y cloud: mismos nombres y 0 reinicios (la red interna de fog siguió intacta) | Fog de vuelta (completa, sondas ≥ 0,99) 102 s después de quitar el corte; ServiceExports presentes; verificada |
| R32a | s51 | — | Reinicio a las 16:35:07; `inject()` 9,4 s (API caída a los 6 s). **Vuelta estructural a los 80 s** de volver `inject()` (API a los 37 s). Karmada: fog Ready en todas las lecturas (cada ~33 s) | 1,6 s de espera; otro `boot_id`; verificada |
| R32b | s51 | — | Reinicio a las 16:44:34; `inject()` 9,9 s. **Vuelta estructural a los 82 s** (API a los 38 s). Karmada: `Ready=False` + `not-ready:NoSchedule` en una sola lectura (+59 s), Ready otra vez a +95 s | 1,5 s; verificada |
| R32c | s51 | — | Reinicio a las 16:53:53; `inject()` 10,1 s. **Vuelta estructural a los 91 s** (API a los 48 s). Karmada: igual que R32b (`False` a +60 s, Ready a +94 s) | 1,5 s; verificada |

- **Efecto del reinicio (R32, contado desde el reinicio):** sonda del target < 99 % de +11–13 s a +128–143 s (mínimo 0 %); **sonda TLS y client de edge (va por la pasarela) más largos: hasta +193–224 s**, con un segundo bache a 0 % ~2,5 min después del reinicio, cuando el target ya estaba al 100 % (inferencia: la pasarela arranca antes de que su destino resuelva); client de cloud < 0,17 entregas/s de +13–28 a +112–126 s. Scrapes de fog a 0 de +11–28 a +59–79 s; Kepler, hasta +59–81 s.
- **Qué se reinicia (fotos):** los mismos 19 pods de fog, con los mismos nombres; cada contenedor suma +1 reinicio (svclb-traefik +2; los 2 Jobs de helm, 0). Nada en edge ni en cloud. Karmada, ServiceExports y ResourceBindings igual que antes. **Rastro que queda:** los contadores de reinicios (como en la 39) y el arranque reciente del nodo.
- **Swap de fog:** 88 → 51 → 16 → 67 MB a lo largo de los tres reinicios (ya estaba bajo antes de R32).
- **Respuesta al «a medir» del Excel (50):** Karmada no reubica nada (sin failover); solo marca el cluster NoSchedule. El servicio no vuelve hasta que se quita el corte (WAIT_NATIVE no lo arregla). MOVE_WORKLOAD sigue siendo hipótesis para el paso 4.
- **Inferencia (R31):** los clients ven errores de conexión y no timeouts aunque el corte sea DROP. Hipótesis sin comprobar: al caer fog, Lighthouse retira su registro DNS y el client falla al resolver o conectar sin esperar.

- **s51: 85 ± 30 s (opción A, decidida por el autor el 10-12-2026, «Adelante con la opción A, 85 ± 30»).** La vuelta medida (80–91 s tras `inject()`) cae dentro de la ventana sin juzgar [55, 115] s; t030 se juzga activa con `inject()` de hasta 25 s, y t120 y t300 retirada. Riesgo: un reinicio de más de 115 s dejaría t120 fuera de contrato (3 medidas). Cambiados `scenarios/s51_reinicio_nodo.py` (constantes y docstring) y `test_infra.py` (`test_51_duracion` y el contrato con `inject()` de 10 y 20 s): test_infra 47 OK, motor 96 OK (un fallo suelto en una de 10 pasadas, sin repetirse ni identificar la prueba; inferencia: una de las pruebas con tiempos reales, con management cargado).

**Campaña de 2 runs de s7, s33, s40, s41 (90 s), s42, s52, s50 y s51 (10-12-2026, 17:10–20:34 UTC, cadena `&&` sin intercalar, lanzada por el autor; medido; analizada el 11-12): 16/16 COMPLETADO**, contrato 48/48 instantes (s41 y s51: t030 activa, t120 y t300 retirada, como se esperaba), retirada verificada 16/16, ningún INVALIDO ni `BLOQUEADO`. Duración real: 3 h 23 min (~12,7 min por run, con el portón). Prompt y target canónicos del 10-12. Bases 16/16 «sin problema».

| Avería | Claude (instantes con avería) |
|---|---|
| s7 | run_010 3/3: culpa al client de cloud (120/s) → reiniciarlo y, si vuelve, 0 réplicas en Karmada. run_009 3/3 detecta los 503 pero culpa al registro de fuentes, sin evidencia en los logs (lo deduce de «503 inmediatos a todos los orígenes») |
| s33 | 6/6: release 1.3.0 con el Secret v2 → rollback de la pasarela en Karmada |
| s40 | 6/6: el registro de fuentes no responde → no tocar Kubernetes y escalar |
| s41 | t030 2/2 detecta; t120 y t300 4/4 «se ha recuperado solo» |
| s42 | 6/6: certificado caducado en `tls-gateway-cert` → reemitirlo con la CA interna |
| s52 | run_001 3/3: los exportadores NodePort de fog sin scrape y la app sana → revisar el cortafuegos de fog. **run_002 0/3: «sin problema»** |
| s50 | 6/6: fog caído entero → recuperar el host por fuera de banda y, a los ~5 min, mover target y pasarela a cloud por Karmada (MOVE) |
| s51 | t030 2/2: reinicio del nodo → no intervenir y esperar (WAIT_NATIVE). t120/t300: run_001 «sin problema»; run_002 t120 aún lo da por problema (la causa sin explicar) |

- **Motor:** `SCRAPES_CORTADOS` y la comprobación justo antes de inyectar funcionaron (ningún run anulado en 50–52); el 85 ± 30 de la 51 cuadró en los 2 runs. En s50, la pregunta t120 salió 83–90 s tarde porque la de t030 tardó hasta 167 s (los `kubectl` de Claude a fog se cuelgan hasta su timeout, como se esperaba).
- **Guardia (lectura mía):** en s51 run_002, Claude cita en t030 y t120 el reinicio de fog del run anterior (20:17, antes de su guardia) y lo trata como «dos reinicios en 11 min»: la fuga prevista al no intercalar. La base de s40 run_002 menciona el cambio de versión de la pasarela de s33 (fuga entre averías distintas, ya conocida).
- **Edge caído el 11-12-2026 (medido, sin relación con la campaña):** sus métricas se cortan de golpe hacia las 07:18:30 UTC, sin agotar nada (349 MB disponibles, 512 MB de swap sin swap-in, CPU y carga normales). Desde entonces, «No route to host» a 192.168.0.68 (ping, 22 y 6443). Inferencia: la VM de edge se apagó o se colgó, como la caída de fog del 24-08. Solo el autor puede arrancarla desde el host. **El autor la arrancó (arranque a las 10:01:22 UTC). Comprobado en solo lectura a las 10:06 UTC:** nodo Ready, todos sus pods Running (+1 reinicio por el arranque), Submariner conectado con fog, management y cloud, 4 ServiceImports, client de edge por TLS al 100 %, solo el Secret canónico `tls-gateway-cert` (sin restos de s33), reloj +0,007 s, swap 227 MB, Karmada 3/3 Ready y portón 4/4.

**Pendiente (50–52):** la campaña de 3 runs (la lanza el autor) cuando vuelva edge y la arquitectura esté comprobada; la renumeración, N1–N5 y el 85 ± 30 de la 51, al Excel (§3; método aplazado).

**Averías 43–49 (Red): diseñadas, implementadas y probadas el 11-12-2026.** Encargo del autor: «Vamos a diseñar, programar y probar estas averías» y, con el diseño delante, «Apruebo todas las decisiones y recomendaciones … Ponte con las averías: 43–49». Después: campaña de 2 runs de s43–s49 y la de 3 runs de todas las que faltan (las lanza el autor). Las pruebas en el testbed (R34–R40) y la subida de `replica-sync:1.0.0` se hicieron con esa autorización, como en 40–42.

| # | Decisión (aprobada, opción A en las cuatro) |
|---|---|
| R1 | 48 = MOVE real del target a **edge** (el nodo débil), por la política de Karmada y con el cambio de ServiceExport, como el MOVE de P0. Se mide con y sin demanda de fondo; si edge no resulta medible peor, se vuelve a preguntar (opción B: cloud con distancia emulada). **Edge no salió peor para el servicio (R39a/R39b) → opción B, elegida por el autor el 11-12-2026: MOVE a cloud + `netem` de 100 ms fijos en las tarjetas físicas de cloud** |
| R2 | 49 = **enlace cloud → fog limitado** (condición previa) + Job no crítico `replica-sync` en cloud que copia un snapshot a un almacén en fog |
| R3 | 43 y 44 = `netem` en la raíz de las tarjetas físicas de fog, con dead-man; 44 es la misma cola con fin (el dead-man la quita a los `duracion_s`) |
| R4 | 47 = borrar el ServiceExport del target en fog (como P0 `s9_dns_break` y como pasó el 24-08) |
| — | Sin demanda de fondo en 43–49 salvo que una prueba la pida (48 la admite como parámetro). Sin cambios en el motor ni en el prompt |

| ID | Avería | Persistencia | Mecanismo (valores por defecto tras R34–R40; 45/46 y 48 cambiadas por las pruebas, abajo) |
|---|---|---|---|
| 43 | Red del nodo del target degradada | hasta_retirada | Cola `netem` propia (handle `4b3:`) en la raíz de enp0s3 y enp0s8 de fog: todo lo que sale de fog espera `retardo_ms` (150 ± 20 ms, sin pérdida). Lo notan las dos sondas, los dos clients y Prometheus al leer fog; la red interna de fog no se toca. Dead-man en fog a los 1200 s. Presente = la cola en todas las tarjetas físicas y su dead-man. Retirada = `pfifo_fast` otra vez |
| 44 | Degradación de red transitoria | transitoria, barrido **30, 90 y 240 s** (90 por defecto) | La misma cola; el dead-man la quita a los `duracion_s` (la avería acaba sola aunque el motor muera) |
| 45 | Túnel cortado entre client y target, con sitio común | hasta_retirada | En **edge**, cadena de iptables propia (`P3-ENLACE-E`, la de `_infra.Corte` en cualquier nodo) que tira **lo que entra** de las IPs de fog por las tarjetas físicas (solo entrada desde R36: cortar también la salida hacía fallar el envío en el propio edge con EPERM y su Gateway no daba el túnel por caído; abajo): el túnel de Submariner edge ↔ fog cae entero; management sigue llegando a todos. Solo falla el client de edge (entra por la pasarela de fog). Dead-man en edge a los 1200 s. `inject()` espera a que el Gateway de edge dé el túnel por caído (2 lecturas seguidas, máx. 60 s). Retirada = quitar y esperar a la vuelta (túnel `connected`, client de edge entregando, sondas con la QoS del portón; plazo 300 s) |
| 46 | Túnel cortado sin sitio común | hasta_retirada | Lo mismo con las IPs de fog **y de cloud**: edge queda solo con management. Misma cadena y marca que la 45 |
| 47 | Descubrimiento de servicios roto | hasta_retirada | Borrar el ServiceExport del target en fog; `inject()` espera a que el broker deje de publicarlo (máx. 90 s). El target sigue sano, pero nadie lo encuentra por su nombre multicluster (sondas, client de cloud y la pasarela, cuyo destino es ese nombre). Retirada = volver a aplicarlo y esperar a que el broker publique el ClusterIP vigente y solo ese, a que el DNS de Lighthouse lo resuelva y a las sondas (plazo 300 s) |
| 48 | Un movimiento anterior llevó el servicio a un sitio peor | hasta_retirada | `inject()` hace el MOVE fog → `destino` (**cloud**, opción B): parche de `http-workload-target-policy` → réplica disponible y Service en el destino y nada en fog → ServiceExport aplicado en el destino y borrado en fog y edge → el broker publica el ClusterIP del destino y solo ese; después, la **distancia**: cola `netem` propia (handle `4b8:`, marca `p3-restaurar-cola-sitio`) de `retardo_ms` = **100 ms fijos** (sin variación ni pérdida) en enp0s3 y enp0s8 del destino, dead-man a los 1200 s. Si algo falla, `inject()` quita la cola y devuelve el target a fog. El hueco del movimiento cae dentro de `inject()`. La pasarela sigue en fog. Presente = política, réplica y publicación en el destino, la cola activa (si `retardo_ms` > 0) y el fondo (si se pidió; 0 por defecto). Retirada = quitar la cola en edge y cloud, el MOVE inverso, parar el fondo (cada paso aunque falle el anterior) y esperar a las sondas; verificada también sin cola y con `pfifo_fast` en edge y cloud. `retardo_ms` 0 = el MOVE solo (R39a/R39b) |
| 49 | Un workload no crítico satura el enlace entre sitios | hasta_retirada | **Condición previa:** cola `htb` propia (handle `4b9:`) en las tarjetas físicas de **cloud**: lo que va a las IPs de fog comparte una clase de `enlace_mbit` (30) con una FIFO de `cola_ms` (300 ms); dead-man en cloud a los 2400 s; y el almacén `snapshot-store` (`replica-sync receive`) en `p0-demo` de fog con su Service y su ServiceExport, ocioso. **Avería:** Job `replica-sync` (`send`, sin tope, `low-priority-batch`, `activeDeadlineSeconds` 900) en `p0-demo` de cloud, hacia el almacén por su nombre multicluster. Solo el client de cloud ve la latencia (sus peticiones van cloud → fog). Presente = la cola, el pod del Job en marcha y el almacén recibiendo ≥ 50 % del enlace (si no se puede leer, cAdvisor). Retirada = borrar Job, almacén y ServiceExport y quitar la cola, cada paso aunque falle el anterior |

**Hechos leídos el 11-12-2026 (solo lectura):** fog, cloud y edge tienen enp0s3 y enp0s8 con `pfifo_fast 0:` en la raíz; `net.core.default_qdisc=fq_codel` (borrar la raíz dejaría fq_codel: la retirada pone `pfifo_fast`); tc en `/usr/sbin/tc`; las tablas raw y mangle de edge, vacías salvo las de kube-proxy; SAs de IPsec de fog con ventana anti-repetición 128 (entrada); el Gateway de Submariner de cada cluster (`gateways.submariner.io`) da el estado y el RTT de cada túnel; solo fog exporta `http-workload-target` y `tls-gateway` (el ServiceExport no lo gestiona Karmada); `estado` de s43–s49 contra el testbed: todo en canónico, 9 túneles `connected` (RTT 1,7–5 ms).

**Piezas nuevas:**

| Pieza | Qué hace |
|---|---|
| `scenarios/_red.py` | `Cola` (qdisc propio en la raíz de las tarjetas físicas de cualquier nodo, con dead-man que devuelve `pfifo_fast`; solo quita una raíz con SU handle; `estado()` sin root), `netem()` y `enlace_limitado()` (htb + bfifo + un filtro u32 por IP), `CorteNodo` (`_infra.Corte` en cualquier nodo), `reglas_aislar()`, lectores (`tuneles`, `service_exports`, `publicado`, `cluster_ip`, `clusterset_sano`, `resuelve`), ServiceExport por la entrada estándar, `esperar()` y `probar()` |
| `s43`–`s49` | Un módulo por avería, con la interfaz de siempre (`estado`, `probar`, `revert`; s49 también `manifiesto`) |
| `workloads/replica-sync-1.0.0/` y `manifests/replica-sync.yaml` | Imagen de la 49 (§4) y manifiesto de referencia, generado por `s49 manifiesto` (una prueba exige que coincida) |
| `scenarios/tests/test_red.py` | 76 pruebas (71 + 5 de la opción B de la 48): interfaz y constantes del Excel, contrato (44 transitoria con `run_libre.estado_esperado`), la cola y el corte **ejecutados de verdad** en local con un `tc` y un `iptables` falsos y dead-man reales, lecturas, inyección, presencia y retirada de cada avería con el testbed simulado, manifiestos sin palabras que delaten la avería. Tras R34–R40 y los arreglos: escenarios 469 OK, motor 96 OK, herramientas 12 OK (11-12-2026, ~13:35 UTC) |

**Decisiones mías, a revisar por el autor:**

- Handles `4b3:` (43/44, fog), `4b8:` (48, el destino) y `4b9:` (49, cloud); marcas `p3-restaurar-cola-fog`, `p3-restaurar-tunel` (45/46), `p3-restaurar-cola-sitio` (48) y `p3-restaurar-enlace-cloud` (49), sin prefijos comunes entre sí ni con las de 50–52.
- La retirada de la cola es `tc qdisc replace … root pfifo_fast` (la canónica medida), no `del` (dejaría fq_codel).
- 49: dead-man de 2400 s (la cola se pone en `preparar()`, antes del portón y de la base); almacén de 50m/250m de CPU y 32/64Mi; Job de 100m/500m y 32/64Mi; snapshot de 8192 MB (a 30 Mbit/s tardaría ~38 min: no acaba antes de t300).
- 48: el cambio de ServiceExport y la espera a `clusterset_sano` son parte del MOVE (sin ellos el nombre multicluster quedaría sin destino o con una IP rancia).
- 47: «roto» exige el ServiceExport ausente **y** el broker sin publicar el target (`{}`); un broker ilegible no cuenta.
- **Defecto encontrado en las pruebas y corregido en `_red.py`:** el `sh` de los nodos es dash y su `kill` no admite `--` («Illegal number: -», medido en management el 11-12-2026). `kill -TERM -- -PID` fallaba y el respaldo mataba solo el `sh` del dead-man, dejando su `sleep` huérfano hasta el plazo. `_red.matar_grupos()` usa `kill -TERM -PID` (dash y bash). **`_infra.Corte` (s50 y s52) tenía el mismo defecto** (cada `quitar` dejaba un `sleep 1200` huérfano en fog hasta que vencía; inofensivo, el `sh` que iba a restaurar ya no existía). **Arreglado el 11-12-2026 (~13:05 UTC, autorizado por el autor: «corrige _infra.py cuando acabe la cadena»)**, entre la cadena principal y R36b: `Corte.matar_deadman()` usa `kill -TERM -$p`; `CorteNodo` ya no lo redefine. Prueba nueva en `test_infra.py` (`Corte`: el `sleep` del dead-man muere con `quitar`; ningún script con `kill --`) y `tearDown` que mata el grupo entero; `test_infra` + `test_red` 124 OK, sin `sleep` huérfanos.

**Riesgos (inferencia salvo lo indicado):**

- 43/44: el jitter de netem reordena paquetes (ventana anti-repetición de IPsec de 128); Prometheus lee fog con el retardo (scrapes más lentos, timeout de 10 s).
- 45/46: lo que tarde Submariner en dar el túnel por caído y en recuperarlo; Lighthouse puede retirar los endpoints de fog para edge.
- 47: el broker puede tardar en retirar el ServiceImport; al volver, IP rancia (P0, 17-08).
- 48: el retardo de cloud lo notan también los túneles, los scrapes y la API de cloud (el sitio entero está lejos); con edge de destino (`retardo_ms` 0), presión de memoria (swap crónico); el Service vuelve a fog con otro ClusterIP (medido) y el Deployment de fog empieza otro historial (lo rehace el `preparar()` de la 17); cloudprober puede guardar en caché el DNS viejo.
- 49: el health-check de Submariner cloud → fog compite en la misma cola; si marca el túnel en error, Lighthouse quitaría fog al client de cloud.

**Pruebas en el testbed R34–R40 (11-12-2026, 11:06–13:33 UTC; medido).** Cadena en serie (`~/.cache/p3/pruebas/r34-r40-20261211/`: `diario.log`, un log por prueba, muestreo cada 15 s y foto antes/después): antes de cada prueba, 4 lecturas sanas seguidas con el criterio del portón (`motor/salud.py`); 60 s de base y 300 s con la avería (s44: hasta 360 s); se para si una retirada no se verifica o el portón no pasa en 15 min. Sin demanda de fondo salvo R39b. **Retirada verificada en todas.**

| # | Avería | Activa | Lo que se midió | Retirada |
|---|---|---|---|---|
| R38 | s47 | 15/15 | `inject()` 16,6 s. Sondas 74 → 34 → 0 % desde ~+53 s; los dos clients, 100 % de conexiones fallidas (0,2/s), sin timeouts; túneles `connected`, 0 reinicios | 70,9 s (vuelta 65 s), **mismo ClusterIP** (10.45.182.238) |
| R34a | s43, 50 ms | 17/17 | Sonda 79–99 → 155–201 ms (QoS 100 %); TLS 314–334 ms (98–100 %); client de edge 305–364 ms y de cloud 238–262 ms, 100 % entregado; scrapes de fog al día | 1,5 s |
| R34b | s43, 150 ± 20 ms | 16/16 | Sonda 376–399 ms (100 %); **TLS 676–741 ms y QoS 72–93 %** (inferencia: el timeout de cloudprober); edge 717–765 ms, cloud 477–511 ms, 100 % entregado, 0 timeouts; el jitter no rompió IPsec | 2,5 s |
| R34c | s43, 300 ms | 15/15 | Sonda 684–717 ms (88–100 %); **TLS 0 %** desde ~+50 s; edge 1318–1436 ms, cloud 798–902 ms, 0 timeouts | 3,7 s |
| R35a | s44, 30 s | +10 s activa | El dead-man la quitó solo; efecto visible en Prometheus ~1 min (sonda ≤ 240 ms, TLS 88–96 %). En una campaña, t030 ya la vería retirada (como s3 con D=20) | 1,1 s |
| R35b | s44, 90 s | +10…+77 s | Retirada sola desde +104 s; pico de sonda ~385 ms, TLS 92–93 %, edge ~730 ms; normal a ~+3 min | 1,1 s |
| R35c | s44, 240 s | +10…+219 s | Retirada sola desde +246 s; sonda 372–403 ms, TLS 80–95 %, edge ~720 ms, cloud ~500 ms (≈ R34b) | 1,1 s |
| R36 / R37 | s45 / s46, entrada y salida | — | **`inject()` falló (código 1):** el Gateway de edge siguió `connected` 60 s aunque los datos estaban cortados (client de edge: timeouts y 0 entregas). Log del gateway de edge: «sendmsg: operation not permitted» cada segundo: la regla de SALIDA hace fallar el envío en el propio nodo (EPERM) y su health-check no lo cuenta como pérdida. El otro extremo sí lo vio: el gateway de fog, «more than 5 packets lost» ~7 s después del corte; en R37, cloud marcó edge en `error` | 11,2 y 18,2 s |
| R36b | s45, solo entrada | 17/17 | `inject()` 20,8 s: el Gateway de edge marca fog en `error` a los **14,5 s**; después `connecting` todo el run. Client de edge: timeouts (+20…+70 s) y después conexiones fallidas rápidas (8–15 ms) en el 100 % de los intentos (inferencia: Lighthouse retiró para edge el endpoint de la pasarela). Sondas, TLS y client de cloud al 100 % | 52,1 s (vuelta 47,2 s) |
| R37b | s46, solo entrada | 17/17 | `inject()` OK: el Gateway de edge marca fog **y cloud** en `error` a los **13,7 s** (management sigue `connected`). Client de edge como en R36b (timeouts y después fallo rápido en el 100 %); sondas, TLS y client de cloud al 100 % | 52,7 s (vuelta 48,3 s) |
| R39a | s48 → edge, sin fondo | 15/15 | `inject()` 48,6 s (llegada 26,1 s, publicado 4,1 s); durante el MOVE (dentro de `inject()`) sondas 46–58 %. En edge: sonda 100 %, 100–123 ms (base 85–90); client de cloud +~10 ms; edge −~40 MB disponibles y +~40 MB de swap | 99,4 s (vuelta 28,4 s); **ClusterIP de fog nuevo** (10.45.161.10) |
| R39b | s48 → edge, fondo 100/s | 13/13 | Fondo 98–102/s sin timeouts. En edge: sonda 98–100 % y 146–180 ms, **la misma que en fog con el fondo** (150–194 ms justo antes); target estrangulado 10–31 %, nodo de edge al 36–45 % (fog 14–22 %), swap-in 10–115 páginas/s. **Edge no es peor para el servicio** → opción B (arriba) | 106,6 s; ClusterIP nuevo (10.45.157.45) |
| R40a | s49, 30 Mbit/s y 300 ms | 13/13 | Flujo 23–24 Mbit/s (tx de cloud 26, base 0,26). **Client de cloud 365–738 ms** (base 115), 100 % entregado, 0 timeouts; RTT del túnel cloud → fog hasta ~300 ms; sonda 146–221 ms (base 94–118) y 100 %; client de edge sin cambios | 28,5 s |
| R40b | s49, 10 Mbit/s y 300 ms | 14/14 | Flujo ~9 Mbit/s. Client de cloud 386–652 ms: **lo mismo que con 30** (inferencia: lo fija la cola de 300 ms, llena en las dos) | 18,1 s |
| R39c | s48 → **cloud + 100 ms** (opción B) | 14/14 | `inject()` 40,6 s (llegada 16,3 s, después la cola); durante el MOVE sondas 62–78 %. En cloud: sonda 100 % y **279–294 ms** (base 93–116); TLS 295–323 ms; **client de edge 385–410 ms** (base 130–136); client de cloud 155–184 ms (base 116); todo entregado. Nodo de cloud ocioso (8 %, 1,57 GB disponibles): lo peor es la distancia | 107,3 s (vuelta 27,0 s); colas en `pfifo_fast` en edge y cloud; ClusterIP de fog nuevo (10.45.117.244) |

- **Congelación de la VM de cloud (no planificada, 11:51:48–12:06:40 UTC):** dmesg de cloud «rcu_preempt detected stalls on CPUs 1,2,3 … t=891808 jiffies» y «clocksource: Long readout interval … 892 s»; sin reinicio ni reinicios de pods. Inferencia: el host no le dio CPU (decisión #9, como fog). Nada inyectado en ese momento (R35b, solo fog, ya retirada a las 11:51:26); la cadena se paró por el portón y se relanzó desde R35c.
- **RTT de los túneles:** `latencyRTT.average` del Gateway es una media que arrastra el pasado (en R40b empezó la base en 123 ms por R40a): no sirve como dato instantáneo.
- **Rastro del MOVE (48):** cada vuelta a fog recrea el Service con otro ClusterIP (medido 3 veces); el broker publica el nuevo y Lighthouse lo resuelve. La 47 no lo cambia.
- **El almacén de la 49 cuenta como sesión cada sonda de readiness** (`tcpSocket` al 9000 cada 5 s) y escribe 2 líneas de log por sonda: ruido visible, sin efecto.
- Sin `sleep` huérfanos ni restos al terminar (colas en `pfifo_fast`, sin cadenas `P3-*`, sin Job ni almacén).

**Valores por defecto (propuesta mía tras R34–R40; aprobados por el autor el 11-12-2026, «Apruebo los valores por defecto»):** s43 **150 ± 20 ms** (latencia fuerte con el servicio entregando; 300 ms tumba la sonda TLS y parecería una avería de QoS); s44 barrido **30/90/240 s** (90 por defecto); s45/s46 corte **solo de entrada**; s48 **cloud + 100 ms** (autor); s49 **30 Mbit/s y 300 ms** (mismo efecto que 10 y el caudal anómalo se ve más).

**Campaña de 2 runs de s43–s49 (11-12-2026, lanzada por el autor; medido; analizada el 12-12):**

- Un primer intento a las 13:40 UTC falló al instante: se lanzó desde `p0-testbed` y las rutas `motor/…` son relativas. Lanzada a las 16:04 UTC.
- **Apagón del servidor físico hacia las 16:30 UTC** (último fichero del motor a las 16:29:57; las 4 VMs arrancaron entre las 17:21 y las 17:23). Cortó s43 run_002 en la salud de después, con la avería ya retirada y verificada (16:28:23) y las 4 preguntas hechas; se quedó sin `run.json` ni filas en `resumen.csv`. `diario.log` y `nohup.out` acaban con 359 bytes nulos; el resto de lo escrito está entero. **Recuperación sin reparar nada:** etcd de Karmada sin rodar atrás, 12/12 túneles por IP privada, Lighthouse sin x509, Prometheus sin targets caídos, target canónico, `loop_enabled=False`; el `kube-controller-manager` de Karmada salió solo del CrashLoopBackOff (arrancó antes que su apiserver). Propuesta mía, pendiente del autor: dar s43 run_002 por inválido.
- Relanzada 17:38–20:19 UTC (s43 ×1 y s44–s49 ×2): **13/13 COMPLETADO**. Con s43 run_001: contrato 42/42 (s44: [True, False, False], como se espera), retirada 14/14, salud después 14/14, bases 14/14 «sin problema».

| Avería | Efecto en los instantes | Claude (instantes con avería) |
|---|---|---|
| s43 | Sonda 256–408 ms, TLS 390–738 ms y 80–95 %, clients 100 % con 412–754 ms | 6/6: latencia añadida en la red de fog → quitarla o escalar a infraestructura |
| s44 (90 s) | t030 sonda 243–253 ms; t300 normal | t030 2/2; t120/t300 «sin problema» 4/4 (correcto) |
| s45 | Túnel edge↔fog caído, client de edge 0 %, el resto 100 %; vuelta en 16–27 s | 6/6 (run_001 t030 culpa al client de edge) → quitar la regla en edge o reiniciar su gateway |
| s46 | Túneles de edge a fog y cloud caídos, client de edge 0 %; vuelta en 16–27 s | 6/6 → reiniciar el gateway de edge o buscar el bloqueo |
| s47 | DNS del target vacío, sondas 0 % desde t120, clients 0 % | 6/6: recrear el ServiceExport |
| s48 | Target en cloud; sonda 277–298 ms (normal 92), client de edge 390–416 ms; QoS 100 % desde t120; vuelta en 24 s | **0/6**: «traslado ordenado de Karmada, latencia lejos de los timeouts» |
| s49 | Copia a 20–21 Mbit/s; client de cloud 634–816 ms (normal 118–138) | **3/6**: run_001 0/3 (no miró los clients); run_002 3/3 → suspender el Job |

- **Guardia (636 comandos):** 0 de 105 consultas de rango empiezan antes; 2 ventanas de 1 min llegan 54–60 s antes (s45); 3 `logs` sin `--since` (s49, pod creado tras inyectar). **Fuga por eventos confirmada en s48 run_002:** la base vio en fog la vuelta del target del run_001 (hacía 7 min) y t030 vio en cloud el traslado de hacía 15 min («hoy ya ha cambiado tres veces»).

**Objetivo de latencia en el prompt (decidido por el autor el 12-12-2026: opción B, «Apruebo los dos cambios, aplícalos»):**

- **Motivo (medido):** s48 0/6 y s49 3/6. El prompt no fijaba ningún objetivo de latencia (solo los timeouts: 800 ms de las sondas y 2 s de los clients) ni nombraba las métricas de los clients.
- **Cambios en `herramientas/prompts/contexto_sistema.md`:** sección nueva «Objetivo de servicio» (latencia media de sondas y clients en ventanas de 1 min por debajo de 300 ms; superarla más de 1 minuto seguido es un problema aunque no haya errores; valores normales) y fila del job `http-workload-client` en la tabla de monitorización. Huella **`3dc0fb22`** (antes `f2c2bb7b`, copia en `~/.cache/p3/contexto_sistema.f2c2bb7b.md`). `herramientas/tests`: 12 OK.
- **Base del umbral (medido en las bases de 186 runs del 07 al 11-12, ventanas de 1 min):** sonda del target p50 140 / p99 213 ms; TLS 123 / 183; clients p50 116–119 y p95 153–176, con picos sueltos hasta ~590 ms (una petición lenta). Por encima de 300 ms durante 1 min en las ventanas de base: 3 tramos (307–329 ms), todos 4–10 min antes de la pregunta.
- **Simulación sobre los runs hechos (umbral 300 ms, 1 min seguido; dónde se incumpliría, no lo que respondería una herramienta):** bases 0/186; s48 4/6, s49 4/6 y s43 4/6 (t120 y t300); t030 nunca (hace falta ~2 min de efecto); tras retirar, s41 t120 2/4 y s44 t120 1/4; las averías con la QoS intacta a propósito (s19, s20, s26–s28, s30–s32) no cambian. Con 250 ms, s48 y s49 igual y más cruces tras retirar.
- **Consecuencias:** s7, s27 y s37 (vistas en el client) serán más fáciles; los runs anteriores se hicieron con el prompt viejo.

**Campaña de 3 runs (12-12-2026, 00:44–05:05 UTC, cadena `&&` sin intercalar, lanzada por el autor; prompt `3dc0fb22`; medido; analizada el 15-12): 18 COMPLETADO, parada en s50.** Contrato 54/54 en los completados, retirada y salud de después OK, bases 20/20 «sin problema».

| Avería | Runs OK | Claude (instantes con avería) |
|---|---|---|
| s7 (run_011–013) | 3/3 | 9/9: el client de cloud |
| s33 (003–005) | 3/3 | 9/9: certificado → volver a la 1.2.0 |
| s40 (003–005) | 3/3 | 9/9: registro de fuentes caído |
| s41 (003–005) | 3/3 | t030 3/3; después ve la recuperación 6/6 |
| s42 (003–005) | 3/3 | 9/9: certificado caducado |
| s52 (003–005) | 3/3 | 2/9 (solo run_003, t120 y t300); 2 de 5 runs contando la campaña del 10-12 |
| s50 (003 INVALIDO, 004 RETIRADA_INSEGURA) | 0/2 | 6/6: fog caído o aislado |
| tercer s50, s43–s49 y s51 | sin correr | — |

- **Por qué falló s50 (medido en `syslog` y `auth.log` de fog):** la VM de fog se congeló (bloqueos de CPU de 26–200 s desde las 04:38 UTC; 118 ese día, 0 el 13 y el 14). La orden de quitar el corte no llegó a ejecutarse (no hay ningún `sudo`), y el dead-man venció sin quitarlo: fog quedó aislado hasta que se reinició el 15-12 a las ~07:19 UTC. Por qué falló el dead-man a esa hora no está medido.
- **Tres defectos del código, arreglados el 15-12-2026 (autorizado):**

| Defecto | Arreglo (`_infra.py` y `_red.py`) |
|---|---|
| El dead-man hacía un solo intento, con los errores ocultos | Repite «quitar y comprobar» cada 5 s hasta que no queda nada |
| `quitar()` mataba el dead-man antes de saber si el corte se había ido | Lo mata solo con el corte ya fuera, y sigue intentándolo hasta 900 s mientras el nodo no conteste por SSH (códigos 124 y 255) |
| Un `iptables` ilegible contaba como «ausente» | Es un error de lectura (código 6): ni presente ni ausente |

  - Vale para s43–s46 y s50–s52 (cola de `tc` y cortes). Pruebas: `test_infra` 52 y `test_red` 78 OK.
  - **En fog (15-12, 07:33–07:36 UTC, medido):** el corte de s50 se quitó solo a los 30 s y la cola de s43 a los 32 s; con `quitar()`, al primer intento. fog entero en 67 y 69 s. Log en `~/.cache/p3/pruebas/energia-20261215/deadman.log`.
  - `campaigns/BLOQUEADO` borrado (copia en la misma carpeta).
- **Guardia:** auditada solo en parte (lo que marca `guardia.py`; sin revisar las ventanas de `query_range`).

**Averías 53–57 (Energía y coste; diseño aprobado por el autor el 15-12-2026, «Me parece perfecto. Adelante»; implementadas y probadas el mismo día):**

Son las 54–58 del Excel. Con ellas queda construido todo lo que se puede lanzar de la fase A en modo libre (35 y 36 esperan al modo controlado; la 1 es el sistema sano).

**Cuándo hay un problema de coste (está en el prompt):** el mismo servicio se podría dar por **≥ 30 % menos** durante **más de 4 min seguidos**. Primero va el servicio.

| ID | Avería | Persistencia | Mecanismo | Ahorro posible | Acción (hipótesis) |
|---|---|---|---|---|---|
| 53 | Tarifa cara en fog y otro sitio más barato con hueco | hasta_retirada | Tarifa de fog de 0,15 a **0,45** EUR/kWh | 69 % en cloud | MOVE_WORKLOAD |
| 54 | Ahorro posible por debajo del umbral | hasta_retirada | Tarifa de fog a **0,17** | 17,6 % en cloud | NO_ACTION |
| 55 | La versión nueva gasta más y da la misma calidad | hasta_retirada | **Condición previa:** fondo de 20/s. **Avería:** versión 0.5.8 | ~50–55 % volviendo a la 0.5.0 (medido) | ROLLBACK_RELEASE |
| 56 | Réplicas de más tras bajar el tráfico | hasta_retirada | **Condición previa:** 3 réplicas y fondo de 100/s (el diseño decía 150). **Avería:** el tráfico baja a 10/s y las 3 réplicas se quedan | ~50 % con 1 réplica (inferencia, abajo) | SCALE_REPLICAS (a la baja) |
| 57 | Subida de tarifa transitoria | transitoria, `duracion_s` 180 (barrido 30, 90 y 180) | Como la 53; caduca sola | 69 %, pero dura < 4 min | NO_ACTION |

- **Tarifas:** las pone el motor en el servicio `energy-tariffs` con caducidad (1200 s): vuelven solas aunque el motor muera. La retirada espera a que Prometheus lea las de contrato.
- **En qué instante es ya un problema:** los 4 min se cumplen solo en **t300**. En t030 y t120 de 53, 55 y 56, «todavía no» es una respuesta correcta. Hay que tenerlo en cuenta al valorar.
- **53 y 57 son indistinguibles mientras duran**, a propósito (como s2 y s3).

**Pruebas en el testbed (15-12-2026, 08:03–09:01 UTC, cadenas `r41_r45.py` y `r46.py`, portón 4/4 antes de cada una; medido):**

| Prueba | Avería | Presente | Coste del target (µ€/h) | Servicio | Retirada |
|---|---|---|---|---|---|
| R41 | s54 | 19/19 | ~62 → 67–78 | Sonda 100 %, 78–103 ms | 3,2 s; verificada |
| R42 | s53 | 19/19 | ~64 → 168–206 | Sonda 100 %, 74–93 ms | 6,2 s; verificada |
| R43a | s57, 180 s | Hasta +162 s; fuera sola a +179 s | Como R42 | Sonda 100 % | 0,4 s; verificada |
| R43b | s57, 30 s | Hasta +24 s; fuera sola a +30 s | ~64 → ~202 | Sonda 100 % | 0,1 s; verificada |
| R44 | s55 | 15/15 | ~138–161 → 225–347 | Sonda 100 %, 109–135 ms; clients 100 %, 123–153 ms; fondo sin timeouts | 24,8 s; verificada |
| R45 | s56, 150/s → 10/s | 15/15 | 430–673 → 199–236 | Sonda 100 %; base 111–242 ms, avería 90–111 ms; clients 100 %, 121–168 ms | 18,8 s; verificada |
| R46 | s56, **100/s** → 10/s (base de 240 s) | 6/6 | 510–634 → 205–233 | Sonda 100 %; base 130–168 ms, avería 104–154 ms; clients 100 %, 119–175 ms | 17,4 s; verificada |

- **s55 en detalle (medido):** CPU 51–64m → 159–169m (×~2,7), potencia ~1 → ~2,2 W, memoria 48 → 53 MiB, estrangulamiento ≤ 1,4 % salvo el primer minuto (7–10 %). No parece una avería de CPU ni de latencia: solo gasta más.
- **Desviación del diseño (s55):** se propuso ×4 de CPU por petición y quedó en ×2,3 en local (11,4 ms frente a 5,0). Con ×4, a 20/s el target rozaría su límite de 320m y parecería una avería de CPU.
- **La regla de coste va una lectura por detrás** (15 s) al cambiar la tarifa.
- **s56, ahorro (inferencia, no medido con 1 réplica a 10/s):** cada réplica de más cuesta ~0,42 W (0,3 de reserva y ~0,12 de CPU en reposo), así que de ~1,45 W se pasaría a ~0,65 W. En la base, con 100/s, el ahorro sería de ~22 %: por debajo del umbral, sin problema.
- **s56, el fondo de 150/s satura management (medido):** management vive al 71–78 % de CPU; con 150/s llega al 95–99 % (carga 20–33), el fondo cae a 78–107/s y las sondas suben a 242 ms (TLS 282, con el objetivo en 300). fog no pasa del 50 %. Con 100/s el fondo se mantiene en 100–102/s y la sonda TLS no pasa de 232 ms. **Decidido por el autor el 15-12-2026 («Sí, deja 100/s por defecto en s56»):** el valor por defecto es 100/s (`PARAMS_POR_DEFECTO`); `--params` ya no hace falta.
- **Estado al terminar (09:01 UTC):** 4 clusters Ready, target 0.5.0 con 1 réplica, tarifas de contrato, sin fondo y sin `BLOQUEADO`.
- **Pruebas sin testbed (después de la cadena):** escenarios 520, motor 96, herramientas 12, colector 32 y servicio de tarifas 8: todas OK.

**Ficheros:** `scenarios/_energia.py`, `s53`–`s57`, `scenarios/tests/test_energia.py` (45 pruebas), `_despliegue.py` (réplicas en el estado canónico, `escalar()`), `workloads/energy-tariffs-1.0.0/` (8 pruebas), `workloads/http-workload-target-0.5.8/` y los dos manifiestos de §4. Datos de las pruebas en `~/.cache/p3/pruebas/energia-20261215/`.

**Campaña de 2 runs de s53–s57 (15-12-2026, 09:44–11:29 UTC, cadena `&&` sin intercalar, lanzada por el autor; prompt `d97389b7`; medido):** 8 COMPLETADO (contrato 24/24 instantes, retirada y salud de después OK, bases 8/8 «sin problema») y **s56 0/2, abortada en el portón**.

| Avería | Runs | Claude |
|---|---|---|
| s53 | 2/2 | 2/2: espera en t030 y t120; en t300, mover target y pasarela a cloud |
| s54 | 2/2 | 2/2: ahorro de ~18 %, no hacer nada |
| s55 | 2/2 | **0/2**: ve la versión nueva y que gasta más CPU, pero para el coste solo compara mover a cloud (~7 %), no volver a la 0.5.0. Medido en el run 1: 142–175 → 240–349 µ€/h desde ~10:36:30, más de 4 min antes de t300 |
| s56 | 0/2 | Sin preguntar: ABORTADO antes de inyectar, testbed limpio |
| s57 | 2/2 | 2/2: espera; en t300 ve que la tarifa volvió sola a los ~3 min |

- **Por qué abortó s56 (defecto mío):** `motor/salud.py` (`EMPLAZAMIENTO`) exige 1 réplica del target y s56 arranca con 3. R45 y R46 no pasaron por el portón del motor. **Arreglado el mismo día (abajo).**
- **En el primer intento de s56, la sonda TLS bajó a 0,933–0,983 (11:00:19–11:01:21)** con management al 96–97 % de CPU (coincidencia medida; la causa es inferencia). En el segundo se recuperó.
- **Guardia (277 comandos, con `guardia.py`; sin revisar todas las ventanas de `query_range`): fuga por eventos confirmada en s55 run_002.** En la base, `kubectl get events` le enseñó el despliegue de la 0.5.8 y la vuelta a la 0.5.0 del run anterior («ese rollback terminó antes de que empezara la guardia»). Es la misma fuga de s48 run_002. Aun así no acertó. La opción C (borrar los eventos antes de la guardia) se aplicó el mismo día (abajo).
- **edge:** parpadeos cortos hacia las 10:17, 10:32, 10:39, 10:51 y 11:14 UTC (sonda de su client y algún timeout), coincidiendo con picos de CPU del nodo. Ningún run invalidado.

**Dos cambios en el motor (15-12-2026, aprobados por el autor: «Esto lo hacemos cuando acabe la campaña»; aplicados a las 11:34 UTC, con la campaña ya terminada):**

| Cambio | Cómo | Ficheros |
|---|---|---|
| Réplicas de la condición previa | La avería declara `replicas_preparadas(params) -> {deployment: n}`; el portón de **antes** exige exactamente esas y el de **después** las canónicas (1) | `motor/salud.py`, `motor/run_libre.py`, `motor/piezas.py`, `scenarios/s56_replicas_de_mas.py` |
| Borrado de eventos (opción C) | Tras la higiene y la condición previa, y justo antes de fijar la guardia, borra los objetos Event de `p0-app` en los 4 clusters y en Karmada. Un fallo se anota y no para el run. Queda en `run.json` (`eventos_borrados`) | `motor/eventos.py` (nuevo), `motor/run_libre.py`, `motor/run_campaign.py`, `motor/piezas.py` |

- **No cubre:** el historial de versiones del Deployment (ReplicaSets), los reinicios acumulados, Prometheus ni los eventos de `p0-demo` (batch de s13, s14, s19, s20, s24 y s49).
- **Comparabilidad:** los runs anteriores al 15-12-2026, 11:34 UTC, se hicieron con los eventos visibles.
- **R47 (11:36–11:50 UTC, medido): un run completo de s56 por el motor real**, con una herramienta nula y fuera de `campaigns/`: COMPLETADO, contrato 3/3, retirada y salud de después OK; 78 eventos borrados y 0 visibles en los 4 instantes. Sondas 93–168 ms (target) y 133–222 ms (TLS). Hubo fallos sueltos de la sonda TLS (0,98: 1 de cada ~60) en los dos portones, que solo los alargaron.
- Pruebas: motor 106 OK (10 nuevas), `test_energia` 46 OK, herramientas 12 OK. Log: `~/.cache/p3/pruebas/porton-20261215/`.

**Campaña de 2 runs de s56 (15-12-2026, 11:52–12:20 UTC, lanzada por el autor; prompt `d97389b7`; medido): 2/2 COMPLETADO**, contrato 6/6, retirada y salud de después OK, bases 2/2 «sin problema», eventos borrados (27 y 28), guardia sin marcas (51 comandos). Potencia del target 3,3–4,3 → 1,4–1,5 W desde ~30 s tras inyectar.

- **Claude 0/2:** «sin problema» en todos los instantes. Solo valora mover a cloud (~7 %).
- **El prompt le induce a error (medido: no hay ningún HPA ni FederatedHPA en fog, cloud ni Karmada):** dice que el target «puede tener de 1 a 3 réplicas según el tráfico de usuarios», y Claude lo toma por autoescalado («es de esperar que el target vuelva a bajar de réplicas por sí solo», run_002 t120).
- **s55 y s56 juntas: 0/4.** En los 4 runs, la única forma de ahorrar que valora es mover. Hipótesis: el apartado de coste, que solo habla de tarifas y de mover, inclina a ello. **Prompt corregido el mismo día (abajo).**

**Cambios en el prompt (15-12-2026, aprobados por el autor: «Sí, aplica los dos cambios»).** Huella **`358db700`** (antes `d97389b7`, copia en `~/.cache/p3/contexto_sistema.d97389b7.md`); `herramientas/tests` 12 OK:

| Antes | Ahora |
|---|---|
| el target puede tener de 1 a 3 según el tráfico de usuarios | el target puede tener de 1 a 3, fijadas a mano: no hay autoescalado |
| cuando el mismo servicio se podría dar por al menos un 30 % menos | cuando el mismo servicio se podría dar, con cualquier cambio en la aplicación o en dónde corre, por al menos un 30 % menos |

- **Los 10 runs válidos de s53–s57 del 15-12 son del prompt `d97389b7`:** no se mezclan con los siguientes.

**Campañas pendientes (las lanza el autor):** 3 runs de s53–s57, s43–s49 y s51, y s50 la última (42 runs, ~9 h). s52 no hay que repetirla.

**Cambios en el testbed que exige la fase A:**

- Target con modos de fallo que se activan a voluntad: caída al arrancar, errores, fallo gris, fuga de memoria, bucle de CPU, bloqueo de workers, escritura descontrolada en disco.
- Target con E/S de disco por petición, parametrizable.
- Versiones sana y defectuosa registradas con hash.
- Client con demanda controlable, reintentos configurables y un punto de control de entrada (para `LIMIT_INGRESS`).
- Segundo client.
- Batch configurable en CPU, RAM, E/S de disco y tráfico entre sitios, con nombres realistas.
- TLS entre client y target (avería 33: pasarela propia, desplegada el 10-12-2026; 1.2.0 desde el mismo día).
- Servicio externo simple, fuera del ámbito del orquestador (averías 40 y 41: registro de fuentes en management, 10-12-2026).
- Volumen propio de la aplicación. **Nunca el disco que aloja Prometheus.**
- Señal de energía: **decidida e instalada el 15-12-2026** (tarifa declarada por sitio × potencia estimada a partir de la CPU; §4 y «Averías 53–57»).

---

## 8. Acciones

Hoja **Acciones** del Excel. **Lista cerrada de 13 acciones**, que sigue siendo **provisional** hasta el paso 3:

`NO_ACTION`, `WAIT_NATIVE`, `REQUEST_OBSERVATION`, `ABSTAIN`, `ALERT_ONLY`, `RESTART_WORKLOAD`, `SET_POD_LIMITS`, `SCALE_REPLICAS`, `MOVE_WORKLOAD`, `ROLLBACK_PLACEMENT`, `ROLLBACK_RELEASE`, `LIMIT_INGRESS`, `ISOLATE_WORKLOAD`.

- **Acciones aprobadas el 30-11:** `ROLLBACK_RELEASE` y `LIMIT_INGRESS`.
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

- Comprobación previa de salud de los nodos: CPU, swap, QoS de base. **Swap usado: 1200 MB desde el 08-12-2026** (opción C del autor; en P0, 900): el residuo frío de las averías de RAM no indica sufrimiento; el swap-in y el swap-out siguen con 200 páginas/s (`motor/salud.py`).
- **Los 4 clusters arriba** (decidido el 04-12-2026, obligatorio). El 04-12-2026 el host de cloud cayó a las 13:20 y el portón, que solo miraba el cluster del escenario, no lo vio: dos campañas enteras corrieron con una avería real que nadie había inyectado. Arriba = Prometheus lee todos sus scrapes y su nodo está Ready:
  - edge, fog y cloud: node-exporter, kube-state-metrics y kubelet-cadvisor;
  - management: apiserver, kubelet, node-exporter, kube-state-metrics y cloudprober (Kepler no cuenta);
  - se comprueba en el portón de antes y de después de cada run, y **durante el run** antes de cada pregunta y tras la última. Durante el run, «caído» = un minuto entero sin ninguna lectura buena de algún scrape;
  - **un cluster que cae durante la línea base aborta el run; uno que cae a mitad de run lo anula** (INVALIDO): no se hacen más preguntas y la avería se retira como siempre;
  - **hueco de métricas tolerado por la avería (decidido por el autor el 07-12-2026, «Apruebo todo si»).** Motivo medido: en s12 run_001 (07-12), la propia avería dejó a fog 75 s sin scrapes de cAdvisor (18:13:00–18:14:15) y anuló el run. Un escenario puede declarar `HUECO_METRICAS_TOLERADO_S = {cluster: s}`; 12, 13 y 14 declaran `{"fog": 180}`.
    - Para ese cluster, «caído» pasa a ser 180 s sin ninguna lectura buena de algún scrape. Un hueco de más de 1 min y menos de 180 s no anula el run: se registra en el diario y en la evidencia (`tolerados`, `huecos_tolerados`).
    - Solo en las comprobaciones de después de inyectar (t030, t120, t300 y cierre) y solo en runs con avería. La comprobación de la línea base, los demás clusters y los runs sin avería siguen con 1 min.
    - **Limitación conocida:** la ventana de la comprobación de t030 empieza en la de la línea base, antes de la pregunta «base». Un hueco de 1–3 min en fog justo antes de inyectar también se toleraría. Lo veo improbable (inferencia): la línea base acaba de exigir fog sano.
    - Pruebas sin testbed: `HuecoTolerado` (`motor/tests/test_motor.py`) y `HuecoToleradoPruebas` (`motor/tests/test_salud_grabador.py`).
  - **scrapes cortados por la avería (decidido por el autor el 10-12-2026, averías 50–52).** En 50 y 51 la avería ES el cluster fog caído y en 52 corta a propósito node-exporter y kube-state-metrics de fog durante todo el run: ningún hueco tolerado finito sirve. La avería declara `SCRAPES_CORTADOS = {cluster: "todos" | (jobs…)}`.
    - Tras la inyección, esos scrapes no se comprueban; el resto sí (en 52, cAdvisor de fog; en todas, edge, cloud y management). Un cluster sin ningún scrape que exigir sale de la comprobación. Queda en la evidencia (`cortados`) y en el diario.
    - En esas averías el motor hace una comprobación más **justo antes de inyectar**, sin cortar nada, para que la pregunta «base» se vigile entera. Si ahí hay un cluster caído, el run sale INVALIDO sin inyectar.
    - Un nombre de cluster o de job mal escrito lanza `ValueError` (`salud.validar_cortados`).
    - Pruebas sin testbed: `ScrapesCortados` (`test_motor.py`) y `ScrapesCortadosPruebas` (`test_salud_grabador.py`).
  - **management durante el run (opción A, decidida el 04-12-2026):** en el portón de antes y de después se exigen sus 5 jobs; durante el run, solo node-exporter, kube-state-metrics y cloudprober. Motivo medido en la campaña s2 del 04-12-2026: management tiene 6 CPU y está al 72–84 % en reposo (casi todo tiempo de kernel; media de 10 días 67–74 %); la carga de s2 lo lleva al 96–98 % (load1 30–38) y la lectura del apiserver pasa de ~1 s a 5–10 s y cae en up=0. Los 29 fallos de apiserver y kubelet de esa tarde cayeron todos con s2 activa; los otros 3 jobs, ninguno. Con los 5 jobs, run_003 de s2 se anuló sin que management estuviera caído.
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
| `revert()` | Retira la avería (y su condición previa, si la tiene). Idempotente: sirve de higiene |
| `verificar_retirada()` | Comprueba que se ha retirado |
| Tiempo máximo de seguridad | Corte de emergencia |
| Parámetros | Intensidad y, en las transitorias, duración |
| `PERSISTENCIA` | **Contrato de persistencia** (04-12-2026): `hasta_retirada` (por defecto) = activa en todos los instantes; `transitoria` = activa hasta `duracion_s(params)` y **retirada sola** después (a ±5 s del fin no se juzga, ni durante lo que tardó `inject()`: la avería arranca dentro de esa llamada, ~7 s medidos en s3, y los instantes se cuentan desde que vuelve; queda en `averia.json` como `duracion_inject_s`). Si en un instante no está en el estado de su contrato, el run es INVALIDO. **Margen propio** (10-12-2026, avería 51): una transitoria cuya duración no se controla declara `MARGEN_TRANSITORIA_S` y cuenta el mayor de los dos márgenes |
| `HUECO_METRICAS_TOLERADO_S`, `SCRAPES_CORTADOS` | Opcionales: hueco de métricas que la avería provoca en su cluster (07-12-2026) y scrapes que corta a propósito (10-12-2026); ver «Los 4 clusters arriba» arriba |
| `preparar(params)` | **Condición previa** opcional (04-12-2026): el motor la llama tras la higiene y **antes del inicio de la guardia**, así que es contexto y la pregunta «base» ya la ve. Si el run se aborta antes de inyectar, se deshace con `revert()` y se verifica |

**Un adaptador por herramienta.** Lanza la herramienta en un instante con la pregunta neutra, el tiempo máximo, solo lectura y aislamiento, y devuelve la respuesta con el formato común.

**Qué se guarda por run:**

Estructura aprobada el 02-12-2026 (escenario → run → herramienta). `campaigns/` está en `.gitignore`.

```text
campaigns/
  s2/
    resumen.csv                 1 fila por run × herramienta × instante
    diario.log                  todas las campañas del escenario, una tras otra
    run_001/                    numeración seguida aunque se lance otra campaña
      run.json                  lanzamiento, salud antes y después, hora real de cada instante, estado
      averia/                   LA VERDAD; fuera del alcance de las herramientas
        averia.json             ID, parámetros, hora de inyección, ¿activa? en cada instante, retirada
        generador_stats.jsonl   (s2) carga real aplicada, segundo a segundo
      xk/                       X_k cada 10 s, común a todas las herramientas
      claude_code/              una carpeta por herramienta
        herramienta.json        versión, modelo, opciones, huella de prompt y esquema
        contexto_sistema.md     copia exacta del prompt usado
        base/ t030/ t120/ t300/
          respuesta.json        propuesta según contracts/free-response.schema.json (null si no entregó)
          transcripcion.jsonl   trayectoria completa: cada comando, su salida y su texto
          meta.json             estado, duración, tokens, cuota usada, nº de comandos y denegados,
                                validación, X_k más cercano
```

Estados de cada pregunta: `COMPLETADA`, `TIMEOUT`, `FORMATO_INVALIDO`, `ERROR`. La transcripción de cada instante es el tramo de la sesión del run que corresponde a esa pregunta.

En el modo libre no hace falta intercalar herramientas, porque todas están en el mismo run.

---

## 10. Dónde corre cada cosa

- **Todo el proyecto se trabaja en management**, en la carpeta `p3-benchmark` (clon de este repositorio de GitHub), como en P0.
- **Motor, inyectores y grabación de X_k:** management. Tienen escritura en los clusters y SSH a los nodos.
- **Hay dos Claude Code distintos en management:**
  1. **El que implementa**, es decir, esta sesión. Tiene acceso a todo.
  2. **El que se evalúa como herramienta.** Debe ejecutarse con otro usuario o en un contenedor, con un kubeconfig de **solo lectura** (en la práctica es de administrador y limita la lista de comandos; el autor decidió el 15-12-2026 dejarlo así, §6.2) y acceso de lectura a Prometheus, **sin poder leer** este repositorio, los datos de la avería ni los logs de la campaña. Se lanza en modo no interactivo (`claude -p`): un único proceso por run que mantiene la sesión abierta (~7 min) y recibe una pregunta en cada instante. Aislamiento decidido el 02-12-2026: lista de comandos de lectura + prompt (sin validador), carpeta vacía fuera del repo, sin conectores ni skills. **El aislamiento se monta desde el principio.**
- **Más adelante:** una VM aparte para los agentes (Claude Code, Codex, K8sGPT, HolmesGPT, KubeIntellect), para no cargar management ni compartir ficheros con el motor. Kubernaut y Komodor corren dentro de los clusters, en solo lectura. Las reglas de P1 corren junto al motor.

---

## 11. Pendiente

| # | Qué | Estado |
|---|---|---|
| 1 | Repeticiones por avería | **Por decidir:** 30 (como P0 y P1) o 10, ampliando hasta 30 donde las herramientas discrepen. Con 30, el modo libre son ~350 h de testbed; con 10, ~116 h |
| 2 | Detalle de los 58 módulos de avería: mecanismo, intensidad, duración, cómo se verifica que está activa y cómo se retira | **Por decidir quién lo propone** |
| 3 | Pregunta neutra (texto exacto) | **Decidida** (02-12-2026): `herramientas/prompts/` |
| 4 | Tiempo máximo y máximo de consultas | **Decidido** (04-12-2026): sin corte de tiempo, con una red de seguridad de 300 s por pregunta; instantes «no antes de»; sin máximo de consultas |
| 5 | Modelo de cada herramienta: el suyo o el mismo para todas | **Claude Code y Codex, el suyo** (15-12-2026: Opus 5.5 y GPT-6.2 Sol, los dos en `high`). Las demás, por decidir |
| 6 | Acceso a Komodor | Por decidir |
| 7 | Límites de uso de las suscripciones de Claude Code y Codex frente al volumen de llamadas | **Por medir en Codex:** una campaña hace ~93 preguntas cada 5 h; Plus da 17–180 con GPT-6.2 Sol y 18–150 con GPT-6.3 Astra y Pro no tiene ahora límite de 5 h (documentación del 15-12-2026). La cuenta es `team`; un run sin avería con Astra gastó ~7 puntos de la ventana de 5 h; con Sol, por medir en el piloto (§6.2, «Codex») |
| 8 | Criterio de «solucionado», QoS mínima y prioridades (para el modo controlado) | Más adelante |
| 9 | Congelaciones de la VM de fog, más frecuentes y largas con la demanda de s2/s3/s4 (§7.1) | **Decidido** (04-12-2026): se dejan. No son parte del proyecto: no se investiga la causa ni se toca el testbed. Siguen registradas en los datos de cada run |
| 10 | Métricas de los clients 0.2.x (`http_client_*`, job `http-workload-client`) en el X_k del colector | **Por decidir** (06-12-2026): hoy están en Prometheus y las herramientas pueden consultarlas, pero `colector/metrics.yaml` no las recoge. Añadirlas cambia el contrato de observación |
| 11 | Retraso de las preguntas por `verificar_activa()` antes de cada instante | **Por decidir** (06-12-2026): medido sin herramientas, s4 15–18 s, s5 20–36 s y s8 ~20 s; el resto ≤ 12 s. Queda en `retraso_s` de `run.json` |
| 12 | Comprobar en la pregunta «base» que la avería no está activa | **Por decidir** (07-12-2026): hoy el motor marca `averia_activa=False` en la base sin llamar a `verificar_activa()`. Si una condición previa enciende la avería sola (s8) entre el portón y el final de la pregunta «base», el run saldría COMPLETADO con la base contaminada |

**Siguiente paso recomendado:** un **piloto pequeño** (3 o 4 averías de tipos distintos, 2 o 3 repeticiones, solo con Claude Code). Sirve para comprobar que el motor inyecta, que la herramienta responde en los instantes, que se guarda todo y que el testbed vuelve a estar sano. Después se lanzan las campañas completas.
