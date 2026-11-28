#!/usr/bin/env python3
"""Programa principal de la patrulla: detecta, mide, georreferencia y reporta baches.

Ejemplos:
  # En la Jetson, con cámara y GPS reales (según config/patrulla.yaml)
  python3 patrulla.py

  # En laptop, con un video grabado y su log de GPS
  python3 patrulla.py --video recorrido.mp4 --gps-csv recorrido_gps.csv

  # Prueba completa sin modelo, con el recorrido del simulador
  python3 patrulla.py --config sim/patrulla_sim.yaml --detector simulado --sin-pantalla
"""

from __future__ import annotations

import argparse
import logging
import os
import signal
import sys
import time

import cv2

from sih.agregador import Agregador
from sih.camara import abrir_camara
from sih.config import cargar_config
from sih.detector import crear_detector
from sih.geometria import Calibracion, medir_poligono
from sih.gps import abrir_gps, desplazar
from sih.reporte import Emisor, construir_payload
from sih.visual import dibujar_vivo

log = logging.getLogger("patrulla")
VENTANA = "Bachenator -"


def main() -> None:
    p = argparse.ArgumentParser(description="Detección de baches en patrulla")
    p.add_argument("--config", default="config/patrulla.yaml")
    p.add_argument("--video", help="procesar un video en lugar de la cámara")
    p.add_argument("--gps-csv", help="log de GPS (t,lat,lon,...) sincronizado con el video")
    p.add_argument("--modelo", help="ruta del modelo (.pt o .engine)")
    p.add_argument("--detector", choices=["yolo", "simulado"], default="yolo")
    p.add_argument("--sin-pantalla", action="store_true", help="no mostrar video (headless)")
    p.add_argument("--sin-servidor", action="store_true", help="solo guardar reportes en disco")
    p.add_argument("--salida-video", help="guardar el video anotado (para la demo)")
    p.add_argument("--ventana", help='posición y ancho de la ventana: "x,y,ancho" (para varias patrullas)')
    p.add_argument("--tiempo-real", action="store_true",
                   help="con --video, reproducir a la velocidad original (no más rápido)")
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args()

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = cargar_config(args.config)
    med_cfg, gps_cfg = cfg["medicion"], cfg["gps"]

    ruta_cal = cfg["calibracion"]["archivo"]
    if not os.path.exists(ruta_cal):
        sys.exit("No hay calibración en %s. Corre primero: python3 calibrar.py --distancia <m>" % ruta_cal)
    calibracion = Calibracion.cargar(ruta_cal)

    camara = abrir_camara(cfg["camara"], args.video)
    gps = abrir_gps(gps_cfg, args.gps_csv)
    detector = crear_detector(cfg, args.detector, args.modelo)
    agregador = Agregador(int(med_cfg["cuadros_para_cerrar"]), int(med_cfg["min_observaciones"]),
                          int(med_cfg.get("mejores_k", 5)))
    rep_cfg = cfg["reporte"]
    emisor = Emisor(rep_cfg["carpeta_salida"], "" if args.sin_servidor else rep_cfg.get("servidor_url", ""),
                    float(rep_cfg["timeout_s"]), float(rep_cfg["reintentar_cada_s"]),
                    rep_cfg.get("token") or os.environ.get("SIH_TOKEN", ""))

    zona = (float(med_cfg["zona_min_m"]), float(med_cfg["zona_max_m"]))
    margen = int(med_cfg["margen_borde_px"])
    cada_n = max(1, int(cfg["deteccion"].get("cada_n_cuadros", 1)))
    antena_adelante = float(gps_cfg.get("antena_adelante_de_camara_m", 0.0))
    antena_derecha = float(gps_cfg.get("antena_derecha_de_camara_m", 0.0))
    mostrar = cfg["pantalla"].get("mostrar", True) and not args.sin_pantalla

    ventana = "%s %s" % (VENTANA, cfg["patrulla_id"])
    if mostrar:
        cv2.namedWindow(ventana, cv2.WINDOW_NORMAL)
        if cfg["pantalla"].get("pantalla_completa") and not args.ventana:
            cv2.setWindowProperty(ventana, cv2.WND_PROP_FULLSCREEN, cv2.WINDOW_FULLSCREEN)

    detener = {"si": False}
    signal.signal(signal.SIGTERM, lambda *_: detener.update(si=True))

    escritor = None
    H = H_inv = None
    reportes = 0
    fps, t_fps, n_fps = 0.0, time.time(), 0
    sin_gps_avisado = False
    inicio_reloj = time.time()

    def emitir(lista) -> None:
        nonlocal reportes, sin_gps_avisado
        for rep in lista:
            if rep.lat is None and not sin_gps_avisado:
                log.warning("Reporte sin coordenadas: no hay fix de GPS")
                sin_gps_avisado = True
            payload = construir_payload(rep, cfg["patrulla_id"], H, cfg["severidad"])
            emisor.enviar(payload)
            reportes += 1
            log.info("Bache #%d: %.2f m2 (%.0fx%.0f cm) %s en %s, %s | %d vistas",
                     rep.track_id, rep.area_m2, rep.largo_m * 100, rep.ancho_m * 100,
                     payload["severidad"], rep.lat, rep.lon, rep.observaciones)

    try:
        while not detener["si"]:
            ok, cuadro, t = camara.leer()
            if not ok:
                if camara.en_vivo:
                    time.sleep(0.01)
                    continue
                break  # fin del video
            idx = camara.indice
            if args.tiempo_real and not camara.en_vivo:
                adelanto = t - (time.time() - inicio_reloj)
                if adelanto > 0:
                    time.sleep(adelanto)
            if H is None:
                alto, ancho = cuadro.shape[:2]
                calibracion = calibracion.escalada_a(ancho, alto)
                H, H_inv = calibracion.H, calibracion.H_inv
                tam = (ancho, alto)
                if mostrar and args.ventana:
                    x, y, w = (int(float(v)) for v in args.ventana.split(","))
                    cv2.resizeWindow(ventana, w, int(w * alto / ancho))
                    cv2.moveWindow(ventana, x, y)

            dibujo = []
            if idx % cada_n == 0:
                fix = gps.fix_en(t)
                for det in detector.detectar(cuadro):
                    med = medir_poligono(H, det.poligono, tam, margen)
                    en_zona = med.valido and zona[0] <= med.centro_y_m <= zona[1]
                    if en_zona:
                        pos = None
                        if fix is not None and fix.rumbo is not None:
                            pos = desplazar(fix.lat, fix.lon, fix.rumbo,
                                            med.centro_y_m + antena_adelante,
                                            med.centro_x_m + antena_derecha)
                        agregador.observar(det.track_id, idx, t, med, det.confianza, fix, pos,
                                           cuadro, det.poligono)
                    else:
                        agregador.visto(det.track_id, idx)
                    dibujo.append((det.track_id, det.poligono, med if en_zona else None))
                emitir(agregador.cerrar_inactivos(idx))

            n_fps += 1
            if time.time() - t_fps >= 1.0:
                fps, t_fps, n_fps = n_fps / (time.time() - t_fps), time.time(), 0

            if mostrar or args.salida_video:
                vista = dibujar_vivo(cuadro, H_inv, zona, dibujo, gps.fix_en(t), fps,
                                     {"reportes": reportes, "enviados": emisor.enviados})
                if args.salida_video:
                    if escritor is None:
                        escritor = cv2.VideoWriter(args.salida_video, cv2.VideoWriter_fourcc(*"mp4v"),
                                                   camara.fps, (vista.shape[1], vista.shape[0]))
                    escritor.write(vista)
                if mostrar:
                    cv2.imshow(ventana, vista)
                    if (cv2.waitKey(1) & 0xFF) in (ord("q"), 27):
                        break
    except KeyboardInterrupt:
        pass
    finally:
        emitir(agregador.cerrar_todos())
        emisor.esperar()
        camara.cerrar()
        gps.cerrar()
        if escritor is not None:
            escritor.release()
        if mostrar:
            cv2.destroyAllWindows()
        log.info("Listo: %d baches reportados, %d enviados al servidor. Reportes en %s",
                 reportes, emisor.enviados, emisor.ruta_reportes)


if __name__ == "__main__":
    main()
