"""Carga de configuración YAML con valores por omisión."""

from __future__ import annotations

import copy
import os
from typing import Any, Dict

import yaml

POR_OMISION: Dict[str, Any] = {
    "patrulla_id": "PT-001",
    "camara": {"fuente": "usb", "indice_usb": 0, "sensor_id": 0, "archivo": "",
               "ancho": 1280, "alto": 720, "fps": 30, "flip": 0},
    "gps": {"fuente": "ninguno", "puerto": "/dev/ttyACM0", "baudios": 9600, "archivo_csv": "",
            "desfase_s": 0.0, "velocidad_min_rumbo_kmh": 5.0, "log_nmea": "",
            "antena_adelante_de_camara_m": 0.0, "antena_derecha_de_camara_m": 0.0},
    "calibracion": {"archivo": "config/calibracion.json"},
    "deteccion": {"modelo": "modelos/baches-seg.pt", "confianza": 0.35, "tamano_imagen": 640,
                  "clases_bache": ["pothole", "potholes", "bache"], "tracker": "bytetrack.yaml",
                  "cada_n_cuadros": 1},
    "medicion": {"zona_min_m": 3.0, "zona_max_m": 12.0, "margen_borde_px": 8,
                 "cuadros_para_cerrar": 15, "min_observaciones": 3, "mejores_k": 5},
    "severidad": {"leve_max_m2": 0.10, "moderado_max_m2": 0.50, "grave_largo_m": 1.0},
    "reporte": {"servidor_url": "", "token": "", "carpeta_salida": "datos", "timeout_s": 5.0,
                "reintentar_cada_s": 30.0},
    "pantalla": {"mostrar": True, "pantalla_completa": False},
}


def _fusionar(base: Dict, extra: Dict) -> Dict:
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _fusionar(base[k], v)
        else:
            base[k] = v
    return base


def cargar_config(ruta: str) -> Dict[str, Any]:
    cfg = copy.deepcopy(POR_OMISION)
    if ruta and os.path.exists(ruta):
        with open(ruta, encoding="utf-8") as f:
            _fusionar(cfg, yaml.safe_load(f) or {})
    return cfg
