#!/usr/bin/env python3
"""Calibración aproximada para videos donde no hay un rectángulo medido en el piso
(por ejemplo, videos de dashcam de internet).

En lugar de los 4 puntos usa un modelo de cámara: altura sobre el piso,
campo de visión y la fila del HORIZONTE (donde "desaparece" la calle). Con
eso se calcula el ángulo de la cámara y la homografía.

  python3 herramientas/calibracion_aproximada.py --video baches.mp4
  (se abre el cuadro: toca donde se ve el horizonte / punto de fuga de la calle)

  python3 herramientas/calibracion_aproximada.py --video baches.mp4 --horizonte 340 --altura 1.3

Se guarda también una imagen de verificación con una rejilla de 1 m y las
líneas de un carril de 3.5 m: si no coinciden con las del video, ajusta
--altura (más alto = todo "más lejos") o --fov.

Las medidas que salgan con esta calibración son aproximadas (±20-30 %):
sirven para la demo, no para cotizar reparaciones.
"""

from __future__ import annotations

import argparse
import math
import os
import sys

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sih.camara_virtual import CamaraVirtual  # noqa: E402
from sih.geometria import Calibracion, lineas_rejilla, piso_a_imagen, puntos_piso_rectangulo  # noqa: E402


def leer_cuadro(args) -> np.ndarray:
    if args.imagen:
        img = cv2.imread(args.imagen)
        if img is None:
            raise SystemExit("No se pudo leer %s" % args.imagen)
        return img
    if not os.path.exists(args.video):
        raise SystemExit("No existe el archivo '%s' en %s.\nRevisa el nombre con: dir *.mp4"
                         % (args.video, os.getcwd()))
    cap = cv2.VideoCapture(args.video)
    if not cap.isOpened():
        raise SystemExit("OpenCV no pudo abrir '%s'. Prueba convertirlo a MP4 (H.264)." % args.video)
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    cap.set(cv2.CAP_PROP_POS_FRAMES, args.cuadro if args.cuadro is not None else max(0, total // 3))
    ok, img = cap.read()
    cap.release()
    if not ok:
        raise SystemExit("No se pudo leer un cuadro de %s" % args.video)
    return img


def elegir_horizonte(img: np.ndarray) -> int:
    """Ventana donde el usuario toca la altura del horizonte."""
    estado = {"y": img.shape[0] // 2, "listo": False}

    def raton(evento, x, y, *_):
        estado["y"] = y
        if evento == cv2.EVENT_LBUTTONUP:
            estado["listo"] = True

    ventana = "Toca el horizonte (donde desaparece la calle)"
    cv2.namedWindow(ventana, cv2.WINDOW_NORMAL)
    cv2.setMouseCallback(ventana, raton)
    while not estado["listo"]:
        vista = img.copy()
        cv2.line(vista, (0, estado["y"]), (vista.shape[1], estado["y"]), (0, 0, 255), 2)
        cv2.putText(vista, "Toca/clic en la altura del horizonte", (15, 35), cv2.FONT_HERSHEY_SIMPLEX,
                    0.9, (0, 0, 255), 2, cv2.LINE_AA)
        cv2.imshow(ventana, vista)
        if cv2.waitKey(20) & 0xFF in (27, ord("q")):
            break
    cv2.destroyWindow(ventana)
    return estado["y"]


def main() -> None:
    p = argparse.ArgumentParser(description="Calibración aproximada por horizonte")
    p.add_argument("--video")
    p.add_argument("--imagen")
    p.add_argument("--cuadro", type=int, help="número de cuadro del video a usar")
    p.add_argument("--horizonte", type=int, help="fila (px) del horizonte; si no, se pide en pantalla")
    p.add_argument("--altura", type=float, default=1.3, help="altura de la cámara sobre el piso (m)")
    p.add_argument("--fov", type=float, default=70.0, help="campo de visión horizontal (grados)")
    p.add_argument("--salida", default="config/calibracion.json")
    args = p.parse_args()
    if not (args.video or args.imagen):
        raise SystemExit("Indica --video o --imagen")

    img = leer_cuadro(args)
    alto, ancho = img.shape[:2]
    horizonte = args.horizonte if args.horizonte is not None else elegir_horizonte(img)

    f = (ancho / 2.0) / math.tan(math.radians(args.fov / 2.0))
    inclinacion = math.degrees(math.atan((alto / 2.0 - horizonte) / f))
    cam = CamaraVirtual(ancho, alto, args.fov, args.altura, inclinacion)

    # Rectángulo virtual de 4 x 10 m a 5 m: no tiene que verse en la imagen.
    piso = puntos_piso_rectangulo(4.0, 10.0, 5.0)
    u, v, ok = cam.piso_a_imagen(piso[:, 0], piso[:, 1])
    if not ok.all():
        raise SystemExit("Con ese horizonte la cámara no ve el piso; revisa el valor.")
    cal = Calibracion.desde_puntos(np.stack([u, v], 1), (ancho, alto), 4.0, 10.0, 5.0)
    os.makedirs(os.path.dirname(os.path.abspath(args.salida)), exist_ok=True)
    cal.guardar(args.salida)

    # Imagen de verificación.
    vista = img.copy()
    for a, b in lineas_rejilla(cal.H_inv, (-4, 4), (3, 25)):
        cv2.line(vista, a, b, (255, 200, 0), 1, cv2.LINE_AA)
    for x in (-1.75, 1.75):
        uv, okp = piso_a_imagen(cal.H_inv, [[x, 3.0], [x, 40.0]])
        if okp.all():
            cv2.line(vista, tuple(int(c) for c in uv[0]), tuple(int(c) for c in uv[1]), (0, 255, 0), 2, cv2.LINE_AA)
    cv2.line(vista, (0, horizonte), (ancho, horizonte), (0, 0, 255), 1)
    cv2.putText(vista, "Verde: carril de 3.5 m. Rejilla: 1 m.  altura=%.2f m  fov=%.0f  inclinacion=%.1f"
                % (args.altura, args.fov, inclinacion), (10, alto - 15), cv2.FONT_HERSHEY_SIMPLEX, 0.6,
                (255, 255, 255), 2, cv2.LINE_AA)
    ruta_img = os.path.splitext(args.salida)[0] + "_verificacion.jpg"
    cv2.imwrite(ruta_img, vista)
    print("Calibración aproximada guardada en %s (inclinación %.1f°)" % (args.salida, inclinacion))
    print("Revisa %s: las líneas verdes deben caer cerca de las del carril." % ruta_img)


if __name__ == "__main__":
    main()
