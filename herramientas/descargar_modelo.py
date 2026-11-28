#!/usr/bin/env python3
"""Descarga un modelo preentrenado de segmentación de baches para empezar a probar.

Por omisión usa keremberke/yolov8s-pothole-segmentation (Hugging Face). Ojo:
se entrenó con muy pocas imágenes, así que sirve para demos, no para producción.
Para la versión final entrenen el suyo con herramientas/entrenar.py.

  python3 herramientas/descargar_modelo.py            # tamaño s (laptop)
  python3 herramientas/descargar_modelo.py --tamano n # tamaño n (Jetson Nano)
"""

from __future__ import annotations

import argparse
import os
import shutil


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--tamano", choices=["n", "s", "m"], default="s")
    p.add_argument("--repo", help="otro repositorio de Hugging Face con un best.pt de segmentación")
    p.add_argument("--salida", default="modelos/baches-seg.pt")
    args = p.parse_args()

    from huggingface_hub import hf_hub_download

    repo = args.repo or "keremberke/yolov8%s-pothole-segmentation" % args.tamano
    print("Descargando %s ..." % repo)
    ruta = hf_hub_download(repo_id=repo, filename="best.pt")
    os.makedirs(os.path.dirname(os.path.abspath(args.salida)), exist_ok=True)
    shutil.copy(ruta, args.salida)
    print("Guardado en", args.salida)

    try:
        from ultralytics import YOLO

        modelo = YOLO(args.salida)
        print("Tarea: %s | clases: %s" % (modelo.task, modelo.names))
        if modelo.task != "segment":
            print("OJO: este modelo no es de segmentación; el sistema necesita máscaras para medir el área.")
    except Exception as e:  # versiones viejas de Ultralytics, etc.
        print("No se pudo cargar con la versión instalada de Ultralytics: %s" % e)
        print("Prueba con: pip install \"ultralytics<8.3\"  o entrena tu propio modelo.")


if __name__ == "__main__":
    main()
