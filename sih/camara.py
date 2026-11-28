"""Fuentes de video: cámara CSI de la Jetson, cámara USB o archivo de video."""

from __future__ import annotations

import logging
import time
from typing import Dict, Optional, Tuple

import cv2
import numpy as np

log = logging.getLogger(__name__)


def pipeline_csi(sensor_id: int = 0, ancho: int = 1280, alto: int = 720, fps: int = 30,
                 flip: int = 0) -> str:
    """Pipeline GStreamer para cámaras CSI (p. ej. Raspberry Pi Cam v2 / IMX219)."""
    return (
        "nvarguscamerasrc sensor-id=%d ! "
        "video/x-raw(memory:NVMM), width=%d, height=%d, framerate=%d/1 ! "
        "nvvidconv flip-method=%d ! video/x-raw, width=%d, height=%d, format=BGRx ! "
        "videoconvert ! video/x-raw, format=BGR ! appsink drop=1 max-buffers=1"
        % (sensor_id, ancho, alto, fps, flip, ancho, alto)
    )


class Fuente:
    """Envuelve cv2.VideoCapture y entrega (ok, cuadro, t).

    En vivo, t es time.time() (el mismo reloj que usa el GPS serie).
    Desde archivo, t son los segundos desde el inicio del video, que es como
    vienen los CSV de GPS para pruebas.
    """

    def __init__(self, cap: cv2.VideoCapture, en_vivo: bool, fps: float):
        self.cap = cap
        self.en_vivo = en_vivo
        self.fps = fps if fps and fps > 0 else 30.0
        self.indice = -1

    def leer(self) -> Tuple[bool, Optional[np.ndarray], float]:
        ok, cuadro = self.cap.read()
        if not ok:
            return False, None, 0.0
        self.indice += 1
        t = time.time() if self.en_vivo else self.indice / self.fps
        return True, cuadro, t

    @property
    def tamano(self) -> Tuple[int, int]:
        return (int(self.cap.get(cv2.CAP_PROP_FRAME_WIDTH)),
                int(self.cap.get(cv2.CAP_PROP_FRAME_HEIGHT)))

    def cerrar(self) -> None:
        self.cap.release()


def abrir_camara(cfg: Dict, archivo_forzado: Optional[str] = None) -> Fuente:
    fuente = "archivo" if archivo_forzado else cfg.get("fuente", "usb")
    ancho, alto = int(cfg.get("ancho", 1280)), int(cfg.get("alto", 720))
    fps = int(cfg.get("fps", 30))

    if fuente == "archivo":
        ruta = archivo_forzado or cfg["archivo"]
        cap = cv2.VideoCapture(ruta)
        if not cap.isOpened():
            raise RuntimeError("No se pudo abrir el video: %s" % ruta)
        return Fuente(cap, en_vivo=False, fps=cap.get(cv2.CAP_PROP_FPS))

    if fuente == "csi":
        cap = cv2.VideoCapture(pipeline_csi(int(cfg.get("sensor_id", 0)), ancho, alto, fps,
                                            int(cfg.get("flip", 0))), cv2.CAP_GSTREAMER)
        if not cap.isOpened():
            raise RuntimeError(
                "No se pudo abrir la cámara CSI. Revisa que OpenCV tenga GStreamer "
                "(cv2.getBuildInformation()) y, si estás en Docker, que montaste "
                "/tmp/argus_socket. Como alternativa usa una cámara USB (fuente: usb).")
        return Fuente(cap, en_vivo=True, fps=fps)

    # USB / V4L2
    cap = cv2.VideoCapture(int(cfg.get("indice_usb", 0)))
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, ancho)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, alto)
    cap.set(cv2.CAP_PROP_FPS, fps)
    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    if not cap.isOpened():
        raise RuntimeError("No se pudo abrir la cámara USB %s" % cfg.get("indice_usb", 0))
    return Fuente(cap, en_vivo=True, fps=fps)
