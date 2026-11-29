"""Carga los baches de la demo (flotilla simulada) en una base vacía.

Los hospedajes gratuitos (Render, Hugging Face) borran el disco cada vez que
reinician; con SIH_DEMO=1 el servidor vuelve a cargar estos datos al arrancar
para que el tablero nunca se vea vacío.
"""

from __future__ import annotations

import base64
import json
import os
import uuid
from typing import Optional

from . import logica

DEMO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "demo")
DATOS = os.path.join(DEMO, "baches.json")


def _b64(ruta_relativa: Optional[str]) -> Optional[str]:
    if not ruta_relativa:
        return None
    ruta = os.path.join(DEMO, ruta_relativa)
    if not os.path.exists(ruta):
        return None
    with open(ruta, "rb") as f:
        return base64.b64encode(f.read()).decode("ascii")


def cargar_demo(con, carpeta_imagenes: str, ruta: str = DATOS) -> int:
    """Registra una detección por cada patrulla que vio cada bache. Regresa cuántas."""
    if con.execute("SELECT COUNT(*) FROM baches").fetchone()[0] > 0:
        return 0
    if not os.path.exists(ruta):
        return 0
    with open(ruta, encoding="utf-8") as f:
        baches = json.load(f)
    total = 0
    for b in baches:
        for patrulla in b.get("patrullas") or ["DEMO"]:
            logica.registrar_deteccion(con, {
                "id": str(uuid.uuid4()),
                "patrulla_id": patrulla,
                "fecha": None,
                "lat": b["lat"], "lon": b["lon"],
                "area_m2": b["area_m2"], "largo_m": b["largo_m"], "ancho_m": b["ancho_m"],
                "confianza": 0.9, "observaciones": 15,
                "imagen_jpg_b64": _b64(b.get("imagen")),
                "cenital_jpg_b64": _b64(b.get("cenital")),
            }, carpeta_imagenes)
            total += 1
    return total


# --------------------------------------------------------------------------
# Historial simulado para las estadísticas y el mapa de calor
# --------------------------------------------------------------------------

# Zonas de la CDMX (centro aproximado, dispersión en metros, peso, patrullas).
ZONAS = [
    ("Iztapalapa", 19.3550, -99.0700, 1800, 0.30, ["PT-04", "PT-05"]),
    ("Gustavo A. Madero", 19.4900, -99.1150, 1500, 0.18, ["PT-06"]),
    ("Tlalpan", 19.2900, -99.1650, 1500, 0.12, ["PT-07"]),
    ("Azcapotzalco", 19.4850, -99.1850, 1200, 0.10, ["PT-08"]),
    ("Iztacalco", 19.3950, -99.1000, 1000, 0.10, ["PT-05"]),
    ("Coyoacán", 19.3350, -99.1550, 1200, 0.10, ["PT-07"]),
    ("Cuauhtémoc", 19.4300, -99.1450, 900, 0.10, ["PT-01", "PT-02", "PT-03"]),
]


def cargar_historial(con, carpeta_imagenes: str, n: int = 320, dias: int = 150, semilla: int = 2026) -> int:
    """Agrega n baches con fechas de los últimos `dias` días, repartidos en varias zonas.

    Más baches entre agosto y octubre (después de las lluvias), menos en fin de
    semana, y los más antiguos tienen más probabilidad de ya estar reparados.
    """
    import datetime as dt
    import math
    import random
    import shutil

    from sih.severidad import clasificar

    if con.execute("SELECT COUNT(*) FROM baches WHERE notas = 'historial simulado'").fetchone()[0]:
        return 0
    rng = random.Random(semilla)

    # Fotos: se reutilizan las de la flotilla simulada.
    with open(DATOS, encoding="utf-8") as f:
        fotos = [(b.get("imagen"), b.get("cenital")) for b in json.load(f)]
    os.makedirs(carpeta_imagenes, exist_ok=True)
    nombres = []
    for i, (foto, cenital) in enumerate(fotos):
        par = []
        for ruta, tipo in ((foto, "foto"), (cenital, "cenital")):
            nombre = "demo_%02d_%s.jpg" % (i, tipo)
            if ruta and os.path.exists(os.path.join(DEMO, ruta)):
                shutil.copy(os.path.join(DEMO, ruta), os.path.join(carpeta_imagenes, nombre))
                par.append(nombre)
            else:
                par.append(None)
        nombres.append(par)

    ahora = dt.datetime.now().astimezone()
    pesos = [z[4] for z in ZONAS]

    def dia_aleatorio() -> int:
        while True:
            d = rng.randint(1, dias)
            intensidad = 1 + 1.5 * math.exp(-((d - 85) / 30.0) ** 2)
            if (ahora - dt.timedelta(days=d)).weekday() >= 5:
                intensidad *= 0.5
            if rng.random() < intensidad / 2.5:
                return d

    total = 0
    with con:
        for _ in range(n):
            nombre_zona, lat0, lon0, sigma, _, patrullas = rng.choices(ZONAS, weights=pesos)[0]
            norte, este = rng.gauss(0, sigma), rng.gauss(0, sigma)
            lat = lat0 + norte / 111320.0
            lon = lon0 + este / (111320.0 * math.cos(math.radians(lat0)))
            area = min(1.5, max(0.03, math.exp(rng.gauss(math.log(0.13), 0.7))))
            largo = math.sqrt(area) * rng.uniform(1.1, 1.6)
            ancho = min(largo, area / largo * 1.25)
            severidad = clasificar(area, largo)

            edad = dia_aleatorio()
            primera = (ahora - dt.timedelta(days=edad)).replace(hour=rng.randint(7, 21), minute=rng.randint(0, 59),
                                                               second=0, microsecond=0)
            confirmaciones = rng.choices([1, 2, 3, 4], weights=[50, 30, 15, 5])[0]
            fechas = sorted(primera + dt.timedelta(days=rng.uniform(0, min(edad, 20))) for _ in range(confirmaciones - 1))
            fechas = [primera] + fechas

            estado, reparado_en = "pendiente", None
            if rng.random() < 1 - math.exp(-edad / 30.0):
                demora = max(1, int(rng.expovariate(1 / (6.0 if severidad == "grave" else 12.0))))
                if demora < edad:
                    estado, reparado_en = "reparado", (primera + dt.timedelta(days=demora)).replace(hour=rng.randint(9, 17))
            if estado == "pendiente" and edad > 5 and rng.random() < 0.2:
                estado = "en_proceso"
            elif estado == "pendiente" and rng.random() < 0.03:
                estado = "descartado"

            foto, cenital = rng.choice(nombres)
            iso = lambda t: t.isoformat(timespec="seconds")  # noqa: E731
            vistos = sorted({rng.choice(patrullas) for _ in fechas})
            cur = con.execute(
                "INSERT INTO baches (lat, lon, area_m2, largo_m, ancho_m, severidad, confianza, confirmaciones, "
                "patrullas, estado, primera_vez, ultima_vez, actualizado, imagen, cenital, notas, reparado_en) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'historial simulado', ?)",
                (lat, lon, area, largo, ancho, severidad, round(rng.uniform(0.6, 0.95), 2), confirmaciones,
                 ",".join(vistos), estado, iso(fechas[0]), iso(fechas[-1]), iso(reparado_en or fechas[-1]),
                 foto, cenital, iso(reparado_en) if reparado_en else None))
            for t in fechas:
                con.execute(
                    "INSERT INTO detecciones (id, bache_id, patrulla_id, fecha, lat, lon, area_m2, largo_m, ancho_m, "
                    "severidad, confianza, observaciones, imagen, cenital, recibido) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (str(uuid.uuid4()), cur.lastrowid, rng.choice(patrullas), iso(t), lat, lon, area, largo, ancho,
                     severidad, 0.8, rng.randint(6, 25), foto, cenital, iso(t)))
            total += 1
    return total
