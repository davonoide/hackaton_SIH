"""GPS: lectura NMEA por puerto serie, reproducción desde CSV e interpolación.

Fuentes soportadas:
  * serial  -> módulo GPS USB/UART (u-blox NEO-6M/M8N, etc.) conectado a la Jetson.
  * csv     -> log grabado (columnas t,lat,lon[,rumbo,velocidad_kmh]) con t en
               segundos relativos al inicio del video. Útil para trabajar en laptop.
  * ninguno -> sin GPS (se mide el bache pero no se georreferencia).

Todas exponen `fix_en(t)` que devuelve el Fix interpolado al instante t.
"""

from __future__ import annotations

import csv
import logging
import math
import os
import threading
import time
from bisect import bisect_left
from collections import deque
from dataclasses import dataclass, replace
from typing import Deque, Dict, List, Optional, Tuple

log = logging.getLogger(__name__)

RADIO_TIERRA_M = 6371008.8
NUDOS_A_KMH = 1.852


@dataclass
class Fix:
    t: float                         # segundos (mismo reloj que los cuadros de video)
    lat: float
    lon: float
    rumbo: Optional[float] = None    # grados desde el norte, sentido horario
    velocidad_kmh: Optional[float] = None
    hdop: Optional[float] = None
    satelites: Optional[int] = None


# --------------------------------------------------------------------------
# Utilidades geodésicas
# --------------------------------------------------------------------------

def distancia_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Distancia haversine en metros."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * RADIO_TIERRA_M * math.asin(min(1.0, math.sqrt(a)))


def rumbo_entre(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Rumbo inicial de 1 a 2, en grados [0, 360)."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    x = math.sin(dl) * math.cos(p2)
    y = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(x, y)) + 360.0) % 360.0


def desplazar(lat: float, lon: float, rumbo_deg: float, adelante_m: float,
              derecha_m: float) -> Tuple[float, float]:
    """Punto a `adelante_m` hacia el rumbo y `derecha_m` a su derecha.

    Aproximación local plana; el error es despreciable a menos de 100 m.
    """
    psi = math.radians(rumbo_deg)
    norte = adelante_m * math.cos(psi) - derecha_m * math.sin(psi)
    este = adelante_m * math.sin(psi) + derecha_m * math.cos(psi)
    dlat = math.degrees(norte / RADIO_TIERRA_M)
    dlon = math.degrees(este / (RADIO_TIERRA_M * math.cos(math.radians(lat))))
    return lat + dlat, lon + dlon


def _interp_angulo(a: float, b: float, f: float) -> float:
    d = ((b - a + 540.0) % 360.0) - 180.0
    return (a + d * f + 360.0) % 360.0


# --------------------------------------------------------------------------
# NMEA
# --------------------------------------------------------------------------

def checksum_valido(linea: str) -> bool:
    linea = linea.strip()
    if not linea.startswith("$") or "*" not in linea:
        return False
    cuerpo, _, chk = linea[1:].partition("*")
    calc = 0
    for c in cuerpo:
        calc ^= ord(c)
    try:
        return calc == int(chk[:2], 16)
    except ValueError:
        return False


def _coord(valor: str, hemisferio: str) -> Optional[float]:
    if not valor:
        return None
    punto = valor.index(".") if "." in valor else len(valor)
    grados = float(valor[:punto - 2])
    minutos = float(valor[punto - 2:])
    dec = grados + minutos / 60.0
    return -dec if hemisferio in ("S", "W") else dec


def parsear_nmea(linea: str) -> Optional[Dict]:
    """Interpreta sentencias RMC y GGA (cualquier constelación: GP, GN, GL...).

    Devuelve un dict con los campos encontrados o None si no aplica.
    """
    if not checksum_valido(linea):
        return None
    campos = linea.strip()[1:].split("*")[0].split(",")
    tipo = campos[0][-3:]
    try:
        if tipo == "RMC" and len(campos) >= 9:
            if campos[2] != "A":          # A = dato válido, V = sin fix
                return {"tipo": "RMC", "valido": False}
            res = {"tipo": "RMC", "valido": True,
                   "lat": _coord(campos[3], campos[4]),
                   "lon": _coord(campos[5], campos[6])}
            if campos[7]:
                res["velocidad_kmh"] = float(campos[7]) * NUDOS_A_KMH
            if campos[8]:
                res["rumbo"] = float(campos[8])
            return res
        if tipo == "GGA" and len(campos) >= 9:
            calidad = int(campos[6] or 0)
            res = {"tipo": "GGA", "valido": calidad > 0}
            if calidad > 0:
                res.update(lat=_coord(campos[2], campos[3]), lon=_coord(campos[4], campos[5]),
                           satelites=int(campos[7] or 0),
                           hdop=float(campos[8]) if campos[8] else None)
            return res
    except (ValueError, IndexError):
        return None
    return None


# --------------------------------------------------------------------------
# Historial con interpolación y rumbo robusto
# --------------------------------------------------------------------------

class HistorialGPS:
    """Guarda los fixes recientes y los interpola al tiempo de cada cuadro.

    El rumbo que reporta el GPS es basura cuando el vehículo va muy lento o
    está detenido; en ese caso se calcula del desplazamiento o se conserva
    el último rumbo confiable.
    """

    def __init__(self, maximo: int = 600, velocidad_min_rumbo_kmh: float = 5.0):
        self._fixes: Deque[Fix] = deque(maxlen=maximo)
        self._lock = threading.Lock()
        self.vel_min = velocidad_min_rumbo_kmh
        self._ultimo_rumbo: Optional[float] = None

    def agregar(self, fix: Fix) -> None:
        with self._lock:
            previo = self._fixes[-1] if self._fixes else None
            if previo is not None and fix.t <= previo.t:
                return  # fuera de orden o repetido
            rumbo = fix.rumbo
            lento = fix.velocidad_kmh is not None and fix.velocidad_kmh < self.vel_min
            if rumbo is None or lento:
                rumbo = None
                if previo is not None and distancia_m(previo.lat, previo.lon, fix.lat, fix.lon) > 2.0:
                    rumbo = rumbo_entre(previo.lat, previo.lon, fix.lat, fix.lon)
                if rumbo is None:
                    rumbo = self._ultimo_rumbo
            if rumbo is not None:
                self._ultimo_rumbo = rumbo
            self._fixes.append(replace(fix, rumbo=rumbo))

    def fix_en(self, t: float, max_hueco_s: float = 3.0) -> Optional[Fix]:
        with self._lock:
            if not self._fixes:
                return None
            ts = [f.t for f in self._fixes]
            i = bisect_left(ts, t)
            if i == 0:
                f = self._fixes[0]
                return f if f.t - t <= max_hueco_s else None
            if i >= len(ts):
                f = self._fixes[-1]
                return f if t - f.t <= max_hueco_s else None
            a, b = self._fixes[i - 1], self._fixes[i]
        if b.t - a.t > max_hueco_s * 2:
            return a if t - a.t < b.t - t else b
        f = (t - a.t) / (b.t - a.t)
        rumbo = None
        if a.rumbo is not None and b.rumbo is not None:
            rumbo = _interp_angulo(a.rumbo, b.rumbo, f)
        else:
            rumbo = a.rumbo if a.rumbo is not None else b.rumbo
        vel = None
        if a.velocidad_kmh is not None and b.velocidad_kmh is not None:
            vel = a.velocidad_kmh + (b.velocidad_kmh - a.velocidad_kmh) * f
        return Fix(t=t, lat=a.lat + (b.lat - a.lat) * f, lon=a.lon + (b.lon - a.lon) * f,
                   rumbo=rumbo, velocidad_kmh=vel, hdop=b.hdop, satelites=b.satelites)

    def ultimo(self) -> Optional[Fix]:
        with self._lock:
            return self._fixes[-1] if self._fixes else None


# --------------------------------------------------------------------------
# Fuentes
# --------------------------------------------------------------------------

class GPSSerial:
    """Lee un GPS NMEA por puerto serie en un hilo aparte."""

    def __init__(self, puerto: str, baudios: int = 9600, velocidad_min_rumbo_kmh: float = 5.0,
                 log_nmea: Optional[str] = None):
        import serial  # pyserial; import tardío para no exigirlo en laptop

        self.historial = HistorialGPS(velocidad_min_rumbo_kmh=velocidad_min_rumbo_kmh)
        self._serial = serial.Serial(puerto, baudios, timeout=1)
        self._activo = True
        self._parcial: Dict = {}
        self._log = None
        if log_nmea:
            os.makedirs(os.path.dirname(log_nmea) or ".", exist_ok=True)
            self._log = open(log_nmea, "a", encoding="ascii")
        self._hilo = threading.Thread(target=self._leer, daemon=True)
        self._hilo.start()
        log.info("GPS serie abierto en %s a %d baudios", puerto, baudios)

    def _leer(self) -> None:
        while self._activo:
            try:
                linea = self._serial.readline().decode("ascii", errors="ignore")
            except Exception as e:  # cable flojo, etc.
                log.warning("Error leyendo GPS: %s", e)
                time.sleep(1)
                continue
            if not linea:
                continue
            t = time.time()
            if self._log:
                self._log.write("%.3f %s" % (t, linea if linea.endswith("\n") else linea + "\n"))
            d = parsear_nmea(linea)
            if not d:
                continue
            if d["tipo"] == "GGA":
                if d["valido"]:
                    self._parcial.update(hdop=d.get("hdop"), satelites=d.get("satelites"))
                continue
            # RMC trae posición, velocidad y rumbo: con ella se emite el fix.
            if d["valido"] and d.get("lat") is not None:
                self.historial.agregar(Fix(t=t, lat=d["lat"], lon=d["lon"], rumbo=d.get("rumbo"),
                                           velocidad_kmh=d.get("velocidad_kmh"),
                                           hdop=self._parcial.get("hdop"),
                                           satelites=self._parcial.get("satelites")))

    def fix_en(self, t: float) -> Optional[Fix]:
        return self.historial.fix_en(t)

    def ultimo(self) -> Optional[Fix]:
        return self.historial.ultimo()

    def cerrar(self) -> None:
        self._activo = False
        try:
            self._serial.close()
        finally:
            if self._log:
                self._log.close()


class GPSDesdeCSV:
    """Reproduce un log CSV con columnas t,lat,lon[,rumbo,velocidad_kmh,hdop]."""

    def __init__(self, ruta: str, velocidad_min_rumbo_kmh: float = 5.0, desfase_s: float = 0.0):
        self.historial = HistorialGPS(maximo=10 ** 6, velocidad_min_rumbo_kmh=velocidad_min_rumbo_kmh)
        filas: List[Fix] = []
        with open(ruta, newline="", encoding="utf-8") as f:
            for fila in csv.DictReader(f):
                def num(k):
                    v = fila.get(k)
                    return float(v) if v not in (None, "") else None
                filas.append(Fix(t=float(fila["t"]) + desfase_s, lat=float(fila["lat"]),
                                 lon=float(fila["lon"]), rumbo=num("rumbo"),
                                 velocidad_kmh=num("velocidad_kmh"), hdop=num("hdop")))
        for fx in sorted(filas, key=lambda x: x.t):
            self.historial.agregar(fx)
        self._ultimo_t = filas[-1].t if filas else 0.0
        log.info("GPS desde CSV: %d puntos (%s)", len(filas), ruta)

    def fix_en(self, t: float) -> Optional[Fix]:
        return self.historial.fix_en(t)

    def ultimo(self) -> Optional[Fix]:
        return self.historial.ultimo()

    def cerrar(self) -> None:
        pass


class SinGPS:
    def fix_en(self, t: float) -> Optional[Fix]:
        return None

    def ultimo(self) -> Optional[Fix]:
        return None

    def cerrar(self) -> None:
        pass


def abrir_gps(cfg: Dict, csv_forzado: Optional[str] = None):
    """Crea la fuente de GPS según la configuración."""
    vel_min = float(cfg.get("velocidad_min_rumbo_kmh", 5.0))
    if csv_forzado:
        return GPSDesdeCSV(csv_forzado, vel_min)
    fuente = cfg.get("fuente", "ninguno")
    if fuente == "serial":
        return GPSSerial(cfg.get("puerto", "/dev/ttyUSB0"), int(cfg.get("baudios", 9600)),
                         vel_min, cfg.get("log_nmea") or None)
    if fuente == "csv":
        return GPSDesdeCSV(cfg["archivo_csv"], vel_min, float(cfg.get("desfase_s", 0.0)))
    return SinGPS()
