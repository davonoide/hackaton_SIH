"""Carga los baches de la demo (flotilla simulada) en una base vacía.

Los hospedajes gratuitos (Render, Hugging Face) borran el disco cada vez que
reinician; con SIH_DEMO=1 el servidor vuelve a cargar estos datos al arrancar
para que el tablero nunca se vea vacío.
"""

from __future__ import annotations

import base64
import json
import os
import uuid
from typing import Optional

from . import logica

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATOS = os.path.join(RAIZ, "docs", "datos", "baches.json")


def _b64(ruta_relativa: Optional[str]) -> Optional[str]:
    if not ruta_relativa:
        return None
    ruta = os.path.join(RAIZ, "docs", ruta_relativa)
    if not os.path.exists(ruta):
        return None
    with open(ruta, "rb") as f:
        return base64.b64encode(f.read()).decode("ascii")


def cargar_demo(con, carpeta_imagenes: str, ruta: str = DATOS) -> int:
    """Registra una detección por cada patrulla que vio cada bache. Regresa cuántas."""
    if con.execute("SELECT COUNT(*) FROM baches").fetchone()[0] > 0:
        return 0
    if not os.path.exists(ruta):
        return 0
    with open(ruta, encoding="utf-8") as f:
        baches = json.load(f)
    total = 0
    for b in baches:
        for patrulla in b.get("patrullas") or ["DEMO"]:
            logica.registrar_deteccion(con, {
                "id": str(uuid.uuid4()),
                "patrulla_id": patrulla,
                "fecha": None,
                "lat": b["lat"], "lon": b["lon"],
                "area_m2": b["area_m2"], "largo_m": b["largo_m"], "ancho_m": b["ancho_m"],
                "confianza": 0.9, "observaciones": 15,
                "imagen_jpg_b64": _b64(b.get("imagen")),
                "cenital_jpg_b64": _b64(b.get("cenital")),
            }, carpeta_imagenes)
            total += 1
    return total
