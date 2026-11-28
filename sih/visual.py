"""Dibujo de la vista en vivo para la pantalla de la patrulla."""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np

from .geometria import Medicion, piso_a_imagen
from .gps import Fix


def linea_distancia(H_inv: np.ndarray, y_m: float, ancho: int) -> Optional[Tuple[Tuple[int, int], Tuple[int, int]]]:
    uv, ok = piso_a_imagen(H_inv, [[-3.0, y_m], [3.0, y_m]])
    if not np.all(ok):
        return None
    (u0, v0), (u1, v1) = uv
    if u1 == u0:
        return None
    # Se extiende la línea a todo el ancho de la imagen.
    m = (v1 - v0) / (u1 - u0)
    return (0, int(v0 - m * u0)), (ancho - 1, int(v0 + m * (ancho - 1 - u0)))


def dibujar_vivo(cuadro: np.ndarray, H_inv: np.ndarray, zona: Tuple[float, float],
                 detecciones: List[Tuple[int, np.ndarray, Optional[Medicion]]],
                 fix: Optional[Fix], fps: float, contadores: Dict[str, int]) -> np.ndarray:
    img = cuadro.copy()
    h, w = img.shape[:2]

    for y_m in zona:
        seg = linea_distancia(H_inv, y_m, w)
        if seg:
            cv2.line(img, seg[0], seg[1], (255, 200, 0), 1, cv2.LINE_AA)
            cv2.putText(img, "%.0f m" % y_m, (8, seg[0][1] - 6), cv2.FONT_HERSHEY_SIMPLEX, 0.5,
                        (255, 200, 0), 1, cv2.LINE_AA)

    for tid, poli, med in detecciones:
        midiendo = med is not None and med.valido
        color = (0, 220, 255) if midiendo else (160, 160, 160)
        capa = img.copy()
        cv2.fillPoly(capa, [poli.astype(np.int32)], color)
        img = cv2.addWeighted(capa, 0.3, img, 0.7, 0)
        cv2.polylines(img, [poli.astype(np.int32)], True, color, 2, cv2.LINE_AA)
        x, y = int(poli[:, 0].min()), int(poli[:, 1].min()) - 8
        texto = "#%d" % tid
        if midiendo:
            texto += "  %.2f m2  %.0fx%.0f cm  @%.1f m" % (med.area_m2, med.largo_m * 100,
                                                          med.ancho_m * 100, med.centro_y_m)
        cv2.putText(img, texto, (x, max(15, y)), cv2.FONT_HERSHEY_SIMPLEX, 0.55, color, 2, cv2.LINE_AA)

    # Barra de estado
    cv2.rectangle(img, (0, 0), (w, 34), (0, 0, 0), -1)
    if fix is None:
        gps_txt, gps_color = "GPS: sin senal", (0, 0, 255)
    else:
        gps_txt = "GPS: %.6f, %.6f" % (fix.lat, fix.lon)
        if fix.rumbo is not None:
            gps_txt += "  rumbo %03.0f" % fix.rumbo
        if fix.velocidad_kmh is not None:
            gps_txt += "  %.0f km/h" % fix.velocidad_kmh
        gps_color = (0, 255, 0)
    cv2.putText(img, gps_txt, (10, 23), cv2.FONT_HERSHEY_SIMPLEX, 0.6, gps_color, 1, cv2.LINE_AA)
    der = "%.1f fps | baches: %d | enviados: %d" % (fps, contadores.get("reportes", 0),
                                                   contadores.get("enviados", 0))
    (tw, _), _ = cv2.getTextSize(der, cv2.FONT_HERSHEY_SIMPLEX, 0.6, 1)
    cv2.putText(img, der, (w - tw - 10, 23), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 1, cv2.LINE_AA)
    return img
