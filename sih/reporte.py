"""Construcción de reportes y envío al servidor con cola local.

Las patrullas no siempre tienen datos móviles. Cada reporte se guarda
primero en disco (datos/reportes.jsonl + fotos) y se envía en segundo
plano; si el servidor no responde queda en datos/pendientes.jsonl y se
reintenta solo.
"""

from __future__ import annotations

import base64
import datetime as dt
import json
import logging
import os
import queue
import threading
import time
import urllib.error
import urllib.request
import uuid
from typing import Dict, List, Optional

import cv2
import numpy as np

from .agregador import ReporteBache
from .geometria import evidencia_cenital
from .severidad import clasificar

log = logging.getLogger(__name__)


def _jpg_b64(img: Optional[np.ndarray], calidad: int = 80) -> Optional[str]:
    if img is None:
        return None
    ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), calidad])
    return base64.b64encode(buf.tobytes()).decode("ascii") if ok else None


def recorte_camara(cuadro: np.ndarray, poligono_px: np.ndarray, margen: float = 0.6,
                   ancho_max: int = 640) -> np.ndarray:
    """Recorte del cuadro alrededor del bache, con el contorno dibujado.

    Solo se guarda la zona del pavimento: no se almacenan caras ni placas.
    """
    h, w = cuadro.shape[:2]
    x, y, bw, bh = cv2.boundingRect(poligono_px.astype(np.int32))
    mx, my = int(bw * margen) + 20, int(bh * margen) + 20
    x0, y0 = max(0, x - mx), max(0, y - my)
    x1, y1 = min(w, x + bw + mx), min(h, y + bh + my)
    img = cuadro[y0:y1, x0:x1].copy()
    cv2.polylines(img, [(poligono_px - [x0, y0]).astype(np.int32)], True, (0, 220, 255), 2, cv2.LINE_AA)
    if img.shape[1] > ancho_max:
        esc = ancho_max / img.shape[1]
        img = cv2.resize(img, (ancho_max, int(img.shape[0] * esc)))
    return img


def construir_payload(rep: ReporteBache, patrulla_id: str, H: np.ndarray,
                      cfg_severidad: Optional[Dict] = None) -> Dict:
    if rep.t > 1e9:  # tiempo real (unix); en videos de prueba t es relativo
        fecha = dt.datetime.fromtimestamp(rep.t).astimezone()
    else:
        fecha = dt.datetime.now().astimezone()
    foto = cenital = None
    if rep.cuadro is not None and rep.poligono_px is not None:
        foto = recorte_camara(rep.cuadro, rep.poligono_px)
        if rep.medicion is not None:
            cenital = evidencia_cenital(rep.cuadro, H, rep.medicion)
    return {
        "id": str(uuid.uuid4()),
        "patrulla_id": patrulla_id,
        "fecha": fecha.isoformat(timespec="seconds"),
        "lat": rep.lat,
        "lon": rep.lon,
        "area_m2": round(rep.area_m2, 4),
        "largo_m": round(rep.largo_m, 3),
        "ancho_m": round(rep.ancho_m, 3),
        "distancia_m": round(rep.distancia_m, 2),
        "severidad": clasificar(rep.area_m2, rep.largo_m, cfg_severidad),
        "confianza": round(rep.confianza, 3),
        "observaciones": rep.observaciones,
        "hdop": rep.hdop,
        "imagen_jpg_b64": _jpg_b64(foto),
        "cenital_jpg_b64": _jpg_b64(cenital),
    }


class Emisor:
    """Guarda cada reporte en disco y lo manda al servidor en segundo plano."""

    def __init__(self, carpeta: str, servidor_url: str = "", timeout_s: float = 5.0,
                 reintentar_cada_s: float = 30.0, token: str = ""):
        self.carpeta = carpeta
        self.evidencia = os.path.join(carpeta, "evidencia")
        os.makedirs(self.evidencia, exist_ok=True)
        self.ruta_reportes = os.path.join(carpeta, "reportes.jsonl")
        self.ruta_pendientes = os.path.join(carpeta, "pendientes.jsonl")
        self.url = servidor_url.rstrip("/") if servidor_url else ""
        self.token = token
        self.timeout = timeout_s
        self.reintentar = reintentar_cada_s
        self._cola: "queue.Queue[Optional[Dict]]" = queue.Queue()
        self._lock = threading.Lock()
        self.enviados = 0
        self.guardados = 0
        self._hilo = threading.Thread(target=self._trabajar, daemon=True)
        self._hilo.start()

    def enviar(self, payload: Dict) -> None:
        self._guardar_local(payload)
        if self.url:
            self._cola.put(payload)

    def _guardar_local(self, payload: Dict) -> None:
        registro = {k: v for k, v in payload.items() if not k.endswith("_b64")}
        for clave, sufijo in (("imagen_jpg_b64", "foto"), ("cenital_jpg_b64", "cenital")):
            if payload.get(clave):
                ruta = os.path.join(self.evidencia, "%s_%s.jpg" % (payload["id"], sufijo))
                with open(ruta, "wb") as f:
                    f.write(base64.b64decode(payload[clave]))
                registro[sufijo] = ruta
        with self._lock, open(self.ruta_reportes, "a", encoding="utf-8") as f:
            f.write(json.dumps(registro, ensure_ascii=False) + "\n")
        self.guardados += 1

    def _post(self, payload: Dict) -> bool:
        datos = json.dumps(payload).encode("utf-8")
        encabezados = {"Content-Type": "application/json", "User-Agent": "Bachenator-patrulla"}
        if self.token:
            encabezados["X-Token"] = self.token
        req = urllib.request.Request(self.url + "/api/detecciones", data=datos, method="POST",
                                     headers=encabezados)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return 200 <= r.status < 300
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                log.error("El servidor rechazó el token (X-Token); revisa reporte.token en la config")
                return False
            if 400 <= e.code < 500:
                log.error("El servidor rechazó el reporte %s (%s); no se reintentará",
                          payload.get("id"), e.code)
                return True  # error del dato, reintentar no ayuda
            return False
        except (urllib.error.URLError, OSError):
            return False

    def _a_pendientes(self, payload: Dict) -> None:
        with self._lock, open(self.ruta_pendientes, "a", encoding="utf-8") as f:
            f.write(json.dumps(payload) + "\n")

    def _reintentar_pendientes(self) -> None:
        with self._lock:
            if not os.path.exists(self.ruta_pendientes):
                return
            with open(self.ruta_pendientes, encoding="utf-8") as f:
                pendientes = [json.loads(l) for l in f if l.strip()]
            os.remove(self.ruta_pendientes)
        fallidos: List[Dict] = []
        for p in pendientes:
            if fallidos or not self._post(p):   # si uno falla, ya no se insiste
                fallidos.append(p)
            else:
                self.enviados += 1
        for p in fallidos:
            self._a_pendientes(p)
        if pendientes:
            log.info("Pendientes reenviados: %d, siguen en cola: %d",
                     len(pendientes) - len(fallidos), len(fallidos))

    def _trabajar(self) -> None:
        ultimo_reintento = 0.0
        while True:
            try:
                payload = self._cola.get(timeout=1.0)
            except queue.Empty:
                payload = None
            if payload is not None:
                if self._post(payload):
                    self.enviados += 1
                else:
                    log.warning("Sin conexión con el servidor; reporte %s en cola", payload["id"])
                    self._a_pendientes(payload)
                self._cola.task_done()
            if self.url and time.time() - ultimo_reintento > self.reintentar:
                ultimo_reintento = time.time()
                self._reintentar_pendientes()

    def esperar(self, timeout_s: float = 30.0) -> None:
        """Espera a que se vacíe la cola (al terminar un video)."""
        fin = time.time() + timeout_s
        while self._cola.unfinished_tasks and time.time() < fin:
            time.sleep(0.1)
