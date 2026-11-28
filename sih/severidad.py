"""Clasificación de severidad compartida por la patrulla y el servidor."""

from __future__ import annotations

from typing import Dict, Optional

NIVELES = ("leve", "moderado", "grave")
PESO = {"leve": 1.0, "moderado": 2.0, "grave": 3.0}


def clasificar(area_m2: float, largo_m: float, cfg: Optional[Dict] = None) -> str:
    cfg = cfg or {}
    leve_max = float(cfg.get("leve_max_m2", 0.10))
    moderado_max = float(cfg.get("moderado_max_m2", 0.50))
    grave_largo = float(cfg.get("grave_largo_m", 1.0))
    if area_m2 >= moderado_max or largo_m >= grave_largo:
        return "grave"
    if area_m2 >= leve_max:
        return "moderado"
    return "leve"
