#!/usr/bin/env python3
"""Entrena el modelo de segmentación de baches (laptop con GPU o Google Colab).

1. Descarga uno o varios datasets de segmentación de baches de Roboflow Universe
   en formato "YOLOv8"/"YOLO11" (segmentation). Busca "pothole segmentation".
2. Si puedes, agrega fotos propias de calles de tu ciudad y etiqueta también
   topes, coladeras y parches como clases aparte: así el modelo aprende a NO
   confundirlos con baches.
3. Corre:
     python3 herramientas/entrenar.py --datos datasets/baches/data.yaml
4. El mejor modelo queda en modelos/baches-seg.pt. Cópialo a la Jetson y
   expórtalo ahí a TensorRT (ver README).
"""

from __future__ import annotations

import argparse
import os
import shutil


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--datos", required=True, help="data.yaml del dataset")
    p.add_argument("--modelo", default="yolo11n-seg.pt", help="modelo base (n = el más ligero, ideal para Nano)")
    p.add_argument("--epocas", type=int, default=100)
    p.add_argument("--imgsz", type=int, default=640)
    p.add_argument("--lote", type=int, default=16)
    p.add_argument("--salida", default="modelos/baches-seg.pt")
    args = p.parse_args()

    from ultralytics import YOLO

    modelo = YOLO(args.modelo)
    res = modelo.train(data=args.datos, epochs=args.epocas, imgsz=args.imgsz, batch=args.lote,
                      patience=25, project="runs", name="baches", exist_ok=True,
                      # Aumentos útiles para calle: brillo/sombras y algo de perspectiva.
                      hsv_v=0.5, degrees=0.0, perspective=0.0005, fliplr=0.5)
    mejor = os.path.join(str(res.save_dir), "weights", "best.pt")
    os.makedirs(os.path.dirname(args.salida), exist_ok=True)
    shutil.copy(mejor, args.salida)
    print("Modelo copiado a", args.salida)
    metricas = YOLO(args.salida).val(data=args.datos)
    print("mAP50 (máscaras):", round(float(metricas.seg.map50), 3))


if __name__ == "__main__":
    main()
