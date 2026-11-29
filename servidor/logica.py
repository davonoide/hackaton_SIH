"""Lógica del servidor: base de datos, deduplicación y prioridad.

Separada de la API para poder probarla sin levantar el servidor.

Cada reporte de una patrulla es una DETECCIÓN. Las detecciones a menos de
`radio_m` de un bache abierto se suman a ese BACHE (confirmaciones); si no
hay ninguno cerca se crea un bache nuevo. Así la dependencia ve un solo
registro por bache aunque 20 patrullas pasen por ahí.
"""

from __future__ import annotations

import base64
import datetime as dt
import math
import os
import sqlite3
from typing import Dict, List, Optional

from sih.gps import distancia_m
from sih.severidad import PESO, clasificar

ESTADOS = ("pendiente", "en_proceso", "reparado", "descartado")
ABIERTOS = ("pendiente", "en_proceso")

ESQUEMA = """
CREATE TABLE IF NOT EXISTS baches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lat REAL NOT NULL,
    lon REAL NOT NULL,
    area_m2 REAL,
    largo_m REAL,
    ancho_m REAL,
    severidad TEXT,
    confianza REAL,
    confirmaciones INTEGER NOT NULL DEFAULT 1,
    patrullas TEXT NOT NULL DEFAULT '',
    estado TEXT NOT NULL DEFAULT 'pendiente',
    primera_vez TEXT,
    ultima_vez TEXT,
    actualizado TEXT,
    imagen TEXT,
    cenital TEXT,
    notas TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS detecciones (
    id TEXT PRIMARY KEY,
    bache_id INTEGER NOT NULL REFERENCES baches(id),
    patrulla_id TEXT,
    fecha TEXT,
    lat REAL,
    lon REAL,
    area_m2 REAL,
    largo_m REAL,
    ancho_m REAL,
    distancia_m REAL,
    severidad TEXT,
    confianza REAL,
    observaciones INTEGER,
    hdop REAL,
    imagen TEXT,
    cenital TEXT,
    recibido TEXT
);
CREATE INDEX IF NOT EXISTS idx_baches_pos ON baches(lat, lon);
CREATE INDEX IF NOT EXISTS idx_det_bache ON detecciones(bache_id);
"""


def ahora_iso() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def conectar(ruta: str) -> sqlite3.Connection:
    os.makedirs(os.path.dirname(os.path.abspath(ruta)), exist_ok=True)
    con = sqlite3.connect(ruta, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(ESQUEMA)
    columnas = {f["name"] for f in con.execute("PRAGMA table_info(baches)")}
    if "reparado_en" not in columnas:   # bases creadas con versiones anteriores
        con.execute("ALTER TABLE baches ADD COLUMN reparado_en TEXT")
        con.commit()
    return con


def _guardar_imagen(b64: Optional[str], carpeta: str, nombre: str) -> Optional[str]:
    if not b64:
        return None
    os.makedirs(carpeta, exist_ok=True)
    with open(os.path.join(carpeta, nombre), "wb") as f:
        f.write(base64.b64decode(b64))
    return nombre


def bache_cercano(con: sqlite3.Connection, lat: float, lon: float, radio_m: float) -> Optional[sqlite3.Row]:
    dlat = radio_m / 111320.0
    dlon = radio_m / (111320.0 * max(0.01, math.cos(math.radians(lat))))
    filas = con.execute(
        "SELECT * FROM baches WHERE estado IN (?, ?) AND lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?",
        (*ABIERTOS, lat - dlat, lat + dlat, lon - dlon, lon + dlon)).fetchall()
    mejor, dmin = None, radio_m
    for f in filas:
        d = distancia_m(lat, lon, f["lat"], f["lon"])
        if d <= dmin:
            mejor, dmin = f, d
    return mejor


def registrar_deteccion(con: sqlite3.Connection, d: Dict, carpeta_imagenes: str,
                        radio_m: float = 8.0, cfg_severidad: Optional[Dict] = None) -> Dict:
    """Guarda una detección y la asocia a un bache (existente o nuevo)."""
    previa = con.execute("SELECT bache_id FROM detecciones WHERE id = ?", (d["id"],)).fetchone()
    if previa:  # la patrulla reintentó un envío que sí había llegado
        return {"bache_id": previa["bache_id"], "nuevo": False, "duplicada": True}
    if d.get("lat") is None or d.get("lon") is None:
        raise ValueError("La detección no trae coordenadas")

    imagen = _guardar_imagen(d.get("imagen_jpg_b64"), carpeta_imagenes, "%s_foto.jpg" % d["id"])
    cenital = _guardar_imagen(d.get("cenital_jpg_b64"), carpeta_imagenes, "%s_cenital.jpg" % d["id"])
    fecha = d.get("fecha") or ahora_iso()
    recibido = ahora_iso()
    area, largo, ancho = float(d["area_m2"]), float(d["largo_m"]), float(d["ancho_m"])
    confianza = float(d.get("confianza") or 0.0)
    patrulla = d.get("patrulla_id") or ""

    with con:
        b = bache_cercano(con, d["lat"], d["lon"], radio_m)
        if b is None:
            cur = con.execute(
                "INSERT INTO baches (lat, lon, area_m2, largo_m, ancho_m, severidad, confianza, "
                "confirmaciones, patrullas, estado, primera_vez, ultima_vez, actualizado, imagen, cenital) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, 'pendiente', ?, ?, ?, ?, ?)",
                (d["lat"], d["lon"], area, largo, ancho, clasificar(area, largo, cfg_severidad),
                 confianza, patrulla, fecha, fecha, recibido, imagen, cenital))
            bache_id, nuevo = cur.lastrowid, True
        else:
            n = b["confirmaciones"]
            f = 1.0 / (n + 1)   # promedio acumulado: cada pasada pesa igual

            def prom(viejo, nuevo_valor):
                return viejo + (nuevo_valor - viejo) * f if viejo is not None else nuevo_valor

            area_p, largo_p = prom(b["area_m2"], area), prom(b["largo_m"], largo)
            patrullas = set(filter(None, b["patrullas"].split(",")))
            patrullas.add(patrulla)
            con.execute(
                "UPDATE baches SET lat=?, lon=?, area_m2=?, largo_m=?, ancho_m=?, severidad=?, "
                "confianza=?, confirmaciones=?, patrullas=?, ultima_vez=?, actualizado=?, "
                "imagen=COALESCE(?, imagen), cenital=COALESCE(?, cenital) WHERE id=?",
                (prom(b["lat"], d["lat"]), prom(b["lon"], d["lon"]), area_p, largo_p,
                 prom(b["ancho_m"], ancho), clasificar(area_p, largo_p, cfg_severidad),
                 prom(b["confianza"], confianza), n + 1, ",".join(sorted(filter(None, patrullas))),
                 max(fecha, b["ultima_vez"] or fecha), recibido, imagen, cenital, b["id"]))
            bache_id, nuevo = b["id"], False

        con.execute(
            "INSERT INTO detecciones (id, bache_id, patrulla_id, fecha, lat, lon, area_m2, largo_m, "
            "ancho_m, distancia_m, severidad, confianza, observaciones, hdop, imagen, cenital, recibido) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (d["id"], bache_id, patrulla, fecha, d["lat"], d["lon"], area, largo, ancho,
             d.get("distancia_m"), d.get("severidad") or clasificar(area, largo, cfg_severidad),
             confianza, d.get("observaciones"), d.get("hdop"), imagen, cenital, recibido))
    return {"bache_id": bache_id, "nuevo": nuevo, "duplicada": False}


def _dias_desde(iso: Optional[str], ahora: dt.datetime) -> float:
    if not iso:
        return 0.0
    try:
        t = dt.datetime.fromisoformat(iso)
    except ValueError:
        return 0.0
    if t.tzinfo is None:
        t = t.astimezone()
    return max(0.0, (ahora - t).total_seconds() / 86400.0)


def prioridad(b: Dict, ahora: Optional[dt.datetime] = None) -> float:
    """Puntaje para ordenar la atención: severidad x confirmaciones x antigüedad.

    Ejemplo: un bache grave (3) visto 4 veces (x2) que lleva 7 días (x2) = 12.
    """
    if b["estado"] not in ABIERTOS:
        return 0.0
    ahora = ahora or dt.datetime.now().astimezone()
    sev = PESO.get(b["severidad"], 1.0)
    conf = 1.0 + 0.5 * math.log2(max(1, b["confirmaciones"]))
    edad = 1.0 + min(_dias_desde(b["primera_vez"], ahora), 60.0) / 7.0
    return round(sev * conf * edad, 1)


def _a_dict(fila: sqlite3.Row, ahora: dt.datetime) -> Dict:
    b = dict(fila)
    b["prioridad"] = prioridad(b, ahora)
    b["dias_abierto"] = round(_dias_desde(b["primera_vez"], ahora), 1)
    b["patrullas"] = [p for p in b["patrullas"].split(",") if p]
    return b


def listar_baches(con: sqlite3.Connection, estado: Optional[str] = None) -> List[Dict]:
    ahora = dt.datetime.now().astimezone()
    if estado:
        filas = con.execute("SELECT * FROM baches WHERE estado = ?", (estado,)).fetchall()
    else:
        filas = con.execute("SELECT * FROM baches").fetchall()
    lista = [_a_dict(f, ahora) for f in filas]
    lista.sort(key=lambda b: (-b["prioridad"], -(b["area_m2"] or 0)))
    return lista


def obtener_bache(con: sqlite3.Connection, bache_id: int) -> Optional[Dict]:
    fila = con.execute("SELECT * FROM baches WHERE id = ?", (bache_id,)).fetchone()
    if fila is None:
        return None
    b = _a_dict(fila, dt.datetime.now().astimezone())
    b["detecciones"] = [dict(r) for r in con.execute(
        "SELECT * FROM detecciones WHERE bache_id = ? ORDER BY fecha DESC", (bache_id,))]
    return b


def actualizar_estado(con: sqlite3.Connection, bache_id: int, estado: str,
                      notas: Optional[str] = None) -> bool:
    if estado not in ESTADOS:
        raise ValueError("Estado inválido: %s" % estado)
    ahora = ahora_iso()
    with con:
        cur = con.execute("UPDATE baches SET estado = ?, notas = COALESCE(?, notas), actualizado = ?, "
                          "reparado_en = CASE WHEN ? = 'reparado' THEN COALESCE(reparado_en, ?) ELSE NULL END "
                          "WHERE id = ?", (estado, notas, ahora, estado, ahora, bache_id))
    return cur.rowcount > 0


def resumen(con: sqlite3.Connection) -> Dict:
    res = {"total": 0, "por_estado": {e: 0 for e in ESTADOS},
           "abiertos_por_severidad": {"leve": 0, "moderado": 0, "grave": 0},
           "area_abierta_m2": 0.0}
    for f in con.execute("SELECT estado, severidad, area_m2 FROM baches"):
        res["total"] += 1
        res["por_estado"][f["estado"]] = res["por_estado"].get(f["estado"], 0) + 1
        if f["estado"] in ABIERTOS:
            res["abiertos_por_severidad"][f["severidad"]] = res["abiertos_por_severidad"].get(f["severidad"], 0) + 1
            res["area_abierta_m2"] += f["area_m2"] or 0.0
    res["area_abierta_m2"] = round(res["area_abierta_m2"], 2)
    return res


def a_geojson(baches: List[Dict]) -> Dict:
    return {"type": "FeatureCollection", "features": [
        {"type": "Feature", "geometry": {"type": "Point", "coordinates": [b["lon"], b["lat"]]},
         "properties": {k: v for k, v in b.items() if k not in ("lat", "lon", "detecciones")}}
        for b in baches]}


# --------------------------------------------------------------------------
# Estadísticas por periodo
# --------------------------------------------------------------------------

def _fecha_local(iso: Optional[str]) -> Optional[dt.date]:
    if not iso:
        return None
    try:
        return dt.datetime.fromisoformat(iso).date()
    except ValueError:
        return None


def _cubeta(d: dt.date, agrupar: str) -> dt.date:
    if agrupar == "semana":
        return d - dt.timedelta(days=d.weekday())
    if agrupar == "mes":
        return d.replace(day=1)
    return d


def _siguiente(d: dt.date, agrupar: str) -> dt.date:
    if agrupar == "semana":
        return d + dt.timedelta(days=7)
    if agrupar == "mes":
        return (d.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
    return d + dt.timedelta(days=1)


def estadisticas(con: sqlite3.Connection, desde: Optional[str] = None, hasta: Optional[str] = None,
                 agrupar: str = "dia") -> Dict:
    """Series y resumen de un periodo. Las fechas son AAAA-MM-DD (incluidas)."""
    hoy = dt.date.today()
    fin = dt.date.fromisoformat(hasta) if hasta else hoy
    inicio = dt.date.fromisoformat(desde) if desde else fin - dt.timedelta(days=29)
    if inicio > fin:
        inicio, fin = fin, inicio
    if agrupar not in ("dia", "semana", "mes"):
        agrupar = "dia"

    cubetas = []
    c = _cubeta(inicio, agrupar)
    while c <= fin:
        cubetas.append(c)
        c = _siguiente(c, agrupar)
    indice = {c: i for i, c in enumerate(cubetas)}
    n = len(cubetas)
    nuevos = {"grave": [0] * n, "moderado": [0] * n, "leve": [0] * n}
    reparados = [0] * n
    pendientes = [0] * n

    baches = [dict(f) for f in con.execute("SELECT * FROM baches")]
    det_periodo, rep_periodo, tiempos, area, calor = 0, 0, [], 0.0, []
    for b in baches:
        primera = _fecha_local(b["primera_vez"])
        reparado = _fecha_local(b.get("reparado_en")) if b["estado"] == "reparado" else None
        if primera and inicio <= primera <= fin:
            det_periodo += 1
            area += b["area_m2"] or 0.0
            sev = b["severidad"] if b["severidad"] in nuevos else "leve"
            nuevos[sev][indice[_cubeta(primera, agrupar)]] += 1
            calor.append([round(b["lat"], 6), round(b["lon"], 6),
                          round(PESO.get(b["severidad"], 1.0) / 3.0, 3)])
        if reparado and inicio <= reparado <= fin:
            rep_periodo += 1
            reparados[indice[_cubeta(reparado, agrupar)]] += 1
            if primera:
                tiempos.append((reparado - primera).days)
        # Baches sin reparar al cierre de cada cubeta.
        if primera and b["estado"] != "descartado":
            for i, cub in enumerate(cubetas):
                cierre = min(_siguiente(cub, agrupar) - dt.timedelta(days=1), fin)
                if primera <= cierre and (reparado is None or reparado > cierre):
                    pendientes[i] += 1

    por_patrulla: Dict[str, int] = {}
    for f in con.execute("SELECT patrulla_id, fecha FROM detecciones"):
        d = _fecha_local(f["fecha"])
        if d and inicio <= d <= fin:
            clave = f["patrulla_id"] or "Sin patrulla"
            por_patrulla[clave] = por_patrulla.get(clave, 0) + 1

    return {
        "desde": inicio.isoformat(), "hasta": fin.isoformat(), "agrupar": agrupar,
        "etiquetas": [c.isoformat() for c in cubetas],
        "nuevos": nuevos, "reparados": reparados, "pendientes": pendientes,
        "resumen": {
            "detectados": det_periodo,
            "reparados": rep_periodo,
            "graves": sum(nuevos["grave"]),
            "area_m2": round(area, 2),
            "dias_promedio_reparacion": round(sum(tiempos) / len(tiempos), 1) if tiempos else None,
        },
        "por_patrulla": sorted(([k, v] for k, v in por_patrulla.items()), key=lambda x: -x[1]),
        "calor": calor,
    }
