#!/usr/bin/env python3
"""Convierte un GPX (de una app de GPS en el celular) al CSV que usa patrulla.py.

El CSV lleva t = segundos desde el inicio del video. Necesitas saber a qué
hora empezó el video; en la mayoría de los celulares sale con:
    ffprobe -v quiet -show_entries format_tags=creation_time video.mp4

Ejemplo:
    python3 herramientas/gpx_a_csv.py --gpx ruta.gpx --inicio-video 2026-11-28T20:05:03Z \
        --salida ruta_gps.csv
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import xml.etree.ElementTree as ET


def _fecha(texto: str) -> dt.datetime:
    t = dt.datetime.fromisoformat(texto.strip().replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--gpx", required=True)
    p.add_argument("--inicio-video", required=True,
                   help="hora de inicio del video, ISO 8601 (con zona; sin zona se asume UTC)")
    p.add_argument("--desfase", type=float, default=0.0, help="ajuste fino en segundos")
    p.add_argument("--salida", required=True)
    args = p.parse_args()

    inicio = _fecha(args.inicio_video)
    filas = []
    for pt in ET.parse(args.gpx).getroot().iter():
        if not pt.tag.endswith("trkpt"):
            continue
        tiempo = next((c.text for c in pt if c.tag.endswith("time")), None)
        if tiempo is None:
            continue
        t = (_fecha(tiempo) - inicio).total_seconds() + args.desfase
        vel = next((c.text for c in pt.iter() if c.tag.endswith("speed")), None)
        filas.append((t, float(pt.get("lat")), float(pt.get("lon")),
                      "%.1f" % (float(vel) * 3.6) if vel else ""))

    filas.sort()
    with open(args.salida, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["t", "lat", "lon", "rumbo", "velocidad_kmh"])
        for t, lat, lon, vel in filas:
            w.writerow(["%.2f" % t, "%.7f" % lat, "%.7f" % lon, "", vel])
    if filas:
        print("%d puntos, t de %.1f s a %.1f s respecto al inicio del video" % (len(filas), filas[0][0], filas[-1][0]))
        if filas[0][0] > 0 or filas[-1][0] < 0:
            print("OJO: el GPX no cubre el inicio del video; revisa la hora o la zona horaria.")


if __name__ == "__main__":
    main()
