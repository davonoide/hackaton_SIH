#!/usr/bin/env python3
"""Simula la señal de GPS de una patrulla para cualquier video.

Genera el CSV (t,lat,lon,rumbo,velocidad_kmh,hdop) que lee patrulla.py,
como si el auto hubiera recorrido una ruta real a velocidad constante. Así
los baches detectados en un video de internet aparecen sobre calles reales
en el mapa.

Para sacar los puntos de la ruta: en Google Maps da clic derecho sobre la
calle y toca las coordenadas (se copian). Pon 2 o más puntos sobre la calle,
en el orden del recorrido.

  python3 herramientas/simular_gps.py --video baches.mp4 \
      --ruta "19.4270,-99.1677;19.4300,-99.1590" --velocidad 30 --salida baches_gps.csv
"""

from __future__ import annotations

import argparse
import csv
import os
import random
import sys
from typing import List, Optional, Tuple

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sih.gps import desplazar, distancia_m, rumbo_entre  # noqa: E402

# Paseo de la Reforma (CDMX), del Ángel de la Independencia a la glorieta de Colón
# (hoy de las Mujeres que Luchan). Es una línea recta entre las dos glorietas, así
# que a media ruta puede despegarse unos metros de la avenida: para algo más fino,
# pasa tu propia ruta con varios puntos.
RUTA_POR_OMISION = "19.42700,-99.16771;19.43308,-99.15481"


def duracion_video(ruta: str) -> float:
    import cv2

    if not os.path.exists(ruta):
        raise SystemExit("No existe el archivo '%s' en %s.\nRevisa el nombre con: dir *.mp4" % (ruta, os.getcwd()))
    cap = cv2.VideoCapture(ruta)
    if not cap.isOpened():
        raise SystemExit("No se pudo abrir el video %s" % ruta)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    cuadros = cap.get(cv2.CAP_PROP_FRAME_COUNT)
    cap.release()
    return cuadros / fps


def leer_ruta(texto: str) -> List[Tuple[float, float]]:
    puntos = []
    for p in texto.replace("\n", ";").split(";"):
        p = p.strip()
        if p:
            lat, lon = (float(x) for x in p.split(","))
            puntos.append((lat, lon))
    if len(puntos) < 2:
        raise SystemExit("La ruta necesita al menos 2 puntos: \"lat,lon;lat,lon\"")
    return puntos


def posicion_en_ruta(puntos: List[Tuple[float, float]], s: float) -> Tuple[float, float, float]:
    """Punto a s metros desde el inicio de la ruta, con su rumbo."""
    for (a, b) in zip(puntos, puntos[1:]):
        largo = distancia_m(a[0], a[1], b[0], b[1])
        rumbo = rumbo_entre(a[0], a[1], b[0], b[1])
        if s <= largo or b == puntos[-1]:
            lat, lon = desplazar(a[0], a[1], rumbo, min(s, largo), 0.0)
            return lat, lon, rumbo
        s -= largo
    raise AssertionError("ruta vacía")


def generar_gps(salida: str, duracion_s: float, ruta: str = RUTA_POR_OMISION,
                velocidad_kmh: float = 30.0, hz: float = 1.0, ruido_m: float = 1.5,
                semilla: Optional[int] = 1) -> None:
    puntos = leer_ruta(ruta)
    largo_total = sum(distancia_m(a[0], a[1], b[0], b[1]) for a, b in zip(puntos, puntos[1:]))
    v = velocidad_kmh / 3.6
    if v * duracion_s > largo_total:
        print("Aviso: a %.0f km/h el video recorre %.0f m pero la ruta mide %.0f m; "
              "el auto se quedará en el último punto." % (velocidad_kmh, v * duracion_s, largo_total))

    rng = random.Random(semilla)
    en = ee = 0.0
    os.makedirs(os.path.dirname(os.path.abspath(salida)), exist_ok=True)
    with open(salida, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["t", "lat", "lon", "rumbo", "velocidad_kmh", "hdop"])
        n = int(duracion_s * hz) + 2
        for i in range(n):
            t = i / hz
            lat, lon, rumbo = posicion_en_ruta(puntos, v * t)
            # Error correlacionado en el tiempo, como el de un GPS real.
            en = 0.8 * en + rng.gauss(0, ruido_m * 0.6)
            ee = 0.8 * ee + rng.gauss(0, ruido_m * 0.6)
            lat, lon = desplazar(lat, lon, 0.0, en, ee)
            w.writerow(["%.2f" % t, "%.7f" % lat, "%.7f" % lon, "%.1f" % ((rumbo + rng.gauss(0, 1.0)) % 360),
                        "%.1f" % velocidad_kmh, "1.2"])
    print("GPS simulado: %d puntos, %.1f s, ruta de %.0f m -> %s" % (n, duracion_s, largo_total, salida))


def main() -> None:
    p = argparse.ArgumentParser(description="Simula el GPS de una patrulla para un video")
    p.add_argument("--video", help="video para tomar la duración")
    p.add_argument("--duracion", type=float, help="segundos (si no das --video)")
    p.add_argument("--ruta", default=RUTA_POR_OMISION, help='puntos "lat,lon;lat,lon;..." en orden')
    p.add_argument("--velocidad", type=float, default=30.0, help="km/h")
    p.add_argument("--hz", type=float, default=1.0, help="fixes por segundo (un GPS común da 1)")
    p.add_argument("--ruido", type=float, default=1.5, help="error típico en metros")
    p.add_argument("--salida", required=True)
    args = p.parse_args()

    if args.video:
        duracion = duracion_video(args.video)
    elif args.duracion:
        duracion = args.duracion
    else:
        raise SystemExit("Indica --video o --duracion")
    generar_gps(args.salida, duracion, args.ruta, args.velocidad, args.hz, args.ruido)


if __name__ == "__main__":
    main()
