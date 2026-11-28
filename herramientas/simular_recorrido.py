#!/usr/bin/env python3
"""Genera un recorrido simulado: video, log de GPS, calibración y "verdad".

La cámara virtual va montada a cierta altura e inclinación sobre un auto que
avanza en línea recta. Los baches tienen tamaño y posición conocidos, así que
al final se puede medir el error del sistema con herramientas/evaluar.py.

  python3 herramientas/simular_recorrido.py --carpeta sim
  python3 patrulla.py --config sim/patrulla_sim.yaml --detector simulado --sin-pantalla --sin-servidor
  python3 herramientas/evaluar.py --carpeta sim
"""

from __future__ import annotations

import argparse
import csv
import math
import os
import sys

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sih.camara_virtual import CamaraVirtual  # noqa: E402
from sih.geometria import Calibracion, puntos_piso_rectangulo  # noqa: E402
from sih.gps import desplazar  # noqa: E402

CARRIL = 1.75     # medio carril (m)


def _ruido(a: np.ndarray, b: np.ndarray, semilla: float = 0.0) -> np.ndarray:
    """Ruido pseudoaleatorio determinista en [0, 1) a partir de celdas enteras."""
    v = np.sin(a * 12.9898 + b * 78.233 + semilla) * 43758.5453
    return v - np.floor(v)


def generar_baches(rng: np.random.Generator, n: int, y_inicio: float, separacion: float):
    baches = []
    y = y_inicio
    for i in range(n):
        y += separacion * rng.uniform(0.8, 1.3)
        a = rng.uniform(0.15, 0.55)    # semieje lateral
        b = rng.uniform(0.15, 0.55)    # semieje longitudinal
        baches.append({"id": i + 1, "x": rng.uniform(-1.3, 1.3), "y": y, "a": a, "b": b,
                       "k": rng.uniform(0.05, 0.2), "phi": rng.uniform(0, 2 * math.pi)})
    return baches


def area_real(bache) -> float:
    # r(θ) = 1 + k·sin(3θ+φ) sobre una elipse de semiejes a, b.
    return math.pi * bache["a"] * bache["b"] * (1 + bache["k"] ** 2 / 2)


def contorno_real(bache, n: int = 180) -> np.ndarray:
    th = np.linspace(0, 2 * math.pi, n, endpoint=False)
    r = 1 + bache["k"] * np.sin(3 * th + bache["phi"])
    return np.stack([bache["x"] + bache["a"] * r * np.cos(th),
                     bache["y"] + bache["b"] * r * np.sin(th)], axis=1).astype(np.float32)


class Escena:
    def __init__(self, cam: CamaraVirtual, baches, cinta=None):
        self.cam = cam
        self.baches = baches
        self.cinta = cinta
        uu, vv = np.meshgrid(np.arange(cam.ancho) + 0.5, np.arange(cam.alto) + 0.5)
        X, Y, ok = cam.imagen_a_piso(uu, vv)
        ok &= Y < 400
        self.ok = ok
        self.X = X[ok]
        self.Yrel = Y[ok]

    def render(self, s: float, lateral: float = 0.0) -> np.ndarray:
        """s: metros avanzados. lateral: corrimiento del auto respecto al centro del carril."""
        cam = self.cam
        img = np.empty((cam.alto, cam.ancho, 3), np.uint8)
        img[:] = (205, 185, 165)                          # cielo
        X, Yw = self.X + lateral, self.Yrel + s

        gris = 100 + 22 * _ruido(np.floor(X * 30), np.floor(Yw * 30))
        gris += 10 * (_ruido(np.floor(X * 2), np.floor(Yw * 2), 3.1) - 0.5)
        fuera = np.abs(X) > 2 * CARRIL + 1.5
        gris[fuera] = 150 + 15 * _ruido(np.floor(X[fuera] * 10), np.floor(Yw[fuera] * 10), 7.7)
        linea_centro = (np.abs(X + CARRIL) < 0.06) & ((Yw % 8.0) < 4.0)
        linea_borde = np.abs(X - CARRIL) < 0.06
        gris[linea_centro | linea_borde] = 215

        if self.cinta is not None:
            x0, x1, y0, y1, g = self.cinta
            borde = (((np.abs(X - x0) < g) | (np.abs(X - x1) < g)) & (Yw > y0 - g) & (Yw < y1 + g)) | \
                    (((np.abs(Yw - y0) < g) | (np.abs(Yw - y1) < g)) & (X > x0 - g) & (X < x1 + g))
            gris[borde] = 245

        for b in self.baches:
            sel = (np.abs(X - b["x"]) < b["a"] * 1.3) & (np.abs(Yw - b["y"]) < b["b"] * 1.3)
            if not np.any(sel):
                continue
            dx = (X[sel] - b["x"]) / b["a"]
            dy = (Yw[sel] - b["y"]) / b["b"]
            th = np.arctan2(dy, dx)
            rho = np.hypot(dx, dy)
            limite = 1 + b["k"] * np.sin(3 * th + b["phi"])
            dentro = rho < limite
            valores = gris[sel]
            fondo = 38 + 22 * _ruido(np.floor(X[sel] * 40), np.floor(Yw[sel] * 40), 1.3)
            valores[dentro] = fondo[dentro] + 12 * (rho[dentro] / limite[dentro])
            gris[sel] = valores

        piso = np.clip(gris, 0, 255)
        img[self.ok] = np.stack([piso + 3, piso, piso - 3], axis=1).clip(0, 255).astype(np.uint8)
        img = cv2.GaussianBlur(img, (3, 3), 0)
        ruido = np.random.default_rng(int(s * 1000)).normal(0, 3, img.shape)
        return np.clip(img + ruido, 0, 255).astype(np.uint8)


def main() -> None:
    p = argparse.ArgumentParser(description="Simulador de recorrido con baches")
    p.add_argument("--carpeta", default="sim")
    # Por omisión: Paseo de la Reforma (CDMX), saliendo de la glorieta del Ángel
    # hacia la de Colón, para que los baches caigan sobre la avenida en el mapa.
    p.add_argument("--lat", type=float, default=19.427241, help="inicio del recorrido")
    p.add_argument("--lon", type=float, default=-99.167198)
    p.add_argument("--rumbo", type=float, default=63.4, help="dirección de la calle (grados)")
    p.add_argument("--velocidad", type=float, default=30.0, help="km/h")
    p.add_argument("--baches", type=int, default=8)
    p.add_argument("--fps", type=int, default=15)
    p.add_argument("--altura", type=float, default=1.30, help="altura de la cámara (m)")
    p.add_argument("--inclinacion", type=float, default=12.0, help="grados hacia abajo")
    p.add_argument("--ruido-gps", type=float, default=1.5, help="error típico del GPS (m)")
    p.add_argument("--semilla", type=int, default=7, help="define dónde quedan los baches")
    p.add_argument("--semilla-gps", type=int, help="define el error del GPS (otra patrulla = otra semilla)")
    p.add_argument("--lateral", type=float, default=0.0,
                   help="corrimiento del auto dentro del carril (m, + derecha)")
    p.add_argument("--patrulla", default="SIM-01", help="identificador de la patrulla")
    args = p.parse_args()

    os.makedirs(args.carpeta, exist_ok=True)
    rng = np.random.default_rng(args.semilla)
    rng_gps = np.random.default_rng(args.semilla_gps if args.semilla_gps is not None else args.semilla + 1000)
    cam = CamaraVirtual(altura_m=args.altura, inclinacion_deg=args.inclinacion)
    baches = generar_baches(rng, args.baches, 15.0, 14.0)

    # 1) Calibración: cinta de 2 x 4 m a 3 m de la cámara, como en la vida real.
    ancho_c, largo_c, dist_c = 2.0, 4.0, 3.0
    piso = puntos_piso_rectangulo(ancho_c, largo_c, dist_c)
    u, v, _ = cam.piso_a_imagen(piso[:, 0], piso[:, 1])
    cal = Calibracion.desde_puntos(np.stack([u, v], 1), (cam.ancho, cam.alto), ancho_c, largo_c, dist_c)
    cal.guardar(os.path.join(args.carpeta, "calibracion.json"))
    escena_cal = Escena(cam, [], cinta=(-1.0, 1.0, dist_c, dist_c + largo_c, 0.03))
    cv2.imwrite(os.path.join(args.carpeta, "calibracion_piso.jpg"), escena_cal.render(0.0))

    # 2) Video del recorrido.
    v_ms = args.velocidad / 3.6
    duracion = (baches[-1]["y"] + 5) / v_ms
    n = int(duracion * args.fps)
    ruta_video = os.path.join(args.carpeta, "recorrido.mp4")
    escritor = cv2.VideoWriter(ruta_video, cv2.VideoWriter_fourcc(*"mp4v"), args.fps, (cam.ancho, cam.alto))
    escena = Escena(cam, baches)
    print("Renderizando %d cuadros..." % n)
    for i in range(n):
        escritor.write(escena.render(v_ms * i / args.fps, args.lateral))
        if i % 50 == 0:
            print("  %d/%d" % (i, n))
    escritor.release()

    # 3) GPS a 1 Hz con error correlacionado (como un GPS real).
    with open(os.path.join(args.carpeta, "recorrido_gps.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["t", "lat", "lon", "rumbo", "velocidad_kmh", "hdop"])
        en, ee = 0.0, 0.0
        for t in range(int(duracion) + 2):
            en = 0.8 * en + rng_gps.normal(0, args.ruido_gps * 0.6)
            ee = 0.8 * ee + rng_gps.normal(0, args.ruido_gps * 0.6)
            lat, lon = desplazar(args.lat, args.lon, args.rumbo, v_ms * t, args.lateral)
            lat, lon = desplazar(lat, lon, 0.0, en, ee)
            w.writerow([t, "%.7f" % lat, "%.7f" % lon, "%.1f" % (args.rumbo + rng_gps.normal(0, 1.0)),
                        "%.1f" % args.velocidad, "1.1"])

    # 4) Verdad de campo.
    with open(os.path.join(args.carpeta, "verdad.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "lat", "lon", "x_m", "y_m", "area_m2", "largo_m", "ancho_m"])
        for b in baches:
            lat, lon = desplazar(args.lat, args.lon, args.rumbo, b["y"], b["x"])
            (_, _), (l1, l2), _ = cv2.minAreaRect(contorno_real(b))
            w.writerow([b["id"], "%.7f" % lat, "%.7f" % lon, "%.2f" % b["x"], "%.2f" % b["y"],
                        "%.4f" % area_real(b), "%.3f" % max(l1, l2), "%.3f" % min(l1, l2)])

    # 5) Configuración lista para correr la patrulla con este recorrido.
    c = args.carpeta
    with open(os.path.join(c, "patrulla_sim.yaml"), "w") as f:
        f.write(
            "patrulla_id: %s\n"
            "camara: {fuente: archivo, archivo: %s/recorrido.mp4}\n"
            "gps: {fuente: csv, archivo_csv: %s/recorrido_gps.csv}\n"
            "calibracion: {archivo: %s/calibracion.json}\n"
            "reporte: {servidor_url: 'http://127.0.0.1:8000', carpeta_salida: %s/salida}\n"
            "pantalla: {mostrar: false}\n" % (args.patrulla, c, c, c, c))
    print("Listo. Archivos en %s/ (video de %.1f s, %d baches)" % (c, duracion, len(baches)))


if __name__ == "__main__":
    main()
