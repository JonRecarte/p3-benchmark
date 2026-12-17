"""Dónde está management: el ÚNICO sitio del código de P3 con su dirección.

Para cambiarla (mudanza de management):

    /usr/bin/python3 testbed.py                    # comprueba que todo apunta al mismo sitio
    /usr/bin/python3 testbed.py --ip 192.168.0.X   # la cambia aquí y en FICHEROS_FIJOS

El código la importa de aquí. FICHEROS_FIJOS son los que no pueden importarla y la llevan escrita; el
comando los cambia a la vez, y `motor/tests/test_testbed.py` falla si alguno se queda atrás. Con
--ip solo cambian ficheros: los manifiestos hay que aplicarlos después en el testbed. Nunca con una
campaña en marcha. Cambiar el prompt cambia su huella (`contexto_sha256` de cada run).

IP_MANAGEMENT tiene que ser la dirección con la que los nodos VEN llegar a management. La 50 corta la
red de fog y deja abierto solo el SSH de esa dirección: si hubiera traducción de direcciones (NAT)
por medio y no coincidiera, fog quedaría incomunicado.
"""
from __future__ import annotations

import argparse
import ipaddress
import re
import sys
from pathlib import Path

IP_MANAGEMENT = "192.168.0.65"
IPS_NODOS = ("192.168.0.66", "192.168.0.67", "192.168.0.68")      # cloud, fog, edge

# Forma parte del NOMBRE de las imágenes, en el testbed y en los runs ya medidos: no cambia con la
# mudanza. Los nodos lo redirigen al registro de verdad con /etc/rancher/k3s/registries.yaml.
REGISTRO_IMAGENES = "192.168.0.65:5000"

URL_PROMETHEUS = f"http://{IP_MANAGEMENT}:9090"
URL_REGISTRO_FUENTES = f"http://{IP_MANAGEMENT}:8099"              # averías 40–42

RAIZ = Path(__file__).resolve().parent
FICHEROS_FIJOS = (
    "CLAUDE.md",
    "colector/config.yaml",
    "herramientas/codex_filtro.py",          # se ejecuta aislado, sin dependencias del proyecto
    "herramientas/prompts/contexto_sistema.md",
    "manifests/http-workload-target.yaml",
    "manifests/scrapeconfig-energy-tariffs.yaml",
)


def _patron(ip: str) -> re.Pattern:
    """La IP suelta o con un puerto que no sea el del registro de imágenes."""
    return re.compile(rf"(?<![\d.]){re.escape(ip)}(?!\d|\.\d|:5000\b)")


def descuadres(raiz: Path = RAIZ, ip: str = IP_MANAGEMENT) -> list[str]:
    """Ficheros fijos que no llevan la dirección vigente."""
    return [f for f in FICHEROS_FIJOS if not _patron(ip).search((raiz / f).read_text(encoding="utf-8"))]


def cambiar(nueva: str, raiz: Path = RAIZ, vieja: str = IP_MANAGEMENT) -> list[str]:
    """Cambia la dirección aquí y en los ficheros fijos. Todo o nada: primero comprueba."""
    nueva = str(ipaddress.IPv4Address(nueva))
    if nueva in IPS_NODOS:
        raise ValueError(f"{nueva} es la dirección de un nodo")
    if mal := descuadres(raiz, vieja):
        raise ValueError(f"no llevan {vieja}: {', '.join(mal)}")
    yo = raiz / "testbed.py"
    linea = f'IP_MANAGEMENT = "{vieja}"'
    codigo = yo.read_text(encoding="utf-8")
    if codigo.count(f"\n{linea}\n") != 1:
        raise ValueError(f"testbed.py no tiene una única línea {linea}")
    textos = {yo: codigo.replace(f"\n{linea}\n", f'\nIP_MANAGEMENT = "{nueva}"\n')}
    for f in FICHEROS_FIJOS:
        textos[raiz / f] = _patron(vieja).sub(nueva, (raiz / f).read_text(encoding="utf-8"))
    for ruta, texto in textos.items():
        ruta.write_text(texto, encoding="utf-8")
    return [str(r.relative_to(raiz)) for r in textos]


def main() -> int:
    p = argparse.ArgumentParser(description="Dirección de management en P3: comprobarla o cambiarla.")
    p.add_argument("--ip", help="dirección nueva")
    a = p.parse_args()
    if a.ip:
        try:
            print("Cambiados:", *cambiar(a.ip), sep="\n  ")
        except ValueError as e:
            print(f"No se ha cambiado nada: {e}", file=sys.stderr)
            return 2
        return 0
    mal = descuadres()
    print(f"management: {IP_MANAGEMENT}")
    print("Todos los ficheros apuntan ahí." if not mal else "NO apuntan ahí: " + ", ".join(mal))
    return 1 if mal else 0


if __name__ == "__main__":
    sys.exit(main())
