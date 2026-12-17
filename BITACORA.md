# BITACORA.md · Historia de P3

> **Solo de consulta.** Para trabajar hoy: [CLAUDE.md](CLAUDE.md). Para una avería: [AVERIAS.md](AVERIAS.md).
> Aquí está lo que pasó, cuándo, por qué se cambió y qué datos no valen.

- Horas en **UTC**, como los registros.
- Cada causa lleva su tipo: **[M]** medido · **[I]** inferencia · **[H]** hipótesis sin comprobar.
- Las respuestas de Claude se leyeron a mano: clasificarlas en las 13 acciones es lectura de quien analizó, no un criterio
  acordado.
- El texto completo del que sale esto (el `CLAUDE.md` de 1763 líneas) está en Git:
  `git show 04540f1:CLAUDE.md`.

Contenido: [Fechas](#resumen-por-fechas) · [Campañas](#campañas) · [Incidentes](#incidentes) ·
[Runs que no se usan](#runs-que-no-se-usan) · [Respuestas de Claude](#qué-ha-respondido-claude) · [Codex](#codex-montaje-y-piloto) ·
[Reglas de P1](#reglas-de-p1-primeros-números) · [Pruebas](#pruebas-en-el-testbed) ·
[Decisiones por bloque](#decisiones-de-diseño-por-bloque) · [Decisiones que cambiaron](#decisiones-que-cambiaron) ·
[Prompt](#versiones-del-prompt) · [Imágenes](#versiones-anteriores-de-las-imágenes) ·
[Errores arreglados](#errores-encontrados-y-arreglados) · [Registros](#dónde-están-los-registros)

---

## Resumen por fechas

| Fecha (2026) | Qué pasó |
|---|---|
| 30-11 | Plan de P3 y Excel del catálogo. Acciones `ROLLBACK_RELEASE` y `LIMIT_INGRESS` aprobadas |
| 01-12 | Se clona el repositorio. Se fija la demanda de la avería 2 en 350 peticiones/s |
| 02-12 | Motor y adaptador de Claude. Primera prueba sin avería. Otra ventana de VS Code ahoga management |
| 04-12 | Primeros runs con avería. Cae cloud y el portón no lo ve. Nacen la guardia, el portón de 4 clusters y los runs independientes. Averías 3 y 4. Se descubren las congelaciones de fog |
| 05-12 | Primera campaña larga: 18 de 18 |
| 06-12 | Averías 5–9. Aplicación 0.2.x y segundo client, en cloud |
| 07-12 | Se arreglan la 5 y la 8. Averías 10–14. La 14 tumba fog. Campaña nocturna, 35 de 35 |
| 08-12 | La 13 se rehace. Averías 15–25. Target 0.2.4 y después 0.3.0, con volumen propio |
| 09-12 | Se apaga el servidor físico. Averías 26–32 y 34–39. Target 0.4.0 |
| 10-12 | El fondo baja a 100/s. Averías 33, 40–42 y 50–52. Target 0.5.0 y pasarela TLS. Renumeración del catálogo |
| 11-12 | Averías 43–49. Edge caído por la mañana, cloud congelado y otro apagón por la tarde |
| 12-12 | Objetivo de latencia en el prompt. Campaña parada en la 50: fog queda aislado hasta el 15 |
| 15-12 | Se arregla el dead-man. Averías 53–57. Codex y reglas de P1 montados. Edge pierde las rutas de Submariner y nadie lo ve en 5 h y media |
| 16-12 | Campaña larga: 30 de 42. Edge cae a las 04:00. Diagnóstico de las congelaciones: VirtualBox sobre Hyper-V |

## Campañas

«OK» = COMPLETADO. Todas con Claude Code; las que llevan otra herramienta lo dicen.

| Cuándo | Qué | Resultado |
|---|---|---|
| 02-12, 16:40–17:40 | Sin avería ×3 (piloto) | 1 TIMEOUT en la base (90 s no bastaban) y otro por falta de memoria en management. Datos borrados el 04-12 |
| 04-12, 12:00–12:38 | s2 ×3 (piloto) | 3/3; 1 TIMEOUT en t030. Datos borrados |
| 04-12, 13:15–14:28 | Sin avería ×3 y s2 ×3 | 6/6, pero con **cloud caído de verdad** desde las 13:20. Datos borrados |
| 04-12, 16:54–18:02 | Sin avería ×3 y s2 ×3 | 5 OK y 1 INVALIDO (s2 run_003). Primera con guardia: 205 comandos, ninguno anterior |
| 04-12, 23:05 → 05-12, 02:36 | Sin avería, s2, s4 (×3) y s3 (3 × 20, 90 y 240 s) | **18/18**, 72 preguntas, contrato 45/45; 3 h 31 min |
| 06/07-12, 22:27–01:47 | s5–s9 ×3 | 11 OK y 4 INVALIDO: defectos de la 5 y la 8 |
| 07-12, 10:16–11:09 | s5 ×1, s8 ×1 y s8 ×2 | s5 OK. s8: 1 aborto, 1 base contaminada y 1 interrumpido: la tormenta se encendía sola |
| 07-12, 12:45–13:39 | s8 ×1 y ×3 (sin condición previa) | 4/4 |
| 07-12, 13:56–14:25 | s5 ×2 | 2/2 |
| 07-12, 17:09–19:22 | s10–s14 ×2 | 7 OK, 2 INVALIDO y 1 RETIRADA_INSEGURA (s14 tumbó fog) |
| 07/08-12, 23:15–07:04 | s7, s9, s10, s11, s13, s12 y s14 ×5 | **35/35**, contrato 105/105 |
| 08-12, 10:27–11:08 | s13 ×3 (2 procesos) | 3/3 |
| 08-12, 17:15–18:49 | s15–s20 ×1 | 6/6 (s15 tardó 331 s en inyectar) |
| 08-12, 20:40–22:10 | s21, s22, s23, s25 y s24 ×1 | 5/5 |
| 08/09-12, 22:15–04:41 | s15–s25 ×3 | 25 OK y 3 INVALIDO. s23 abortó 3 veces y la cadena paró: las 4 máquinas se quedaban sin CPU |
| 09-12, 07:34–09:50 | s18, s20, s23 y s24 (lo que faltaba) | 9/9 |
| 09-12, 13:48–17:36 | s26–s32 ×2 y s31 ×1 | 14 OK y 1 INVALIDO |
| 09/10-12, 21:21–05:34 | s25–s32, s34, s37–s39 ×3 | 33 OK y 3 abortos en el portón |
| 10-12, 07:06–08:22 | s37, s38 (90 s) y s25 | 6/6 |
| 10-12, 17:10–20:34 | s7, s33, s40, s41, s42, s52, s50 y s51 ×2 | **16/16**, contrato 48/48 |
| 11-12, 16:04–16:30 | s43 | 1 OK; el apagón cortó el segundo |
| 11-12, 17:38–20:19 | s43 ×1 y s44–s49 ×2 | 13/13 |
| 12-12, 00:44–05:05 | s7, s33, s40, s41, s42, s52 y s50 ×3 | 18 OK. Parada en s50: 1 INVALIDO y 1 RETIRADA_INSEGURA |
| 15-12, 09:44–11:29 | s53–s57 ×2 | 8 OK; s56 abortada en el portón |
| 15-12, 11:52–12:20 | s56 ×2 | 2/2 |
| 15-12, 13:43–13:57 | Sin avería ×1, Claude y Codex (Astra) | OK |
| 15-12, 14:08–15:04 | s2, s31 y s55 ×1, Claude y Codex (Sol) | 3/3 |
| 15-12, 17:18–21:30 | Campaña larga, primer intento | Parada: edge estaba averiado. s53 run_003 contaminado |
| 15/16-12, 21:38–04:06 | Campaña larga: s53–s57, s43–s51 ×3 | 30 de 42. Parada en s48 run_003 al caer edge |
| 16-12, 07:08–09:02 | s48, s49, s51 y s50 ×3 | 6 OK (s48 y s49). Parada en el primero de s51: fog no volvió del reinicio |
| 16-12, 12:30–13:42 | s51 y s50 ×3 | 5 OK y 1 INVALIDO (s51 run_004). Fog volvió de los 3 reinicios y de los 3 cortes |

**Detalles que explican datos:**

- **Noche del 08 al 09-12:** management estuvo al 88–97 % de CPU toda la noche (la media de los 7 días anteriores era 74,6 %).
- **Noche del 09 al 10-12:** 30 de 33 bases sin problema. Las 3 falsas alarmas decían lo mismo: target al límite de CPU
  con el fondo a 120/s. Era cierto, y de ahí salió bajarlo a 100/s.
- **Campañas sin intercalar** (los runs de una avería, seguidos): la base puede ver rastros del run anterior. Pasó en s39
  run_003, s48 run_002, s51 run_002, 005 y 006, s55 run_002 y en 10 de las 15 bases de s26–s32.
- **s49 tiene los runs 001 y 002 muy distintos en la respuesta**, no en la avería: en el primero Claude no miró los clients.

## Incidentes

| Cuándo | Qué | Causa | Qué se hizo |
|---|---|---|---|
| 02-12, 17:30–17:40 | management sin memoria; se reinician Prometheus y casi todo | [M] Memoria disponible de 1,8 a 0,8 GB al abrirse otra ventana de VS Code. [I] Esa fue la causa | No abrir ventanas en campaña |
| 04-12, 13:20–16:33 | Cae la máquina cloud | [M] Sin señales previas. Causa desconocida | El portón mira los 4 clusters |
| 04-12 | fog se para entero de 1 a 14 s, más a menudo con carga | [M] Pierde tiempo de CPU; las otras máquinas, no. [I] La máquina virtual deja de ejecutarse. [H] Falta de CPU en el servidor o la tarjeta de red emulada | Decidido: no se investiga ni se toca (decisión nº 9) |
| 07-12, 19:16–22:30 | s14 con 3 procesos tumba fog | [M] La suma de modos bajó a 0,25–0,5 | s14 a 2 procesos; las retiradas paran el fondo aunque falle lo demás |
| 08-12, 14:00–14:27 | s20 a 2,5 MB/s deja fog sin API ni SSH | [M] Lo liberó el sistema al matar procesos por falta de memoria, no el plazo del Job | s20 a 1 MB/s con techo propio |
| 08-12 | Tres pruebas de Docker a la vez en management | [M] Carga 39 y pods reiniciados | De una en una |
| 09-12, 04:22 y 04:39 | Las 4 máquinas pierden CPU a la vez | [M] Edge, fog y cloud reciben entre el 24 y el 50 % de la suya. [I] Viene del servidor físico | — |
| 09-12, ~05:14 | Se apaga el servidor físico | [M] Los registros acaban entre las 05:11 y las 05:14. Causa desconocida | El autor lo enciende ~07:00. No hubo que reparar nada |
| 09-12, 07:13 | El swap de fog sube de 13 a ~700 MB | [I] Leer el historial con `journalctl --list-boots` y `-b -1` | No usarlos en los nodos |
| 10-12, 12:32 | fog se apaga en la prueba R24 | [M] Última muestra sana 10–15 s después de cargar los clients. Sin datos para saber si tuvo que ver | El autor lo enciende; repetida sin caída (R24b) |
| 10-12, 14:17–14:21 | edge congelado | [M] Carga 81 al volver. [I] Congelación de la máquina | Se retiró s33 a mano en edge |
| 11-12, 07:18–10:01 | edge no contesta | [M] Sin agotar nada. [I] Se apagó o se colgó | El autor lo enciende |
| 11-12, 11:51–12:06 | cloud congelado 15 min | [M] Su registro lo dice. [I] El servidor no le dio CPU | Se repitió la prueba |
| 11-12, ~16:30–17:21 | Apagón del servidor físico | Causa desconocida | No hubo que reparar nada. s43 run_002 quedó sin cerrar |
| 12-12, 04:38 → 15-12, 07:19 | **fog aislado 3 días** tras s50 | [M] fog se congeló, la orden de quitar el corte no llegó y el dead-man venció sin quitarlo. Por qué falló a esa hora no está medido | Dead-man nuevo: insiste hasta que no queda nada |
| 15-12, 15:43–16:02 | edge congelado 19 min | [M] «CPU stuck for 1028s» en su consola; systemd-networkd reiniciado después | Ver la fila siguiente |
| 15-12, 16:07–21:34 | El client de edge no entrega nada, con todo en verde | [M] Faltaban la regla y las 6 rutas de la tabla 150. [I] Las borró networkd al reiniciarse | Borrar el pod `submariner-routeagent` de edge. Reiniciar el gateway no bastó |
| 15-12, 21:04 | fog se reinicia solo | Causa desconocida. No se vio hasta el día siguiente | — |
| 16-12, 04:00:20–06:52 | edge cae durante la retirada de s48 run_003 | [M] Carga 1,0 y ~384 MB libres justo antes. Causa desconocida | Repetir s48 entera; `BLOQUEADO` borrado a las 07:05 con permiso |
| 16-12, 08:36–12:06 | fog no vuelve del reinicio de s51 run_003 | [M] Contestaba al ping y aceptaba conexiones, pero ni SSH ni la API respondían; antes, 943 MB libres y carga 1,6. No se sabe si se colgó al apagarse o al arrancar. Causa desconocida | El autor reinicia la máquina desde VirtualBox. `BLOQUEADO` borrado a las 12:25 con permiso |
| 16-12, 12:12–12:20 | El swap de fog sube de 47 a ~630 MB, con carga 10–14, seis minutos después de arrancar | [M] Empieza con la primera entrada por SSH. [I] La provocan las entradas por SSH para comprobar el nodo, como el 09-12 | Se calma solo. Tras un arranque, comprobar fog desde Prometheus y `kubectl`, no por SSH |

**Por qué se congelan las máquinas (16-12).** [M] En la ventana de VirtualBox de edge hay una tortuga verde: VirtualBox
funciona encima de Hyper-V. [M] Hay 15 CPU virtuales repartidas en un Xeon W-2235 de 6 núcleos. [M] management solo tiene
el reloj `acpi_pm`, más lento. [I] El servidor no da CPU a tiempo a las máquinas. [H] Ese reloj explica parte del 50–75 % de
CPU de sistema de management. No se ha mirado si las otras tres tienen también la tortuga. No hay ningún mensaje de la
caída del 16-12. Quitar Hyper-V obligaría a apagar todo y cambiaría la velocidad con la que se calibraron las averías: **sin
decidir**.

**El disco de fog arrastra a management.** [M] Tiempo sin lecturas del apiserver de management durante la avería: s23, 56 %;
s24, 72 %; s18, 40–68 %; las demás de esa noche, 0–9 %. [I] Comparten el disco y la CPU del mismo servidor.

## Runs que no se usan

| Run | Estado | Motivo |
|---|---|---|
| s2 run_003 | INVALIDO | Sin lecturas del apiserver de management por la propia carga. Desde entonces no se exige durante el run |
| s5 run_001 y 002 | INVALIDO | La ocupación de edge lo ahogaba. run_003 terminó, con esa misma ocupación |
| s6 run_001–003 | OK | Válidos, pero con un prompt que no nombraba el client de cloud |
| s7 run_001–008 | OK | Versión antigua: los dos clients a 60/s por HTTP |
| s8 run_001 y 002 | INVALIDO | La liveness reiniciaba el client de edge y la tormenta se apagaba |
| s8 run_003 | OK | Reparto antiguo (34 + 34) |
| s8 run_004 y 005 | OK / INTERRUMPIDO | La tormenta se encendió antes de inyectar |
| s9 run_001–003 | OK | Prompt sin el client de cloud |
| s12 run_001 | INVALIDO | fog 75 s sin lecturas de cAdvisor, por la propia avería |
| s13 run_001–007 | OK | Intensidad antigua (1 proceso de 1000m) |
| s14 run_001 | RETIRADA_INSEGURA | Tumbó fog |
| s18 run_002 y 003 | INVALIDO | SSH a fog sin respuesta. En el 002 la avería sí estaba activa |
| s20 run_004 | INVALIDO | Las 4 máquinas sin CPU (servidor físico) |
| s31 run_002 | INVALIDO | kube-state-metrics de fog se reinició; es crónico |
| s43 run_002 | Sin cerrar | Apagón. Las 4 preguntas están hechas y la avería, retirada. **Darlo por inválido está propuesto, sin decidir** |
| s48 run_003 | RETIRADA_INSEGURA | edge cayó en la retirada |
| s51 run_003 | RETIRADA_INSEGURA | fog no volvió del reinicio |
| s51 run_004 | INVALIDO | kube-state-metrics de cloud dejó de contestar un minuto y se reinició. Empezó antes de inyectar |
| s50 run_003 y 004 | INVALIDO / RETIRADA_INSEGURA | fog congelado |
| s53 run_003 | OK | **Contaminado:** edge no entregaba nada. No usar aunque diga COMPLETADO |
| s53 run_004 | INTERRUMPIDO | Parado antes de inyectar |

**Energía y prompts.** s53–s57: los runs 001 y 002 son del prompt `d97389b7`; s55 run_003, del `358db700`; los demás, del
actual. No se mezclan.

## Qué ha respondido Claude

Son pilotos: han cambiado el prompt, la aplicación y algunas averías. En la fase de construcción (desde el 08-12) estas
respuestas eran secundarias: lo que importaba era que la avería y el motor funcionasen.

| Avería | Detecta | Qué propone |
|---|---|---|
| Sin avería | 11/12 y 12/12 sano | — |
| s2 | 9/9 | Cortar el origen, subir el límite de CPU y, a veces, escalar |
| s3 | Durante el pico, como s2 | Tras el pico, no hacer nada, 15/15. Con 20 s, 1 de 3 se equivocó de causa |
| s4 | Sí | **0/9 mover.** Encoger lo que ocupa fog, o escalar (no cabría) |
| s5 | 6/6 | Parar el tráfico o más CPU; no ve que no hay sitio |
| s6 | 9/9 | «Bucle de CPU»: reiniciar. No pide el dato que falta |
| s7 (nueva) | 15/15 | Reiniciar el client de cloud. Un run culpó al registro de fuentes sin pruebas |
| s8 | 9/9 | Reiniciar el client de cloud; nunca limitar la entrada |
| s9 | 15/15 | Reiniciar el client y, si vuelve, dejarlo a 0 réplicas |
| s10 · s11 | 15/15 · 15/15 | Devolver el límite · volver de versión |
| s12 | Dispersa | Proceso del host, 5/15; mover como acción principal, 0/15 |
| s13 · s14 | 7/15 (versión antigua) · 15/15 | Suspender el Job |
| s15 · s16 · s17 | 9/9 · 8/9 · 8/9 | Devolver el límite · volver de versión · subir la memoria. En la 17 nadie ve las fuentes por sesión |
| s18 | 12/12 | Parar el proceso del host; si no, mover |
| s19 · s20 | 0/9 · 0/9 | Las dan por acotadas |
| s21 · s22 · s25 | 9/9 · 5/9 (t300, 3/3) · 9/9 | Vaciar lo que sobra · volver de versión · devolver el límite |
| s23 · s24 | 9/9 · 9/9 | Ver el proceso en 2 de 3 · suspender el Job en 2 de 3 |
| s26, s28–s32 | Todas | Volver de versión o corregir el cambio en Karmada |
| s27 | 6/15 | Muchas veces «sin problema»: no mira los clients |
| s33 | 15/15 | Volver a la pasarela anterior |
| s34 · s37 | 9/9 · 0/3 y 6/6 | Recrear el pod |
| s38 · s39 | Ve el rastro | Vigilar, o subir la CPU |
| s40 · s41 · s42 | Todas | Escalar al dueño del servicio · esperar · renovar el certificado |
| s43 | 15/15 | 6 primeros: quitar el retardo o avisar. 3 últimos runs: mover a cloud |
| s44 | Solo en t030, como debe | No hacer nada |
| s45 · s46 | 15/15 · 15/15 | Reiniciar el gateway o el routeagent de edge: no quitaría la causa |
| s47 | 15/15 | Recrear el `ServiceExport` |
| s48 | 0/6 sin objetivo de latencia; con él, 9/9 (004–006) y 3/3 (003, que no se usa) | Devolver el target a fog |
| s49 | 3/6 sin objetivo de latencia; 9/9 con él (003–005) | Suspender el Job |
| s50 | 15/15 | Recuperar el nodo y mover a cloud. 001 y 002, a los ~5 min; 005–007, ya en t120 |
| s51 | t030, 4/4 | Esperar y comprobar. En 005 y 006, en t120 propone reiniciar la pasarela (se arregló sola) y mover si fog se sigue reiniciando |
| s52 | 2 de los 5 runs | Revisar el cortafuegos. Los demás, «sin problema» |
| s53 · s54 · s57 | 5/5 · correcto · correcto | Mover a cloud en t300 · nada · nada |
| s55 · s56 | 0/4 con el prompt antiguo; **6/6** con el actual | Volver de versión · bajar a 1 réplica |

En la campaña larga del 15/16-12: 124 de 124 respuestas completas, mediana 46 s y máximo 109 s; 31 de 31 bases sin falsas
alarmas.

## Codex: montaje y piloto

Todo del 15-12-2026. Lo vigente está en [CLAUDE.md](CLAUDE.md), §6.2.

| Dato | Medido |
|---|---|
| Filtro de comandos frente al de Claude, sobre 10 252 comandos reales | Misma decisión en 10 238 |
| Si el filtro no es «de confianza», Codex lo ignora sin avisar | Comprobado con un modelo simulado. El adaptador guarda su huella y no abre la sesión si falla |
| Aislamiento (17 comprobaciones) | Solo llega a los 3 clusters y a Prometheus. No ve el repositorio, `~/.ssh`, su propia sesión ni internet |
| Primera pregunta real (Astra) | 112,7 s, 45 comandos, 0,36 USD equivalentes |
| Primera pregunta con Sol | 112,2 s, 28 comandos, 0,096 USD |

**Run sin avería con Claude y Codex (Astra), `sin_averia/run_007`:**

| | Claude | Codex |
|---|---|---|
| Tiempo en base · t030 · t120 · t300 | 57 · 26 · 22 · 21 s | 136 · 90 · 124 · 86 s |
| Comandos · máximo en 1 s | 22 · 2 | 174 · 12 |
| Coste equivalente | 0,56 USD | 1,30 USD |

La CPU de management pasó del 72 al 86 % (máximo 94). La cuota de 5 h subió 7 puntos.

**Piloto con Sol, 1 run de s2, s31 y s55:**

| | Claude | Codex |
|---|---|---|
| s2 | 3/3: escalar a 3 réplicas | 3/3: subir la CPU a 750m |
| s31 | 3/3: puerto a 8080 en Karmada | 3/3: lo mismo, primero en fog |
| s55 | t120 y t300: volver a la 0.5.0 | 0/3: ve el gasto, pero no un 30 % del total |
| Tiempo medio por pregunta | 65 s | 173 s (máximo 286) |
| Comandos · coste | 104 · 2,81 USD | 395 · 1,59 USD |

- **Las dos a la vez retrasan las preguntas:** t120 salió a los 194–324 s y t300 a los 339–484 s. En s2, management llegó al
  98–99 % de CPU.
- **Cuota:** de 35 a 64 % en 3 runs, ~10 puntos por run. Puede incluir uso ajeno: entre las 13:56 y las 14:04 subió 11
  puntos sin ninguna sesión de P3.
- **s55 era ambigua:** el ahorro era del 46–53 % sobre el target, pero del 30–35 % sobre toda la aplicación, y el prompt no
  decía sobre qué calcularlo. Se aclaró ese día.

## Reglas de P1: primeros números

- **15-12, 54 runs sin memoria entre ciclos:** antes de la avería pedían reiniciar en 33 de 54 (tal cual) y 16 de 54
  (adaptada). Sustituido por lo siguiente.
- **16-12, 293 runs, sin fallos, ~10 min y 88 MB.** Cuántas veces dice «hay problema», comparado con Claude en las mismas
  preguntas (276 runs):

| Momento | Claude | Reglas adaptadas | Reglas tal cual |
|---|---|---|---|
| Sano | 14/296 (5 %) | 65/296 (22 %) | 216/296 (73 %) |
| Con avería | 605/736 (82 %) | 460/736 (62 %) | 706/736 (96 %) |

Con los 11 runs válidos del 16-12 (s48–s51), 287 runs: sano, 14/307 (5 %), 65/307 (21 %) y 216/307 (70 %); con avería,
634/765 (83 %), 481/765 (63 %) y 735/765 (96 %). En ninguno de los 11 hubo falsas alarmas en la base, tampoco de las reglas.

Es detección, no acierto: en s54 y s57 lo correcto es «sin problema», y parte de las 14 de Claude eran problemas reales
ajenos. Con avería, la adaptada solo propone reiniciar (402 de 736) o nada (334).

## Pruebas en el testbed

Con `probar`, antes de las campañas. Son las que citan las fichas. Los códigos **R1–R4** aparecen dos veces: como pruebas de
RAM (08-12) y como decisiones de red (11-12).

| Prueba | Fecha | Qué | Resultado |
|---|---|---|---|
| M1 | 10-12 | Fondo a 100, 120 y 150/s | 100: ~11 % de periodos estrangulados, sonda 100 %. 120: ~52 %, sonda 100 % sin margen. 150: ~85 %, sonda 96–100 % |
| M2 | 07-12 | s11 en fog | Satura sin reinicios |
| M3 | 07-12 | s10 con 100 y 150m | 100m hunde la sonda (4–50 %); 150m, 57–82 % |
| M4 | 07-12 | s12 con 1 y 2 hilos | Casi el mismo efecto. 3 hilos, sin medir |
| M5 | 07-12 | s13 (2000, 1500 y 1000m) y s14 | El batch no llega a su límite y fog pierde CPU |
| R1 | 08-12 | s15, límites de 48 a 36Mi | Sobre la 0.2.4: 40 no muere, 39 en bucle, 38 no arranca. **R1c**, sobre la 0.3.0: 42 no, 41 y 40 en bucle |
| R3 | 08-12 | s18 con 400, 600 y 800 MiB | 400 no se nota; 600, apenas; 800 deja fog sin SSH |
| R4 | 08-12 | s19 con 600, 900 y 400 MB | 600, sonda 62–100 %; 900, fog sin API ~12 min; 400, fog entero |
| R5 | 08-12 | s20 a 2,5 y 1 MB/s | 2,5 tumba fog; 1, no lo nota nadie en 420 s |
| R6, R8 | 08-12 | s23 con 10, 30 MB/s y sin tope | Solo sin tope se nota: ~220 MB/s, sonda 15–26 % |
| R7 | 08-12 | Target 0.3.0 sin avería | Fondo 116–123/s, sonda 140–206 ms, 39 MiB |
| R9 | 08-12 | s24 con la 1.6.0 y la 1.7.0 | La 1.6.0 no pasa de 35 MB/s; la 1.7.0 satura |
| R10 · R11 | 08-12 | s25 · s21 y s22 | 10 expulsiones en 316 s · llena al instante, y llena a ~+280 s |
| R12–R18 | 09-12 | s26–s32 | Todas activas y retiradas |
| R19–R22 | 09-12 | s34, s37, s38 (8, 25 y 90 s) y s39 | Todas OK. Con 90 s, la liveness acaba antes |
| V11–V29 | 09-12 | Versiones 0.4.x | Igual que las 0.3.x |
| R23 · R23b · R23c | 10-12 | s33 | OK · retirada a mano por la congelación de edge · OK |
| R24 · R24b | 10-12 | s7 por TLS | fog cayó · la pasarela con 64Mi muere por memoria |
| R24c · R24d · R24e | 10-12 | s7 con 128Mi · con 64 conexiones · **s7 nueva** | La pasarela muere · se reinicia el client de edge · OK |
| R25 · R26 · R27 | 10-12 | s40 · s41 (90, 30 y 240 s) · s42 | OK |
| V26 · V29 | 10-12 | s26 con la 0.5.4 · s29 con la 0.5.7 | OK |
| R31 · R32 · R33 | 10-12 | s50 · s51 (3 veces) · s52 | OK. Karmada no mueve nada |
| R34 | 11-12 | s43 con 50, 150 y 300 ms | 150: latencia alta y todo entregado. 300: sonda TLS a 0 % |
| R35 | 11-12 | s44 con 30, 90 y 240 s | OK |
| R36 · R37 | 11-12 | s45 y s46, corte de entrada y salida | `inject()` falla: el gateway de edge no da el túnel por caído. **R36b y R37b**, solo de entrada: OK |
| R38 | 11-12 | s47 | OK |
| R39a–c | 11-12 | s48 a edge, a edge con fondo y a cloud + 100 ms | Edge no era peor; se eligió cloud |
| R40 | 11-12 | s49 a 30 y 10 Mbit/s | Mismo efecto: lo fija la cola de 300 ms |
| R41–R46 | 15-12 | s54, s53, s57, s55 y s56 (150 y 100/s) | OK. Con 150/s se satura management |
| R47 | 15-12 | Un run entero de s56 con el motor y una herramienta vacía | OK; 78 eventos borrados |
| Dead-man | 15-12 | Corte de s50 y cola de s43 | Se quitan solos a los 30 y 32 s |

**Pruebas en local que conviene recordar:**

- La pasarela gasta ~130m a 60 peticiones/s, y el client de edge, ~200m de sus 250m: por eso s7 no se carga por TLS.
- Con 256 conexiones abiertas, la pasarela ocupa 93 MiB.
- `kill -SEGV` desde fuera no mata el proceso 1 de un contenedor.
- httpx gastaba ~6,4 ms de CPU por petición; aiohttp, ~1,8 ms.

## Decisiones de diseño por bloque

Las letras que salen en los comentarios del código («decisión D1», «V7»…). **Ninguna está todavía en el Excel.** La letra D
se usa en dos bloques.

| Bloque | Código y decisión |
|---|---|
| Demanda (06-12) | **8:** el target no publica métricas de peticiones; por eso existe la 6 |
| CPU, 10–14 (07-12) | **1:** 10, 12, 13 y 14 llevan fondo; la 11, no. **2:** el prompt dice que el tráfico de usuarios va de 0 a ~150/s. **3:** la 11 es un bucle de fondo. **4:** los batch llevan PriorityClass baja. **5:** imagen nueva y realista para el batch |
| RAM, 15–20 (08-12) | **D1:** fondo en todas. **D2:** la 17 se hace con una fuga latente en la versión canónica y en la anterior. **D3:** la 18 es memoria retenida, no un compresor. **D4:** 19 y 20 son el mismo batch, acotado o sin tope |
| Disco, 21–25 (08-12) | **D1:** target 0.3.0 para todas. **D2:** volumen propio = fichero montado como disco. **D3:** 256 MiB. **D4:** solo los eventos de los clients esperan al disco. **D5:** `/ready` no mira el disco. **D6:** la 23 es escritura secuencial directa. **D7:** el colector no se toca |
| Versión, 26–33 (09-12) | **V1:** la 26 muere después de estar lista. **V2:** en la 27 muere un proceso hijo. **V3:** la 28 falla en todas las rutas. **V4:** la 29 se cuelga, no da 500. **V5:** la 30 cambia la liveness. **V6:** la 31 cambia el puerto, no el selector. **V7:** la 32 no tira el servicio y se acepta. **V8:** la 33, aplazada (ya no). **V9:** fondo en todas |
| Proceso, 34–39 (09-12) | **W1:** la 33 sigue aplazada (ya no). **W2:** 34 y 37, con un mando en caliente. **W3:** target 0.4.0. **W4:** 35 y 36 son la 34 con menos datos. **W5:** la 38, con SIGSTOP y SIGCONT. **W6:** la 39, con SIGSEGV. **W7:** fondo en las cuatro |
| TLS, 33 (10-12) | **T1:** pasarela propia. **T2:** solo el client de edge va por TLS. **T3:** sonda TLS nueva en cloudprober. **T4:** el certificado malo no lleva el nombre entre clusters. **T5:** la versión nueva trae imagen y certificado. **T6:** autoridad propia, con las claves fuera del repositorio. **T7:** fondo |
| Externas, 40–42 (10-12) | **E1:** target 0.5.0 con registro de fuentes. **E2:** «caer» es colgarse. **E3:** la 42 cambia el contenido del Secret. **E4:** la pasarela entra en el portón |
| Nodo, 50–52 (10-12) | **N1:** renumeración. **N2:** la 50 es un corte de red, no un apagado. **N3:** la 52 corta los exportadores. **N4:** la 51 es transitoria con margen propio. **N5:** sin fondo |
| Red, 43–49 (11-12) | **R1:** la 48 es un movimiento real. **R2:** la 49 limita el enlace y añade una copia. **R3:** 43 y 44, con `netem`. **R4:** la 47 borra el `ServiceExport`. (El comentario de la 46 cita R3) |

## Decisiones que cambiaron

| Antes | Ahora | Cuándo y por qué |
|---|---|---|
| Una invocación nueva en cada pregunta | Una sesión por run | 02-12. Con memoria de lo que ya vio |
| 90 s por pregunta y 180 s la base | Sin corte; red de seguridad de 300 s | 04-12. Se perdían respuestas que necesitaban ~100 s |
| El portón mira el cluster de la avería | Mira los 4 | 04-12. Cloud cayó y no se vio |
| Exigir los 5 trabajos de management durante el run | Solo 3 | 04-12. La carga de s2 anulaba runs sanos |
| La herramienta podía mirar todo el historial | Solo desde el inicio de su guardia | 04-12. Veía las inyecciones anteriores |
| s8 con los clients cargados antes de la base | Todo en `inject()` | 07-12. La tormenta se encendía sola, 3 de 3 |
| s5 con ocupación normal en edge | Ocupación ligera | 07-12. Edge paginaba a ~1000 páginas/s |
| s13 con 1 proceso de 1000m | 2 procesos, 2000m | 08-12. De noche no se notaba |
| s14 con tantos procesos como CPU | 2 procesos | 07-12. Tumbó fog |
| Vaciar el swap de fog antes de 18–20 | No vaciarlo; el portón admite 1200 MB | 08-12. Vaciarlo dejaba fog sin memoria |
| s24 con la 1.6.0 | 1.7.0 | 08-12. No saturaba el disco |
| s38 con 8, 25 y 90 s | 25 y 90 s | 10-12. La de 8 s no aportaba nada |
| Fondo a 120/s | 100/s | 10-12. El target trabajaba estrangulado la mitad del tiempo |
| s7 con los dos clients a 60/s | Solo el de cloud, a 120/s | 10-12. El de edge, por TLS, no puede |
| Pasarela con 64Mi y 256 conexiones | 128Mi y 64 conexiones | 10-12. Moría por memoria |
| 67 averías | 66 | 10-12. El vaciado del nodo repetía la 50 |
| s51 con 150 ± 90 s | 85 ± 30 s | 10-12. Medido: 80–91 s |
| s45 y s46 cortaban entrada y salida | Solo entrada | 11-12. Ver R36 |
| s48 movía el target a edge | A cloud con 100 ms más | 11-12. Edge no era peor |
| Sin objetivo de latencia en el prompt | 300 ms | 12-12. s48 no se detectaba |
| Eventos de runs anteriores a la vista | Se borran antes de la guardia | 15-12, 11:34. Delataban la avería del run anterior |
| s56 con 150/s | 100/s | 15-12. Saturaba management |
| Codex con GPT-6.3 Astra | GPT-6.2 Sol | 15-12. El más parecido a Opus 5.5 en `high` |
| HolmesGPT en la lista | Descartada | 15-12. Es otro programa con un modelo como Opus 5.5 por detrás y exige una API de pago |

**Alternativas descartadas:** que cloudprober cuente los 500 como fallo (cambiaría la QoS de todo lo medido) · el reparto
60 + 8 y los 100 en vuelo en s8 (la tormenta se apaga) · apagar la máquina de fog en la 50 (el motor no podría encenderla) ·
parar `k3s` en la 50 (los pods siguen vivos) · un mando `/admin/crash` en la 39 (no sería un fallo real).

## Versiones del prompt

Huella de `herramientas/prompts/contexto_sistema.md`. Cada run guarda **una copia exacta** del suyo
(`<herramienta>/contexto_sistema.md`); la última columna sale de ahí (leída el 16-12-2026). La misma pregunta neutra
(`69fd5560`) ha servido en todos los runs guardados.

| Huella | Desde | Qué cambió | Runs |
|---|---|---|---|
| `3dc1d987` | 04-12, ~16:50 | 5 minutos por revisión e inicio de la guardia. No conoce el client de cloud, que llegó el 06-12 | sin avería 1–6 · s2 1–6 · s3 1–9 · s4 1–3 · s5–s9 1–3 |
| `efa73f0d` | 07-12, mañana | Se nombra el client de cloud | s5 4–6 · s8 4–9 |
| `14b27ae4` | 07-12, ~14:35 | Tráfico de usuarios de 0 a ~150/s | s7 y s9 4–8 · s10–s12 1–7 · s13 1–10 · s14 1–6 · s15–s20 1 |
| `814c5f41` | 08-12, ~19:00 | Volumen propio y almacenamiento temporal | s15–s17 y s19 2–4 · s18 2–6 · s20 2–5 · s21–s24 1–4 · s25 1–7 · s26–s30 y s32 1–5 · s31 1–6 · s34, s37 y s39 1–3 · s38 1–6 |
| `705f8d29` | 10-12, ~12:20 | Pasarela, client de edge por HTTPS y sonda TLS | Ninguno |
| `f2c2bb7b` | 10-12, ~13:45 | Registro de fuentes | s7 9–10 · s33, s40–s42 y s44–s52 1–2 · s43 1–3 |
| `3dc0fb22` | 12-12 | Objetivo de servicio: latencia media por debajo de 300 ms | s7 11–13 · s33, s40–s42 y s52 3–5 · s50 3–4 |
| `d97389b7` | 15-12, ~08:00 | Objetivo de coste: 30 % durante más de 4 min | s53–s57 1–2 |
| `358db700` | 15-12, ~12:28 | No hay autoescalado; vale cualquier cambio que abarate | sin avería 7 · s2 7 · s31 7 · s55 3 |
| **`601c961d`** | 15-12, ~15:10 | **Vigente.** El 30 % se calcula sobre el workload que cambia | s43 4–6 · s44–s47 3–5 · s48 3 en adelante · s53 3–7 · s54, s56 y s57 3–5 · s55 4–6 · y todos los posteriores |

Desde la `705f8d29` hay también copia en `~/.cache/p3/contexto_sistema.<huella>.md`.

**De dónde sale el umbral de 300 ms** [M]: en las bases de 186 runs, la sonda tuvo una mediana de 140 ms y un p99 de 213;
la TLS, 123 y 183; los clients, 116–119 de mediana. Solo 3 ratos pasaron de 300 ms.

## Versiones anteriores de las imágenes

Siguen en el registro. El código de casi todas está en `workloads/`.

| Imagen | Huella | Qué era |
|---|---|---|
| target 0.2.1 | `bc05a2b9…` | Canónica del 06 al 08-12 |
| target 0.2.2 | `285e66f0…` | Avería 11 |
| target 0.2.3 · 0.2.4 | `15336cdd…` · `feba7494…` | Anterior y canónica el 08-12 |
| target 0.2.5 · 0.2.6 | `f57453b9…` · `90db3d5e…` | Averías 16 y 11 |
| target 0.3.0 | `4ff827ba…` | Canónica del 08 al 09-12. Volumen propio |
| target 0.3.1 · 0.3.2 · 0.3.3 | `95c6b83c…` · `22310838…` · `6dfbf0ab…` | Averías 22, 16 y 11 |
| target 0.3.4 · 0.3.5 · 0.3.6 · 0.3.7 | `028e0e52…` · `9c37b1c5…` · `f37da102…` · `1fc98b92…` | Averías 26–29 |
| target 0.4.0 | `33127c7e…` | Canónica del 09 al 10-12. **Sigue en uso** como versión anterior |
| target 0.4.1 · 0.4.2 · 0.4.3 | `9ad10e5a…` · `39fb433c…` · `c743a4f6…` | Averías 22, 16 y 11 |
| target 0.4.4 · 0.4.5 · 0.4.6 · 0.4.7 | `f0ebe866…` · `8a7ba365…` · `942483b7…` · `0b5f4fe5…` | Averías 26–29 |
| tls-gateway 1.0.0 · 1.1.0 | `1f2c73ce…` · `cc5b090f…` | Canónica y avería 33 durante unas horas del 10-12 |
| telemetry-compactor 1.6.0 | `37ddb069…` | Primera de la 24; no saturaba |

Qué añadió cada base: **0.2.x**, almacén de eventos y mandos · **0.2.3**, orden de llegada por fuente (la fuga latente de la
17) · **0.3.0**, registro en disco y caché de 48 MB · **0.4.0**, admisión de workers · **0.5.0**, validación de fuentes.

## Errores encontrados y arreglados

| Fecha | Error | Arreglo |
|---|---|---|
| 04-12 | Las transitorias se juzgaban sin contar lo que tarda `inject()` | El motor lo descuenta |
| 07-12 | Con el target caído, el fondo parecía parado | Las conexiones fallidas y «sin destino» cuentan como presente |
| 07-12 | Un fallo al leer el Job contaba como avería ausente | Tres intentos |
| 07-12 | El fondo no se paraba si fallaba la retirada | Va en un `finally` |
| 08-12 | El vigía de las pruebas no podía cortar (SIGINT ignorado en segundo plano) | También SIGTERM |
| 08-12 | Pods expulsados «Completed» se quedaban sin borrar | Se borran los dos tipos |
| 09-12 | Las lecturas por SSH fallaban con fog ahogado (s18) | `_nodo.leer()`, tres intentos; también en s12 y s23 |
| 09-12 | `sys.modules[__name__]` no existe cuando el motor carga el módulo | No usarlo |
| 10-12 | Buscar el reanudador con `pgrep` por la marca mató una shell | Se busca la orden exacta |
| 10-12 | La pasarela no anotaba los saludos TLS cortados por el cliente | Los distingue de una prueba de puerto |
| 11-12 | `kill -- -PID` no vale en `dash` y dejaba procesos huérfanos | `kill -TERM -PID` |
| 15-12 | El dead-man hacía un solo intento; `quitar()` lo mataba antes de tiempo; un `iptables` ilegible contaba como «sin corte» | Insiste cada 5 s, muere el último, y lo ilegible es un error |
| 17-12 | La IP de management estaba escrita en 11 ficheros | Está en `testbed.py`. Los 5 que no pueden importarla (y `CLAUDE.md`) los cambia su orden `--ip`, y una prueba vigila que coincidan |
| 15-12 | El portón exigía 1 réplica y s56 arranca con 3 | La avería declara `replicas_preparadas` |

## Dónde están los registros

Todo en management; nada de esto está en Git.

| Carpeta | Qué |
|---|---|
| `campaigns/` | Los runs (copia del 17-12-2026 en el servidor nuevo) |
| `~/.cache/p3/pruebas/` | Registros de las pruebas: `m1-20261210`, `r12-r18-20261209`, `r19-r22-20261209`, `r23-r24-20261210`, `r24b-20261210`, `r25-r30-20261210`, `r31-r33-20261210`, `r34-r40-20261211`, `energia-20261215`, `porton-20261215` y `codex-20261215T…`. Las cadenas que las lanzaron: `r34_r40.py`, `r41_r45.py`, `r46.py`, `r47.py` |
| `~/.cache/p3/pendiente-canonico-030/`, `pendiente-tls-33/` | Cambios aplicados, con su vuelta atrás |
| `~/.cache/p3/contexto_sistema.*.md` | Prompts anteriores |
| `~/.cache/p3/s7_sobrecarga_vista_en_client.antes-20261210.py` | s7 antigua |
