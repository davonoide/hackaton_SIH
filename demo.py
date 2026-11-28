#!/usr/bin/env python3
"""Demo visual en un solo comando: detección en vivo + mapa con los reportes.

Hace todo esto:
  1. Si no le das un log de GPS, simula uno sobre una ruta real (Reforma, CDMX).
  2. Levanta el servidor y abre el tablero en el navegador.
  3. Reproduce el video con la detección dibujada encima.
  4. Cada bache que termina de pasar se manda al servidor y aparece en el mapa.

Ejemplos:
  # Con el recorrido del simulador (no necesita modelo)
  python3 demo.py --simulador

  # Flotilla: 3 patrullas simuladas al mismo tiempo, cada una con su video
  python3 demo.py --flota --limpiar

  # Mandar los reportes al servidor publicado (Render) en lugar de uno local
  python3 demo.py --flota --servidor https://bachenator.onrender.com --token <SIH_TOKEN>

  # Con un video real y el modelo descargado
  python3 demo.py --video baches.mp4
  python3 demo.py --video baches.mp4 --ruta "19.4270,-99.1677;19.4331,-99.1548" --velocidad 25

Antes, para un video de internet, calibra con:
  python3 herramientas/calibracion_aproximada.py --video baches.mp4
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
import urllib.request
import webbrowser

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AQUI)

from herramientas.simular_gps import RUTA_POR_OMISION, duracion_video, generar_gps  # noqa: E402

CARPETA = os.path.join(AQUI, "datos_demo")


def esperar_servidor(url: str, segundos: float = 20.0) -> bool:
    fin = time.time() + segundos
    while time.time() < fin:
        try:
            with urllib.request.urlopen(url + "/api/resumen", timeout=1):
                return True
        except OSError:
            time.sleep(0.3)
    return False


def gps_con_ruido(ruta: str, semilla: int) -> str:
    """Copia del log de GPS con otro error de unos metros (otra patrulla, otro receptor)."""
    import csv
    import random

    from sih.gps import desplazar

    rng = random.Random(semilla)
    salida = os.path.join(CARPETA, "gps_patrulla_%d.csv" % semilla)
    with open(ruta, newline="") as f:
        filas = list(csv.DictReader(f))
    norte = rng.uniform(-2.5, 2.5)
    este = rng.uniform(-2.5, 2.5)
    with open(salida, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(filas[0].keys()))
        w.writeheader()
        for fila in filas:
            norte = 0.8 * norte + rng.gauss(0, 0.8)
            este = 0.8 * este + rng.gauss(0, 0.8)
            lat, lon = desplazar(float(fila["lat"]), float(fila["lon"]), 0.0, norte, este)
            fila["lat"], fila["lon"] = "%.7f" % lat, "%.7f" % lon
            w.writerow(fila)
    return salida


FLOTA_VERSION = "flota-1"   # cambiar si cambia el simulador, para regenerar los videos


def preparar_flota() -> list:
    """Tres patrullas simuladas sobre Paseo de la Reforma (CDMX).

    PT-01 y PT-03 pasan por el mismo tramo (mismos baches) con distinta velocidad,
    posición en el carril y error de GPS: el tablero debe juntar sus reportes.
    PT-02 va por otro tramo con otros baches.
    """
    from sih.gps import desplazar, rumbo_entre

    angel, colon, caballito = (19.42700, -99.16771), (19.43308, -99.15481), (19.43609, -99.14943)
    r1 = rumbo_entre(angel[0], angel[1], colon[0], colon[1])
    r2 = rumbo_entre(colon[0], colon[1], caballito[0], caballito[1])
    i1 = desplazar(angel[0], angel[1], r1, 60.0, 0.0)
    i2 = desplazar(colon[0], colon[1], r2, 60.0, 0.0)
    flota = [
        {"id": "PT-01", "tramo": "Reforma, del Ángel hacia Colón", "inicio": i1, "rumbo": r1,
         "semilla": 7, "semilla_gps": 101, "lateral": 0.0, "velocidad": 30},
        {"id": "PT-02", "tramo": "Reforma, de Colón hacia el Caballito", "inicio": i2, "rumbo": r2,
         "semilla": 21, "semilla_gps": 202, "lateral": -0.4, "velocidad": 35},
        {"id": "PT-03", "tramo": "Reforma, del Ángel hacia Colón (otra pasada)", "inicio": i1, "rumbo": r1,
         "semilla": 7, "semilla_gps": 303, "lateral": 0.5, "velocidad": 24},
    ]
    pendientes = []
    for u in flota:
        u["carpeta"] = os.path.join("sim_flota", u["id"].lower())
        marca = os.path.join(u["carpeta"], ".version")
        actual = open(marca).read().strip() if os.path.exists(marca) else ""
        if os.path.exists(os.path.join(u["carpeta"], "recorrido.mp4")) and actual == FLOTA_VERSION:
            continue
        comando = [sys.executable, "herramientas/simular_recorrido.py", "--carpeta", u["carpeta"],
                   "--lat", "%.7f" % u["inicio"][0], "--lon", "%.7f" % u["inicio"][1],
                   "--rumbo", "%.2f" % u["rumbo"], "--semilla", str(u["semilla"]),
                   "--semilla-gps", str(u["semilla_gps"]), "--lateral", str(u["lateral"]),
                   "--velocidad", str(u["velocidad"]), "--patrulla", u["id"]]
        pendientes.append((u, marca, subprocess.Popen(comando, stdout=subprocess.DEVNULL)))
    if pendientes:
        print("Generando %d videos simulados en paralelo (tarda ~1 min la primera vez)..." % len(pendientes))
        for u, marca, proc in pendientes:
            if proc.wait() != 0:
                sys.exit("Falló la simulación de %s" % u["id"])
            with open(marca, "w") as f:
                f.write(FLOTA_VERSION)
    return flota


def correr_flota(flota: list, url: str, rapido: bool, token: str = "") -> None:
    ancho = 620   # tres ventanas lado a lado caben en una pantalla de 1920 px
    procesos = []
    for i, u in enumerate(flota):
        cfg = os.path.join(CARPETA, "flota_%s.yaml" % u["id"])
        with open(cfg, "w", encoding="utf-8") as f:
            f.write("patrulla_id: %s\n"
                    "calibracion: {archivo: '%s'}\n"
                    "gps: {fuente: csv}\n"
                    "reporte: {servidor_url: '%s', token: '%s', carpeta_salida: '%s'}\n"
                    "pantalla: {mostrar: true, pantalla_completa: false}\n"
                    % (u["id"], os.path.join(u["carpeta"], "calibracion.json").replace("\\", "/"), url, token,
                       os.path.join(CARPETA, "salida_" + u["id"]).replace("\\", "/")))
        comando = [sys.executable, "patrulla.py", "--config", cfg,
                   "--video", os.path.join(u["carpeta"], "recorrido.mp4"),
                   "--gps-csv", os.path.join(u["carpeta"], "recorrido_gps.csv"),
                   "--detector", "simulado", "--ventana", "%d,%d,%d" % (i * (ancho + 10), 40, ancho),
                   "--salida-video", os.path.join(CARPETA, "anotado_%s.mp4" % u["id"])]
        if not rapido:
            comando.append("--tiempo-real")
        print("%s: %s" % (u["id"], u["tramo"]))
        procesos.append(subprocess.Popen(comando))
    for proc in procesos:
        proc.wait()

    try:
        import json

        with urllib.request.urlopen(url + "/api/baches", timeout=5) as r:
            baches = json.load(r)
        dobles = sum(1 for b in baches if b["confirmaciones"] > 1)
        print("\nEn el tablero: %d baches, %d confirmados por más de una patrulla." % (len(baches), dobles))
    except OSError:
        pass


def main() -> None:
    p = argparse.ArgumentParser(description="Demo visual del sistema")
    p.add_argument("--video", help="video a procesar")
    p.add_argument("--simulador", action="store_true", help="usar el recorrido de herramientas/simular_recorrido.py")
    p.add_argument("--flota", action="store_true", help="3 patrullas simuladas al mismo tiempo, con 3 videos")
    p.add_argument("--gps-csv", help="log de GPS real; si no, se simula")
    p.add_argument("--ruta", default=RUTA_POR_OMISION, help='ruta para el GPS simulado: "lat,lon;lat,lon"')
    p.add_argument("--velocidad", type=float, default=30.0, help="km/h del GPS simulado")
    p.add_argument("--modelo", default="modelos/baches-seg.pt")
    p.add_argument("--calibracion", default="config/calibracion.json")
    p.add_argument("--puerto", type=int, default=8000)
    p.add_argument("--servidor", help="URL de un servidor ya publicado (no se levanta uno local)")
    p.add_argument("--token", default=os.environ.get("SIH_TOKEN", ""), help="token del servidor publicado")
    p.add_argument("--limpiar", action="store_true", help="borrar los reportes de demos anteriores")
    p.add_argument("--pasadas", type=int, default=1,
                   help="simular N patrullas pasando por la misma calle (muestra las confirmaciones)")
    p.add_argument("--rapido", action="store_true", help="no esperar a la velocidad real del video")
    p.add_argument("--sin-navegador", action="store_true")
    args = p.parse_args()

    os.chdir(AQUI)
    os.makedirs(CARPETA, exist_ok=True)
    detector = "yolo"

    flota = None
    if args.flota:
        if args.video:
            sys.exit("--flota usa videos simulados; no se combina con --video")
        flota = preparar_flota()
        video = calibracion = gps_csv = None
    elif args.simulador:
        marca = "sim/.version"
        version = "reforma-1"   # cambiar si cambia el simulador, para regenerar el recorrido
        actual = open(marca).read().strip() if os.path.exists(marca) else ""
        if not os.path.exists("sim/recorrido.mp4") or actual != version:
            print("Generando el recorrido simulado (tarda ~30 s)...")
            subprocess.run([sys.executable, "herramientas/simular_recorrido.py", "--carpeta", "sim"], check=True)
            with open(marca, "w") as f:
                f.write(version)
        video, calibracion, detector = "sim/recorrido.mp4", "sim/calibracion.json", "simulado"
        gps_csv = args.gps_csv or "sim/recorrido_gps.csv"
    else:
        if not args.video:
            sys.exit("Indica --video <archivo> o usa --simulador")
        video, calibracion = args.video, args.calibracion
        if not os.path.exists(calibracion):
            sys.exit("No hay calibración en %s.\nPara un video de internet corre:\n"
                     "  python3 herramientas/calibracion_aproximada.py --video %s" % (calibracion, video))
        if not os.path.exists(args.modelo):
            sys.exit("No encuentro el modelo %s.\nDescárgalo con:\n"
                     "  python3 herramientas/descargar_modelo.py" % args.modelo)
        gps_csv = args.gps_csv
        if not gps_csv:
            gps_csv = os.path.join(CARPETA, "gps_simulado.csv")
            generar_gps(gps_csv, duracion_video(video), args.ruta, args.velocidad)

    # 1) Servidor: uno local con su propia base de demo, o el ya publicado.
    servidor = None
    if args.servidor:
        url = args.servidor.rstrip("/")
        print("Despertando el servidor publicado (si estaba dormido tarda ~1 min)...")
        if not esperar_servidor(url, 120):
            sys.exit("No responde %s. Ábrelo en el navegador y vuelve a intentar." % url)
    else:
        db = os.path.join(CARPETA, "sih.db")
        if args.limpiar:
            for sufijo in ("", "-wal", "-shm"):
                if os.path.exists(db + sufijo):
                    os.remove(db + sufijo)
        entorno = dict(os.environ, SIH_DB=db, SIH_IMAGENES=os.path.join(CARPETA, "imagenes"))
        entorno.pop("SIH_TOKEN", None)
        entorno.pop("SIH_DEMO", None)
        url = "http://127.0.0.1:%d" % args.puerto
        servidor = subprocess.Popen([sys.executable, "-m", "uvicorn", "servidor.app:app",
                                     "--port", str(args.puerto), "--log-level", "warning"], env=entorno)
    try:
        if servidor is not None and not esperar_servidor(url):
            sys.exit("El servidor no arrancó. ¿Instalaste fastapi y uvicorn? (conda activate sih)")
        print("Tablero en %s" % url)
        if not args.sin_navegador:
            webbrowser.open(url)

        if flota:
            correr_flota(flota, url, args.rapido, args.token)
            print("Videos anotados en %s (anotado_PT-0X.mp4)" % CARPETA)
            if servidor is None:
                return
            print("El tablero sigue en %s  -  Ctrl+C para cerrar el servidor." % url)
            while servidor.poll() is None:
                time.sleep(1)
            return

        for pasada in range(1, max(1, args.pasadas) + 1):
            # 2) Configuración de esta patrulla.
            patrulla_id = "PT-%02d" % pasada
            cfg = os.path.join(CARPETA, "demo_%d.yaml" % pasada)
            with open(cfg, "w", encoding="utf-8") as f:
                f.write("patrulla_id: %s\n"
                        "calibracion: {archivo: '%s'}\n"
                        "gps: {fuente: csv}\n"
                        "reporte: {servidor_url: '%s', token: '%s', carpeta_salida: '%s'}\n"
                        "pantalla: {mostrar: true, pantalla_completa: false}\n"
                        % (patrulla_id, calibracion.replace("\\", "/"), url, args.token,
                           os.path.join(CARPETA, "salida").replace("\\", "/")))

            # Cada patrulla "trae" su propio error de GPS.
            gps_pasada = gps_csv if pasada == 1 else gps_con_ruido(gps_csv, pasada)

            # 3) Patrulla con ventana de video.
            comando = [sys.executable, "patrulla.py", "--config", cfg, "--video", video, "--gps-csv", gps_pasada,
                       "--detector", detector, "--salida-video", os.path.join(CARPETA, "anotado.mp4")]
            if detector == "yolo":
                comando += ["--modelo", args.modelo]
            if not args.rapido:
                comando.append("--tiempo-real")
            print("Patrulla %s recorriendo %s (q para saltar)..." % (patrulla_id, video))
            subprocess.run(comando)

        print("\nListo. El video anotado quedó en %s" % os.path.join(CARPETA, "anotado.mp4"))
        if servidor is None:
            return
        print("El tablero sigue en %s  -  Ctrl+C para cerrar el servidor." % url)
        while servidor.poll() is None:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        if servidor is not None:
            servidor.terminate()


if __name__ == "__main__":
    main()
