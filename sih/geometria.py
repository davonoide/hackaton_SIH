"""Geometría del plano del piso: homografía, medición y vista cenital.

Sistema de coordenadas del piso (en metros), con origen en el punto del
pavimento que queda justo debajo de la cámara:

    X -> hacia la derecha del vehículo
    Y -> hacia adelante (en la dirección de avance)

La homografía H transforma píxeles de la imagen (u, v) a (X, Y) en metros.
Supone que el pavimento es un plano, lo cual es razonable en los primeros
~15 m frente al vehículo.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Tuple

import cv2
import numpy as np


# --------------------------------------------------------------------------
# Calibración
# --------------------------------------------------------------------------

def ordenar_esquinas(puntos: Sequence[Sequence[float]]) -> np.ndarray:
    """Ordena 4 puntos como [lejos_izq, lejos_der, cerca_der, cerca_izq].

    En la imagen, "lejos" son los dos puntos más arriba (v menor). Así el
    usuario puede tocar las esquinas en cualquier orden.
    """
    p = np.asarray(puntos, dtype=np.float32).reshape(4, 2)
    por_v = p[np.argsort(p[:, 1])]
    lejos = por_v[:2][np.argsort(por_v[:2, 0])]
    cerca = por_v[2:][np.argsort(por_v[2:, 0])]
    return np.array([lejos[0], lejos[1], cerca[1], cerca[0]], dtype=np.float32)


def puntos_piso_rectangulo(ancho_m: float, largo_m: float, distancia_m: float,
                           desplazamiento_m: float = 0.0) -> np.ndarray:
    """Esquinas del rectángulo de calibración en coordenadas del piso.

    ancho_m: medida lateral (izquierda-derecha).
    largo_m: medida en la dirección de avance.
    distancia_m: del punto bajo la cámara al borde CERCANO del rectángulo.
    desplazamiento_m: corrimiento lateral del centro del rectángulo (+ derecha).
    """
    a, d = ancho_m / 2.0, desplazamiento_m
    y0, y1 = distancia_m, distancia_m + largo_m
    return np.array([[-a + d, y1], [a + d, y1], [a + d, y0], [-a + d, y0]],
                    dtype=np.float32)


def _normalizar_signo(H: np.ndarray, pts_referencia: np.ndarray) -> np.ndarray:
    """Escala H para que w > 0 en los puntos de referencia.

    Una homografía vale lo mismo multiplicada por -1, pero el signo de w es
    lo que distingue el pavimento (frente al horizonte) del cielo. Se fija
    para que los puntos del rectángulo de calibración tengan w > 0.
    """
    c = np.asarray(pts_referencia, dtype=np.float64).reshape(-1, 2).mean(axis=0)
    w = H[2, 0] * c[0] + H[2, 1] * c[1] + H[2, 2]
    return -H if w < 0 else H


@dataclass
class Calibracion:
    H: np.ndarray                      # imagen (px) -> piso (m)
    puntos_imagen: np.ndarray          # 4x2, ordenados
    puntos_piso: np.ndarray            # 4x2, en metros
    tamano_imagen: Tuple[int, int]     # (ancho, alto) en px
    ancho_m: float
    largo_m: float
    distancia_m: float
    desplazamiento_m: float = 0.0
    fecha: str = field(default_factory=lambda: time.strftime("%Y-%m-%dT%H:%M:%S"))

    @property
    def H_inv(self) -> np.ndarray:
        return _normalizar_signo(np.linalg.inv(self.H), self.puntos_piso)

    @classmethod
    def desde_puntos(cls, puntos_imagen, tamano_imagen: Tuple[int, int],
                     ancho_m: float, largo_m: float, distancia_m: float,
                     desplazamiento_m: float = 0.0) -> "Calibracion":
        img = ordenar_esquinas(puntos_imagen)
        piso = puntos_piso_rectangulo(ancho_m, largo_m, distancia_m, desplazamiento_m)
        H = _normalizar_signo(cv2.getPerspectiveTransform(img, piso), img)
        return cls(H=H, puntos_imagen=img, puntos_piso=piso,
                   tamano_imagen=(int(tamano_imagen[0]), int(tamano_imagen[1])),
                   ancho_m=ancho_m, largo_m=largo_m, distancia_m=distancia_m,
                   desplazamiento_m=desplazamiento_m)

    def escalada_a(self, ancho: int, alto: int) -> "Calibracion":
        """Devuelve la calibración ajustada a otra resolución de imagen."""
        if (ancho, alto) == tuple(self.tamano_imagen):
            return self
        sx = ancho / float(self.tamano_imagen[0])
        sy = alto / float(self.tamano_imagen[1])
        pts = self.puntos_imagen * np.array([sx, sy], dtype=np.float32)
        return Calibracion.desde_puntos(pts, (ancho, alto), self.ancho_m, self.largo_m,
                                        self.distancia_m, self.desplazamiento_m)

    def guardar(self, ruta: str) -> None:
        datos = {
            "H": self.H.tolist(),
            "puntos_imagen": self.puntos_imagen.tolist(),
            "puntos_piso": self.puntos_piso.tolist(),
            "tamano_imagen": list(self.tamano_imagen),
            "ancho_m": self.ancho_m,
            "largo_m": self.largo_m,
            "distancia_m": self.distancia_m,
            "desplazamiento_m": self.desplazamiento_m,
            "fecha": self.fecha,
        }
        with open(ruta, "w", encoding="utf-8") as f:
            json.dump(datos, f, indent=2)

    @classmethod
    def cargar(cls, ruta: str) -> "Calibracion":
        with open(ruta, encoding="utf-8") as f:
            d = json.load(f)
        # Se recalcula H desde los puntos para no depender de la copia guardada.
        cal = cls.desde_puntos(d["puntos_imagen"], tuple(d["tamano_imagen"]), d["ancho_m"],
                               d["largo_m"], d["distancia_m"], d.get("desplazamiento_m", 0.0))
        cal.fecha = d.get("fecha", cal.fecha)
        return cal


# --------------------------------------------------------------------------
# Proyecciones
# --------------------------------------------------------------------------

def _aplicar_homografia(H: np.ndarray, pts: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """Aplica H a puntos Nx2. Regresa (puntos Nx2, w N) sin dividir aún."""
    pts = np.asarray(pts, dtype=np.float64).reshape(-1, 2)
    homog = np.hstack([pts, np.ones((len(pts), 1))]) @ H.T
    return homog[:, :2], homog[:, 2]


def imagen_a_piso(H: np.ndarray, pts_px) -> Tuple[np.ndarray, np.ndarray]:
    """Píxeles -> metros sobre el piso.

    Regresa (puntos Nx2, validos N). Un punto no es válido si está sobre la
    línea del horizonte (ahí la homografía "voltea" y w <= 0).
    """
    xy, w = _aplicar_homografia(H, pts_px)
    validos = w > 1e-9
    with np.errstate(divide="ignore", invalid="ignore"):
        res = xy / w[:, None]
    validos &= np.all(np.isfinite(res), axis=1)
    return res, validos


def piso_a_imagen(H_inv: np.ndarray, pts_m) -> Tuple[np.ndarray, np.ndarray]:
    """Metros sobre el piso -> píxeles. Regresa (puntos Nx2, validos N)."""
    uv, w = _aplicar_homografia(H_inv, pts_m)
    validos = w > 1e-9
    with np.errstate(divide="ignore", invalid="ignore"):
        res = uv / w[:, None]
    validos &= np.all(np.isfinite(res), axis=1)
    return res, validos


# --------------------------------------------------------------------------
# Medición de un bache
# --------------------------------------------------------------------------

@dataclass
class Medicion:
    valido: bool                 # el polígono se pudo proyectar al piso
    completo: bool               # no toca el borde de la imagen
    area_m2: float = 0.0
    largo_m: float = 0.0         # lado mayor del rectángulo mínimo
    ancho_m: float = 0.0         # lado menor
    centro_x_m: float = 0.0      # lateral (+ derecha)
    centro_y_m: float = 0.0      # distancia hacia adelante
    poligono_piso: Optional[np.ndarray] = None


def medir_poligono(H: np.ndarray, poligono_px, tamano_imagen: Tuple[int, int],
                   margen_borde_px: int = 8) -> Medicion:
    """Mide el área y dimensiones reales de un polígono de la imagen."""
    poli = np.asarray(poligono_px, dtype=np.float32).reshape(-1, 2)
    if len(poli) < 3:
        return Medicion(valido=False, completo=False)

    w, h = tamano_imagen
    m = margen_borde_px
    completo = bool(poli[:, 0].min() > m and poli[:, 1].min() > m and
                    poli[:, 0].max() < w - 1 - m and poli[:, 1].max() < h - 1 - m)

    piso, validos = imagen_a_piso(H, poli)
    if not np.all(validos):
        return Medicion(valido=False, completo=completo)

    piso32 = piso.astype(np.float32)
    area = float(abs(cv2.contourArea(piso32)))
    (cx, cy), (a, b), _ = cv2.minAreaRect(piso32)
    # Centroide por momentos (más estable que el centro del rectángulo).
    mom = cv2.moments(piso32)
    if abs(mom["m00"]) > 1e-12:
        cx, cy = mom["m10"] / mom["m00"], mom["m01"] / mom["m00"]
    return Medicion(valido=True, completo=completo, area_m2=area,
                    largo_m=float(max(a, b)), ancho_m=float(min(a, b)),
                    centro_x_m=float(cx), centro_y_m=float(cy), poligono_piso=piso32)


# --------------------------------------------------------------------------
# Vista cenital (bird's-eye)
# --------------------------------------------------------------------------

def matriz_cenital(H: np.ndarray, x_rango: Tuple[float, float], y_rango: Tuple[float, float],
                   px_por_m: float) -> Tuple[np.ndarray, Tuple[int, int]]:
    """Matriz imagen -> vista cenital, donde "adelante" queda hacia arriba."""
    x0, x1 = x_rango
    y0, y1 = y_rango
    S = np.array([[px_por_m, 0, -x0 * px_por_m],
                  [0, -px_por_m, y1 * px_por_m],
                  [0, 0, 1]], dtype=np.float64)
    tam = (int(round((x1 - x0) * px_por_m)), int(round((y1 - y0) * px_por_m)))
    return S @ H, tam


def vista_cenital(frame: np.ndarray, H: np.ndarray, x_rango=(-4.0, 4.0), y_rango=(2.0, 15.0),
                  px_por_m: float = 40.0) -> np.ndarray:
    M, tam = matriz_cenital(H, x_rango, y_rango, px_por_m)
    return cv2.warpPerspective(frame, M, tam, flags=cv2.INTER_LINEAR)


def evidencia_cenital(frame: np.ndarray, H: np.ndarray, med: Medicion,
                      px_por_m: float = 150.0) -> Optional[np.ndarray]:
    """Recorte cenital alrededor del bache, con contorno y barra de escala."""
    if not med.valido or med.poligono_piso is None:
        return None
    r = max(med.largo_m, med.ancho_m) * 0.75 + 0.4
    xr = (med.centro_x_m - r, med.centro_x_m + r)
    yr = (med.centro_y_m - r, med.centro_y_m + r)
    # Limita la resolución para que la imagen no pese de más.
    px_por_m = min(px_por_m, 600.0 / (2 * r))
    M, tam = matriz_cenital(H, xr, yr, px_por_m)
    img = cv2.warpPerspective(frame, M, tam, flags=cv2.INTER_LINEAR)

    poli = np.stack([(med.poligono_piso[:, 0] - xr[0]) * px_por_m,
                     (yr[1] - med.poligono_piso[:, 1]) * px_por_m], axis=1)
    cv2.polylines(img, [poli.astype(np.int32)], True, (0, 220, 255), 2, cv2.LINE_AA)

    # Barra de 50 cm en la esquina inferior izquierda.
    largo_barra = int(0.5 * px_por_m)
    y = img.shape[0] - 14
    cv2.line(img, (10, y), (10 + largo_barra, y), (255, 255, 255), 3)
    cv2.putText(img, "50 cm", (10, y - 8), cv2.FONT_HERSHEY_SIMPLEX, 0.5,
                (255, 255, 255), 1, cv2.LINE_AA)
    return img


def lineas_rejilla(H_inv: np.ndarray, x_rango=(-3.0, 3.0), y_rango=(2.0, 15.0),
                   paso_m: float = 1.0) -> List[Tuple[Tuple[int, int], Tuple[int, int]]]:
    """Segmentos en píxeles de una rejilla de 1 m sobre el piso (para verificar)."""
    segmentos = []
    xs = np.arange(x_rango[0], x_rango[1] + 1e-6, paso_m)
    ys = np.arange(y_rango[0], y_rango[1] + 1e-6, paso_m)
    for x in xs:
        segmentos.append([(x, y_rango[0]), (x, y_rango[1])])
    for y in ys:
        segmentos.append([(x_rango[0], y), (x_rango[1], y)])
    salida = []
    for a, b in segmentos:
        # Se subdivide cada línea para recortar bien contra el horizonte.
        t = np.linspace(0, 1, 30)[:, None]
        pts = np.array(a) * (1 - t) + np.array(b) * t
        uv, ok = piso_a_imagen(H_inv, pts)
        for i in range(len(uv) - 1):
            if ok[i] and ok[i + 1]:
                p, q = uv[i], uv[i + 1]
                if np.all(np.abs(np.concatenate([p, q])) < 1e5):
                    salida.append(((int(p[0]), int(p[1])), (int(q[0]), int(q[1]))))
    return salida
