"""Cámara pinhole virtual montada en un vehículo.

Sirve para generar recorridos simulados con baches de tamaño conocido y
para las pruebas: así se puede comprobar cuánto error mete la homografía
sin necesidad de salir a la calle.
"""

from __future__ import annotations

import math
from typing import Tuple

import numpy as np


class CamaraVirtual:
    def __init__(self, ancho: int = 1280, alto: int = 720, fov_h_deg: float = 70.0,
                 altura_m: float = 1.30, inclinacion_deg: float = 12.0):
        """inclinacion_deg: cuánto apunta la cámara hacia abajo (pitch)."""
        self.ancho, self.alto = ancho, alto
        self.f = (ancho / 2.0) / math.tan(math.radians(fov_h_deg / 2.0))
        self.cx, self.cy = ancho / 2.0, alto / 2.0
        self.h = altura_m
        self.theta = math.radians(inclinacion_deg)

    def piso_a_imagen(self, X, Y) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Proyecta puntos del piso (X derecha, Y adelante) a píxeles."""
        X, Y = np.asarray(X, float), np.asarray(Y, float)
        s, c = math.sin(self.theta), math.cos(self.theta)
        # Coordenadas de cámara: x derecha, y abajo, z adelante (el piso está en y_mundo = -h).
        xc = X
        yc = self.h * c - Y * s
        zc = self.h * s + Y * c
        valido = zc > 1e-6
        zc_seguro = np.where(valido, zc, 1.0)
        u = self.f * xc / zc_seguro + self.cx
        v = self.f * yc / zc_seguro + self.cy
        return u, v, valido

    def imagen_a_piso(self, u, v) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Rayo de cada píxel intersectado con el piso."""
        u, v = np.asarray(u, float), np.asarray(v, float)
        s, c = math.sin(self.theta), math.cos(self.theta)
        dx = (u - self.cx) / self.f
        dy = (v - self.cy) / self.f
        # Dirección del rayo en el mundo: derecha = dx, adelante, arriba.
        adelante = c - dy * s
        arriba = -dy * c - s
        valido = arriba < -1e-6
        t = np.where(valido, self.h / np.where(valido, -arriba, 1.0), 0.0)
        return dx * t, adelante * t, valido
