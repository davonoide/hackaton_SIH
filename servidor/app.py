"""Bachenator: API y tablero para la dependencia que repara los baches.

Correr desde la raíz del repositorio:
    uvicorn servidor.app:app --host 0.0.0.0 --port 8000

Variables de entorno:
    SIH_DB        ruta de la base SQLite      (servidor/datos/sih.db)
    SIH_IMAGENES  carpeta de fotos            (servidor/datos/imagenes)
    SIH_RADIO_M   radio para unir detecciones (8)
    SIH_TOKEN     si se define, las patrullas deben mandar el encabezado X-Token
    SIH_DEMO      1 = cargar los baches de la demo si la base está vacía
"""

from __future__ import annotations

import csv
import hmac
import html
import io
import logging
import os
from typing import Iterator, List, Optional

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import logica

AQUI = os.path.dirname(os.path.abspath(__file__))
RUTA_DB = os.environ.get("SIH_DB", os.path.join(AQUI, "datos", "sih.db"))
CARPETA_IMG = os.environ.get("SIH_IMAGENES", os.path.join(AQUI, "datos", "imagenes"))
RADIO_M = float(os.environ.get("SIH_RADIO_M", "8"))
TOKEN = os.environ.get("SIH_TOKEN", "")
DEMO = os.environ.get("SIH_DEMO", "") not in ("", "0", "no")
os.makedirs(CARPETA_IMG, exist_ok=True)

_con = logica.conectar(RUTA_DB)   # crea las tablas al arrancar
if DEMO:
    from .semilla import cargar_demo, cargar_historial

    cargadas = cargar_demo(_con, CARPETA_IMG)
    historial = cargar_historial(_con, CARPETA_IMG) if cargadas else 0
    if cargadas:
        logging.getLogger("bachenator").warning("Demo: %d detecciones cargadas y %d baches de historial",
                                                cargadas, historial)
_con.close()

app = FastAPI(title="Bachenator", description="Reportes de baches detectados por patrullas")
app.mount("/imagenes", StaticFiles(directory=CARPETA_IMG), name="imagenes")
app.mount("/static", StaticFiles(directory=os.path.join(AQUI, "static")), name="static")


def db() -> Iterator:
    con = logica.conectar(RUTA_DB)
    try:
        yield con
    finally:
        con.close()


class DeteccionIn(BaseModel):
    id: str = Field(..., min_length=8, max_length=64)
    patrulla_id: str = ""
    fecha: Optional[str] = None
    lat: float = Field(..., ge=-90, le=90)
    lon: float = Field(..., ge=-180, le=180)
    area_m2: float = Field(..., ge=0)
    largo_m: float = Field(..., ge=0)
    ancho_m: float = Field(..., ge=0)
    distancia_m: Optional[float] = None
    severidad: Optional[str] = None
    confianza: Optional[float] = None
    observaciones: Optional[int] = None
    hdop: Optional[float] = None
    imagen_jpg_b64: Optional[str] = None
    cenital_jpg_b64: Optional[str] = None


class EstadoIn(BaseModel):
    estado: str
    notas: Optional[str] = None


def _dict(modelo: BaseModel) -> dict:
    return modelo.model_dump() if hasattr(modelo, "model_dump") else modelo.dict()


# Acepta HEAD además de GET: algunos verificadores de URL solo piden los encabezados.
@app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
def tablero():
    return FileResponse(os.path.join(AQUI, "static", "index.html"))


@app.get("/api/info")
def info():
    return {"nombre": "Bachenator", "demo": DEMO, "token_requerido": bool(TOKEN)}


@app.post("/api/detecciones", status_code=201)
def recibir_deteccion(det: DeteccionIn, request: Request, con=Depends(db)):
    if TOKEN and not hmac.compare_digest(request.headers.get("x-token", ""), TOKEN):
        raise HTTPException(401, "Falta el encabezado X-Token correcto")
    try:
        return logica.registrar_deteccion(con, _dict(det), CARPETA_IMG, RADIO_M)
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.get("/api/baches")
def baches(estado: Optional[str] = None, con=Depends(db)) -> List[dict]:
    return logica.listar_baches(con, estado)


@app.get("/api/baches.geojson")
def baches_geojson(estado: Optional[str] = None, con=Depends(db)):
    return logica.a_geojson(logica.listar_baches(con, estado))


@app.get("/api/baches.csv")
def baches_csv(estado: Optional[str] = None, con=Depends(db)):
    columnas = ["id", "estado", "severidad", "prioridad", "lat", "lon", "area_m2", "largo_m",
                "ancho_m", "confirmaciones", "primera_vez", "ultima_vez", "dias_abierto", "notas"]
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=columnas, extrasaction="ignore")
    w.writeheader()
    for b in logica.listar_baches(con, estado):
        w.writerow(b)
    return StreamingResponse(iter(["﻿" + buf.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": "attachment; filename=baches.csv"})


@app.get("/api/estadisticas")
def estadisticas(desde: Optional[str] = None, hasta: Optional[str] = None, agrupar: str = "dia",
                 con=Depends(db)):
    try:
        return logica.estadisticas(con, desde, hasta, agrupar)
    except ValueError:
        raise HTTPException(422, "Fechas inválidas: usa AAAA-MM-DD")


@app.get("/api/resumen")
def resumen(con=Depends(db)):
    return logica.resumen(con)


@app.get("/api/baches/{bache_id}")
def bache(bache_id: int, con=Depends(db)):
    b = logica.obtener_bache(con, bache_id)
    if b is None:
        raise HTTPException(404, "No existe el bache %d" % bache_id)
    return b


@app.patch("/api/baches/{bache_id}")
def cambiar_estado(bache_id: int, cambio: EstadoIn, con=Depends(db)):
    try:
        ok = logica.actualizar_estado(con, bache_id, cambio.estado, cambio.notas)
    except ValueError as e:
        raise HTTPException(422, str(e))
    if not ok:
        raise HTTPException(404, "No existe el bache %d" % bache_id)
    return logica.obtener_bache(con, bache_id)


@app.get("/reporte/{bache_id}", response_class=HTMLResponse)
def reporte(bache_id: int, con=Depends(db)):
    b = logica.obtener_bache(con, bache_id)
    if b is None:
        raise HTTPException(404, "No existe el bache %d" % bache_id)
    return reporte_html(b)


def reporte_html(b: dict) -> str:
    e = lambda v: html.escape(str(v if v is not None else "—"))  # noqa: E731
    fecha = lambda v: e(v[:16].replace("T", " ") if v else None)  # noqa: E731
    maps = "https://www.google.com/maps?q=%.7f,%.7f" % (b["lat"], b["lon"])
    osm = "https://www.openstreetmap.org/?mlat=%.7f&mlon=%.7f#map=19/%.7f/%.7f" % (
        b["lat"], b["lon"], b["lat"], b["lon"])
    fotos = ""
    if b.get("imagen"):
        fotos += '<figure><img src="/imagenes/%s"><figcaption>Cámara de la patrulla</figcaption></figure>' % e(b["imagen"])
    if b.get("cenital"):
        fotos += '<figure><img src="/imagenes/%s"><figcaption>Vista cenital con escala</figcaption></figure>' % e(b["cenital"])
    filas = "".join(
        "<tr><td>%s</td><td>%s</td><td>%.3f</td><td>%.0f × %.0f cm</td><td>%s</td></tr>"
        % (fecha(d["fecha"]), e(d["patrulla_id"]), d["area_m2"], d["largo_m"] * 100, d["ancho_m"] * 100,
           e(d["observaciones"])) for d in b["detecciones"])
    return """<!DOCTYPE html><html lang="es"><head><meta charset="utf-8">
<title>Reporte de bache #{id}</title>
<style>
 body{{font-family:system-ui,sans-serif;max-width:860px;margin:24px auto;padding:0 16px;color:#222}}
 h1{{font-size:22px;margin-bottom:4px}} .sub{{color:#666;margin-top:0}}
 .sev{{display:inline-block;padding:2px 10px;border-radius:12px;color:#fff;font-weight:600}}
 .grave{{background:#B0122E}} .moderado{{background:#E8730C}} .leve{{background:#3A86C8}}
 table{{border-collapse:collapse;width:100%;margin:12px 0}} td,th{{border:1px solid #ddd;padding:6px 8px;text-align:left;font-size:14px}}
 th{{background:#f4f4f4}} .fotos{{display:flex;gap:12px;flex-wrap:wrap}} figure{{margin:0;flex:1;min-width:260px}}
 img{{width:100%;border:1px solid #ccc;border-radius:4px}} figcaption{{font-size:12px;color:#666}}
 button{{padding:8px 14px;font-size:14px;cursor:pointer}} @media print{{button{{display:none}}}}
</style></head><body>
<button onclick="window.print()">Imprimir / guardar PDF</button>
<h1>Reporte de bache #{id}</h1>
<p class="sub">Generado automáticamente por Bachenator, detección de baches desde patrullas</p>
<p><span class="sev {sev}">{sev}</span> &nbsp; Prioridad <b>{prio}</b> &nbsp; Estado: <b>{estado}</b></p>
<table>
 <tr><th>Coordenadas</th><td>{lat:.7f}, {lon:.7f} — <a href="{maps}">Google Maps</a> · <a href="{osm}">OpenStreetMap</a></td></tr>
 <tr><th>Área estimada</th><td>{area:.3f} m²</td></tr>
 <tr><th>Dimensiones</th><td>{largo:.0f} × {ancho:.0f} cm (largo × ancho)</td></tr>
 <tr><th>Confirmaciones</th><td>{conf} pasadas · patrullas: {patrullas}</td></tr>
 <tr><th>Primera detección</th><td>{primera} ({dias} días)</td></tr>
 <tr><th>Última detección</th><td>{ultima}</td></tr>
 <tr><th>Notas</th><td>{notas}</td></tr>
</table>
<div class="fotos">{fotos}</div>
<h2 style="font-size:16px">Historial de detecciones</h2>
<table><tr><th>Fecha</th><th>Patrulla</th><th>Área m²</th><th>Medidas</th><th>Vistas</th></tr>{filas}</table>
<p class="sub" style="font-size:12px">Medidas estimadas por visión computacional con corrección de perspectiva;
verificar en sitio antes de cotizar material.</p>
</body></html>""".format(
        id=b["id"], sev=e(b["severidad"]), prio=b["prioridad"], estado=e(b["estado"]).replace("_", " "),
        lat=b["lat"], lon=b["lon"], maps=maps, osm=osm, area=b["area_m2"] or 0,
        largo=(b["largo_m"] or 0) * 100, ancho=(b["ancho_m"] or 0) * 100, conf=b["confirmaciones"],
        patrullas=e(", ".join(b["patrullas"]) or "—"), primera=fecha(b["primera_vez"]), dias=b["dias_abierto"],
        ultima=fecha(b["ultima_vez"]), notas=e(b["notas"] or "—"), fotos=fotos, filas=filas)
