"""Detectores de baches.

* DetectorYOLO: YOLO-seg de Ultralytics con ByteTrack (lo que corre en la patrulla).
* DetectorSimulado: umbral de color + seguimiento por centroide. Solo sirve con
  los videos del simulador; permite probar todo el sistema sin modelo ni GPU.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence

import cv2
import numpy as np

log = logging.getLogger(__name__)


@dataclass
class Deteccion:
    track_id: int
    clase: str
    confianza: float
    poligono: np.ndarray     # Nx2 en píxeles de la imagen original


class DetectorYOLO:
    def __init__(self, modelo: str, confianza: float = 0.35, tamano_imagen: int = 640,
                 clases_bache: Sequence[str] = ("pothole",), tracker: str = "bytetrack.yaml"):
        from ultralytics import YOLO  # import tardío: no se necesita para el simulador

        self.modelo = YOLO(modelo, task="segment")
        self.conf = confianza
        self.imgsz = tamano_imagen
        self.tracker = tracker
        self.clases_bache = {c.lower() for c in clases_bache}
        log.info("Modelo %s cargado", modelo)

    def detectar(self, cuadro: np.ndarray) -> List[Deteccion]:
        res = self.modelo.track(cuadro, persist=True, conf=self.conf, imgsz=self.imgsz,
                                tracker=self.tracker, verbose=False)[0]
        if res.masks is None or res.boxes is None or res.boxes.id is None:
            return []  # ByteTrack tarda unos cuadros en confirmar un objeto
        nombres = res.names
        ids = res.boxes.id.int().cpu().tolist()
        clases = res.boxes.cls.int().cpu().tolist()
        confs = res.boxes.conf.cpu().tolist()
        salida = []
        for tid, cls, conf, poli in zip(ids, clases, confs, res.masks.xy):
            nombre = str(nombres.get(cls, cls)) if isinstance(nombres, dict) else str(nombres[cls])
            if nombre.lower() not in self.clases_bache or len(poli) < 3:
                continue  # topes, coladeras, etc. se ignoran
            salida.append(Deteccion(int(tid), nombre, float(conf), np.asarray(poli, np.float32)))
        return salida


class DetectorSimulado:
    """Busca manchas oscuras en la parte baja de la imagen y las sigue."""

    def __init__(self, umbral: int = 70, area_min_px: int = 120, dist_max_px: float = 90.0,
                 fila_min: Optional[int] = None):
        self.umbral = umbral
        self.area_min = area_min_px
        self.dist_max = dist_max_px
        self.fila_min = fila_min
        self._siguiente = 1
        self._tracks: Dict[int, np.ndarray] = {}   # id -> último centroide

    def detectar(self, cuadro: np.ndarray) -> List[Deteccion]:
        gris = cv2.cvtColor(cuadro, cv2.COLOR_BGR2GRAY)
        fila_min = self.fila_min if self.fila_min is not None else gris.shape[0] // 3
        masc = (gris < self.umbral).astype(np.uint8) * 255
        masc[:fila_min] = 0
        k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
        masc = cv2.morphologyEx(masc, cv2.MORPH_OPEN, k)
        masc = cv2.morphologyEx(masc, cv2.MORPH_CLOSE, k)
        res = cv2.findContours(masc, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        contornos = res[0] if len(res) == 2 else res[1]   # compatibilidad OpenCV 3/4

        candidatos = []
        for c in contornos:
            if cv2.contourArea(c) < self.area_min:
                continue
            m = cv2.moments(c)
            centro = np.array([m["m10"] / m["m00"], m["m01"] / m["m00"]])
            candidatos.append((centro, c.reshape(-1, 2).astype(np.float32)))

        # Asociación voraz por distancia; los baches solo avanzan hacia abajo.
        libres = dict(self._tracks)
        nuevos: Dict[int, np.ndarray] = {}
        salida = []
        for centro, poli in sorted(candidatos, key=lambda x: -x[0][1]):
            mejor, dmin = None, self.dist_max
            for tid, previo in libres.items():
                d = float(np.linalg.norm(centro - previo))
                if d < dmin and centro[1] >= previo[1] - 5:
                    mejor, dmin = tid, d
            if mejor is None:
                mejor = self._siguiente
                self._siguiente += 1
            else:
                libres.pop(mejor)
            nuevos[mejor] = centro
            salida.append(Deteccion(mejor, "pothole", 0.9, poli))
        self._tracks = nuevos
        return salida


def crear_detector(cfg: Dict, tipo: str = "yolo", modelo: Optional[str] = None):
    if tipo == "simulado":
        return DetectorSimulado()
    d = cfg["deteccion"]
    return DetectorYOLO(modelo or d["modelo"], float(d["confianza"]), int(d["tamano_imagen"]),
                        d["clases_bache"], d.get("tracker", "bytetrack.yaml"))
