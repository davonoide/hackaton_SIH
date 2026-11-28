#!/usr/bin/env python3
"""Compara los reportes de la patrulla contra la verdad del simulador
(o contra mediciones hechas a mano con cinta métrica en un CSV con el mismo formato:
id,lat,lon,area_m2,largo_m,ancho_m)."""

from __future__ import annotations

import argparse
import csv
import json
import os
import statistics
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sih.gps import distancia_m  # noqa: E402


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--carpeta", default="sim")
    p.add_argument("--verdad", help="CSV de verdad (por omisión <carpeta>/verdad.csv)")
    p.add_argument("--reportes", help="JSONL (por omisión <carpeta>/salida/reportes.jsonl)")
    p.add_argument("--radio", type=float, default=10.0, help="distancia máxima para emparejar (m)")
    args = p.parse_args()

    ruta_v = args.verdad or os.path.join(args.carpeta, "verdad.csv")
    ruta_r = args.reportes or os.path.join(args.carpeta, "salida", "reportes.jsonl")
    with open(ruta_v, newline="") as f:
        verdad = list(csv.DictReader(f))
    with open(ruta_r) as f:
        reportes = [json.loads(l) for l in f if l.strip()]
    reportes = [r for r in reportes if r.get("lat") is not None]

    usados = set()
    filas, err_area, err_pos, err_largo = [], [], [], []
    for v in verdad:
        lat, lon = float(v["lat"]), float(v["lon"])
        cand = [(distancia_m(lat, lon, r["lat"], r["lon"]), i) for i, r in enumerate(reportes) if i not in usados]
        cand = [c for c in cand if c[0] <= args.radio]
        if not cand:
            filas.append((v["id"], float(v["area_m2"]), None, None, None, None, None))
            continue
        d, i = min(cand)
        usados.add(i)
        r = reportes[i]
        ea = (r["area_m2"] - float(v["area_m2"])) / float(v["area_m2"]) * 100
        el = (r["largo_m"] - float(v["largo_m"])) / float(v["largo_m"]) * 100
        err_area.append(abs(ea))
        err_largo.append(abs(el))
        err_pos.append(d)
        filas.append((v["id"], float(v["area_m2"]), r["area_m2"], ea, el, d, r["severidad"]))

    print("%-4s %10s %10s %9s %9s %8s  %s" % ("id", "área real", "medida", "err área", "err largo",
                                            "err pos", "severidad"))
    for fid, ar, am, ea, el, d, sev in filas:
        if am is None:
            print("%-4s %9.3f  %10s   NO DETECTADO" % (fid, ar, "-"))
        else:
            print("%-4s %9.3f  %9.3f  %+8.1f%% %+8.1f%% %6.1f m  %s" % (fid, ar, am, ea, el, d, sev))
    print()
    print("Detectados: %d de %d   (reportes sin pareja / falsos positivos: %d)"
          % (len(err_pos), len(verdad), len(reportes) - len(usados)))
    if err_area:
        print("Error de área:  mediana %.1f%%, máximo %.1f%%" % (statistics.median(err_area), max(err_area)))
        print("Error de largo: mediana %.1f%%, máximo %.1f%%" % (statistics.median(err_largo), max(err_largo)))
        print("Error de posición: mediana %.1f m, máximo %.1f m" % (statistics.median(err_pos), max(err_pos)))


if __name__ == "__main__":
    main()
