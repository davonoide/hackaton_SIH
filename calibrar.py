#!/usr/bin/env python3
"""Calibración táctil de la cámara con 4 puntos en el piso.

Procedimiento (patrulla estacionada en piso plano):
  1. Marca en el piso un rectángulo de medidas conocidas frente a la unidad
     (con cinta o gis; por omisión 2 m de ancho x 4 m de largo).
  2. Mide la DISTANCIA desde el punto del piso justo debajo de la cámara
     hasta el borde CERCANO del rectángulo.
  3. Corre:  python3 calibrar.py --distancia 3.0
  4. En la pantalla touch toca las 4 esquinas (en cualquier orden). Puedes
     arrastrarlas para afinarlas; aparece una lupa mientras arrastras.
  5. Revisa la rejilla de 1 m: debe "acostarse" sobre el piso y seguir las
     líneas del carril. Con [Cenital] ves la vista desde arriba.
  6. Toca [Guardar].

Teclas (si hay teclado): espacio=congelar, r=reiniciar, v=cenital, g=guardar, q=salir.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import time
from typing import List, Optional, Tuple

import cv2
import numpy as np

from sih.camara import abrir_camara
from sih.config import cargar_config
from sih.geometria import Calibracion, lineas_rejilla, ordenar_esquinas, vista_cenital

VENTANA = "Bacheneitor - Calibracion"
ALTO_BARRA = 90
RADIO_TOQUE = 45
NOMBRES = ["lejos izq", "lejos der", "cerca der", "cerca izq"]


class Calibrador:
    def __init__(self, args, cfg):
        self.args = args
        self.cfg = cfg
        self.salida = args.salida or cfg["calibracion"]["archivo"]
        self.puntos: List[List[float]] = []
        self.arrastrando: Optional[int] = None
        self.congelado: Optional[np.ndarray] = None
        self.cenital = False
        self.mensaje = ""
        self.mensaje_hasta = 0.0
        self.salir = False
        self.cuadro: Optional[np.ndarray] = None
        self.botones: List[Tuple[str, Tuple[int, int, int, int]]] = []

        self.fuente = None
        if args.imagen:
            img = cv2.imread(args.imagen)
            if img is None:
                sys.exit("No se pudo leer la imagen %s" % args.imagen)
            self.congelado = img
        else:
            self.fuente = abrir_camara(cfg["camara"], args.video)

    # ------------------------------------------------------------------ util
    def avisar(self, texto: str, segundos: float = 3.0) -> None:
        self.mensaje, self.mensaje_hasta = texto, time.time() + segundos

    def calibracion(self) -> Optional[Calibracion]:
        if len(self.puntos) != 4 or self.cuadro is None:
            return None
        h, w = self.cuadro.shape[:2]
        try:
            return Calibracion.desde_puntos(self.puntos, (w, h), self.args.ancho, self.args.largo,
                                            self.args.distancia, self.args.desplazamiento)
        except cv2.error:
            return None

    # --------------------------------------------------------------- eventos
    def al_tocar(self, evento, x, y, _flags, _param) -> None:
        if self.cuadro is None:
            return
        h, w = self.cuadro.shape[:2]
        if evento == cv2.EVENT_LBUTTONDOWN:
            if y >= h:
                for nombre, (x0, y0, x1, y1) in self.botones:
                    if x0 <= x <= x1 and y0 <= y <= y1:
                        self.accion(nombre)
                return
            if self.cenital:
                return
            cercano = self._punto_cercano(x, y)
            if cercano is not None:
                self.arrastrando = cercano
            elif len(self.puntos) < 4:
                if self.congelado is None:
                    self.congelado = self.cuadro.copy()  # congela al primer toque
                self.puntos.append([float(x), float(y)])
                self.arrastrando = len(self.puntos) - 1
        elif evento == cv2.EVENT_MOUSEMOVE and self.arrastrando is not None:
            self.puntos[self.arrastrando] = [float(np.clip(x, 0, w - 1)), float(np.clip(y, 0, h - 1))]
        elif evento == cv2.EVENT_LBUTTONUP:
            self.arrastrando = None

    def _punto_cercano(self, x, y) -> Optional[int]:
        mejor, dmin = None, RADIO_TOQUE
        for i, (px, py) in enumerate(self.puntos):
            d = np.hypot(px - x, py - y)
            if d < dmin:
                mejor, dmin = i, d
        return mejor

    def accion(self, nombre: str) -> None:
        if nombre in ("Congelar", "En vivo"):
            if self.congelado is not None and self.fuente is not None:
                self.congelado = None
            elif self.cuadro is not None:
                self.congelado = self.cuadro.copy()
        elif nombre == "Reiniciar":
            self.puntos, self.cenital = [], False
            if self.fuente is not None:
                self.congelado = None
        elif nombre == "Cenital":
            if self.calibracion() is None:
                self.avisar("Primero marca las 4 esquinas")
            else:
                self.cenital = not self.cenital
        elif nombre == "Guardar":
            self.guardar()
        elif nombre == "Salir":
            self.salir = True

    def guardar(self) -> None:
        cal = self.calibracion()
        if cal is None:
            self.avisar("Faltan puntos: marca las 4 esquinas")
            return
        os.makedirs(os.path.dirname(self.salida) or ".", exist_ok=True)
        cal.guardar(self.salida)
        base = os.path.splitext(self.salida)[0]
        cv2.imwrite(base + ".jpg", self.cuadro)
        self.avisar("Guardado en %s" % self.salida, 4)
        logging.info("Calibración guardada en %s", self.salida)

    # ----------------------------------------------------------------- dibujo
    def dibujar(self) -> np.ndarray:
        img = self.cuadro.copy()
        h, w = img.shape[:2]
        cal = self.calibracion()

        if self.cenital and cal is not None:
            alto_m = self.args.distancia + self.args.largo + 8
            bev = vista_cenital(self.cuadro, cal.H, (-4.0, 4.0), (max(0.5, self.args.distancia - 1), alto_m),
                                px_por_m=min(w / 8.0, h / (alto_m - self.args.distancia + 1)))
            img[:] = 30
            esc = min(w / bev.shape[1], h / bev.shape[0])
            bev = cv2.resize(bev, (int(bev.shape[1] * esc), int(bev.shape[0] * esc)))
            ox, oy = (w - bev.shape[1]) // 2, (h - bev.shape[0]) // 2
            img[oy:oy + bev.shape[0], ox:ox + bev.shape[1]] = bev
            self._texto(img, "Vista cenital: el rectangulo debe verse recto y las lineas paralelas")
        else:
            if cal is not None:
                for p, q in lineas_rejilla(cal.H_inv, (-3, 3),
                                           (max(0.5, self.args.distancia - 2), self.args.distancia + 12)):
                    cv2.line(img, p, q, (255, 200, 0), 1, cv2.LINE_AA)
            if len(self.puntos) >= 2:
                orden = ordenar_esquinas(self.puntos) if len(self.puntos) == 4 else np.array(self.puntos)
                cv2.polylines(img, [orden.astype(np.int32)], len(self.puntos) == 4,
                              (0, 255, 0), 2, cv2.LINE_AA)
            etiquetas = {}
            if len(self.puntos) == 4:
                orden = ordenar_esquinas(self.puntos)
                for i, p in enumerate(self.puntos):
                    j = int(np.argmin(np.hypot(*(orden - np.array(p)).T)))
                    etiquetas[i] = NOMBRES[j]
            for i, (px, py) in enumerate(self.puntos):
                color = (0, 0, 255) if i == self.arrastrando else (0, 255, 255)
                cv2.circle(img, (int(px), int(py)), 14, color, 2, cv2.LINE_AA)
                cv2.circle(img, (int(px), int(py)), 2, color, -1)
                cv2.putText(img, etiquetas.get(i, str(i + 1)), (int(px) + 16, int(py) - 12),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.6, color, 2, cv2.LINE_AA)
            if self.arrastrando is not None:
                self._lupa(img, self.puntos[self.arrastrando])

            if len(self.puntos) < 4:
                self._texto(img, "Toca la esquina %d de 4 del rectangulo (%.1f x %.1f m)"
                            % (len(self.puntos) + 1, self.args.ancho, self.args.largo))
            else:
                self._texto(img, "Revisa que la rejilla de 1 m siga el piso. Arrastra para ajustar.")

        if self.mensaje and time.time() < self.mensaje_hasta:
            self._texto(img, self.mensaje, abajo=True)
        return np.vstack([img, self._barra(w)])

    def _texto(self, img, texto, abajo=False) -> None:
        h, w = img.shape[:2]
        y0 = h - 50 if abajo else 0
        cv2.rectangle(img, (0, y0), (w, y0 + 50), (0, 0, 0), -1)
        cv2.putText(img, texto, (15, y0 + 33), cv2.FONT_HERSHEY_SIMPLEX, 0.8,
                    (255, 255, 255), 2, cv2.LINE_AA)

    def _lupa(self, img, punto) -> None:
        h, w = img.shape[:2]
        r, zoom = 40, 4
        x, y = int(punto[0]), int(punto[1])
        base = cv2.copyMakeBorder(self.cuadro, r, r, r, r, cv2.BORDER_CONSTANT)
        recorte = base[y:y + 2 * r, x:x + 2 * r]
        lupa = cv2.resize(recorte, (2 * r * zoom, 2 * r * zoom), interpolation=cv2.INTER_NEAREST)
        c = r * zoom
        cv2.line(lupa, (c, 0), (c, 2 * c), (0, 0, 255), 1)
        cv2.line(lupa, (0, c), (2 * c, c), (0, 0, 255), 1)
        cv2.rectangle(lupa, (0, 0), (2 * c - 1, 2 * c - 1), (255, 255, 255), 2)
        ox = 10 if x > w / 2 else w - 2 * c - 10   # del lado contrario al dedo
        oy = 60
        if oy + 2 * c <= h and 0 <= ox:
            img[oy:oy + 2 * c, ox:ox + 2 * c] = lupa

    def _barra(self, w: int) -> np.ndarray:
        barra = np.full((ALTO_BARRA, w, 3), 40, np.uint8)
        nombres = ["En vivo" if (self.congelado is not None and self.fuente is not None) else "Congelar",
                   "Reiniciar", "Cenital", "Guardar", "Salir"]
        n, margen = len(nombres), 10
        ancho_b = (w - margen * (n + 1)) // n
        self.botones = []
        alto = self.cuadro.shape[0]
        for i, nombre in enumerate(nombres):
            x0 = margen + i * (ancho_b + margen)
            x1 = x0 + ancho_b
            color = (60, 140, 60) if nombre == "Guardar" else (90, 90, 90)
            cv2.rectangle(barra, (x0, 12), (x1, ALTO_BARRA - 12), color, -1)
            (tw, th), _ = cv2.getTextSize(nombre, cv2.FONT_HERSHEY_SIMPLEX, 0.9, 2)
            cv2.putText(barra, nombre, (x0 + (ancho_b - tw) // 2, ALTO_BARRA // 2 + th // 2),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.9, (255, 255, 255), 2, cv2.LINE_AA)
            self.botones.append((nombre, (x0, alto + 12, x1, alto + ALTO_BARRA - 12)))
        return barra

    # ------------------------------------------------------------------ ciclo
    def correr(self) -> None:
        cv2.namedWindow(VENTANA, cv2.WINDOW_NORMAL)
        if self.cfg["pantalla"].get("pantalla_completa"):
            cv2.setWindowProperty(VENTANA, cv2.WND_PROP_FULLSCREEN, cv2.WINDOW_FULLSCREEN)
        cv2.setMouseCallback(VENTANA, self.al_tocar)
        while not self.salir:
            if self.congelado is not None:
                self.cuadro = self.congelado
            else:
                ok, cuadro, _ = self.fuente.leer()
                if not ok:
                    self.avisar("Sin video de la camara")
                    time.sleep(0.05)
                    if self.cuadro is None:
                        continue
                else:
                    self.cuadro = cuadro
            cv2.imshow(VENTANA, self.dibujar())
            tecla = cv2.waitKey(15) & 0xFF
            atajos = {ord(" "): "Congelar", ord("r"): "Reiniciar", ord("v"): "Cenital",
                      ord("g"): "Guardar", ord("q"): "Salir", 27: "Salir"}
            if tecla in atajos:
                self.accion(atajos[tecla])
        if self.fuente is not None:
            self.fuente.cerrar()
        cv2.destroyAllWindows()


def calibrar_sin_pantalla(args, cfg) -> None:
    """Calibra con puntos dados por línea de comandos: "u1,v1;u2,v2;u3,v3;u4,v4"."""
    pts = [[float(c) for c in p.split(",")] for p in args.puntos.split(";")]
    if len(pts) != 4:
        sys.exit("--puntos necesita exactamente 4 puntos")
    if args.imagen:
        img = cv2.imread(args.imagen)
        tam = (img.shape[1], img.shape[0])
    else:
        tam = (int(cfg["camara"]["ancho"]), int(cfg["camara"]["alto"]))
    cal = Calibracion.desde_puntos(pts, tam, args.ancho, args.largo, args.distancia, args.desplazamiento)
    salida = args.salida or cfg["calibracion"]["archivo"]
    os.makedirs(os.path.dirname(salida) or ".", exist_ok=True)
    cal.guardar(salida)
    print("Calibración guardada en", salida)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    p = argparse.ArgumentParser(description="Calibración táctil de 4 puntos")
    p.add_argument("--config", default="config/patrulla.yaml")
    p.add_argument("--ancho", type=float, default=2.0, help="ancho del rectángulo (m, lateral)")
    p.add_argument("--largo", type=float, default=4.0, help="largo del rectángulo (m, hacia adelante)")
    p.add_argument("--distancia", type=float, required=True,
                   help="del punto bajo la cámara al borde cercano del rectángulo (m)")
    p.add_argument("--desplazamiento", type=float, default=0.0,
                   help="corrimiento lateral del centro del rectángulo (m, + a la derecha)")
    p.add_argument("--imagen", help="usar una foto en lugar de la cámara")
    p.add_argument("--video", help="usar un video en lugar de la cámara")
    p.add_argument("--puntos", help='sin pantalla: "u1,v1;u2,v2;u3,v3;u4,v4"')
    p.add_argument("--salida", help="ruta del JSON (por omisión la de la config)")
    p.add_argument("--ventana", action="store_true", help="no usar pantalla completa")
    args = p.parse_args()

    cfg = cargar_config(args.config)
    if args.ventana:
        cfg["pantalla"]["pantalla_completa"] = False
    if args.puntos:
        calibrar_sin_pantalla(args, cfg)
    else:
        Calibrador(args, cfg).correr()


if __name__ == "__main__":
    main()
