# energy-tariffs 1.0.0

Tarifa eléctrica de cada sitio: la **señal de coste** de las averías 53–57 de P3 (diseño aprobado
por el autor el 15-12-2026; `CLAUDE.md` §7.1). Este README no entra en la imagen (`.dockerignore`).

## Qué es

Servicio HTTP pequeño, solo biblioteca estándar. Prometheus lo raspa (job `energy-tariffs`,
`manifests/scrapeconfig-energy-tariffs.yaml`).

| Ruta | Respuesta |
|---|---|
| `GET /metrics` | `energy_tariff_eur_per_kwh{cluster}` y los coeficientes de la potencia estimada (`energy_model_watts_per_used_core`, `energy_model_watts_per_reserved_core`) |
| `GET /v1/tariffs` | Las mismas tarifas en JSON |
| `GET /health` | 200 |
| `GET`, `PUT`, `DELETE /admin/tariffs` | Mando del motor. **Solo contesta a 127.0.0.1** (404 a los demás) |

- `PUT {"cluster", "eur_per_kwh", "ttl_seconds"}`: precio temporal. `ttl_seconds` es obligatorio:
  vuelve solo al de contrato aunque el motor muera.
- `DELETE`: vuelve a los precios de contrato.
- Los precios temporales viven en el proceso: un reinicio los borra.

## De dónde salen los números

| Valor | Por defecto | Qué es |
|---|---|---|
| Tarifas de contrato | edge 0,16 · fog 0,15 · cloud 0,14 EUR/kWh | Declaradas (decisión del autor) |
| `WATTS_PER_USED_CORE` | 12 | Declarado, **no medido** |
| `WATTS_PER_RESERVED_CORE` | 6 | Declarado, **no medido** |

El coste por workload lo calcula Prometheus (`manifests/prometheusrule-workload-energy.yaml`).
Kepler no sirve en este testbed: ~147 W en todos los nodos.

## Dónde corre

**Fuera de Kubernetes**, en el host de management: contenedor Docker `energy-tariffs`, red del
host, puerto 8098, `unless-stopped` (`scenarios/_energia.py arrancar`). Imagen
`192.168.0.65:5000/energy-tariffs:1.0.0`.

## Las averías

- **53:** fog a 0,45 (cloud, un 69 % más barato). **54:** fog a 0,17 (solo un 18 %).
  **57:** como la 53, pero caduca sola a los `duracion_s`.
- **55 y 56** no tocan las tarifas: cambian el consumo del target.

## Pruebas

`python3 -m unittest discover -s tests` (8 pruebas).
