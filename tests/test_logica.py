import base64
import uuid

import pytest

from servidor import logica
from sih.gps import desplazar

JPG = base64.b64encode(b"\xff\xd8\xff\xe0 imagen falsa").decode()


def det(lat, lon, area=0.3, largo=0.7, ancho=0.5, patrulla="PT-1", **extra):
    d = {"id": str(uuid.uuid4()), "patrulla_id": patrulla, "fecha": "2026-11-20T10:00:00-06:00",
         "lat": lat, "lon": lon, "area_m2": area, "largo_m": largo, "ancho_m": ancho,
         "confianza": 0.8, "observaciones": 10, "imagen_jpg_b64": JPG}
    d.update(extra)
    return d


@pytest.fixture
def con(tmp_path):
    c = logica.conectar(str(tmp_path / "sih.db"))
    yield c
    c.close()


def test_deduplica_y_promedia(con, tmp_path):
    lat, lon = 19.4326, -99.1332
    r1 = logica.registrar_deteccion(con, det(lat, lon, area=0.30), str(tmp_path / "img"))
    lat2, lon2 = desplazar(lat, lon, 30, 3.0, 1.0)            # ~3 m: mismo bache
    r2 = logica.registrar_deteccion(con, det(lat2, lon2, area=0.40, patrulla="PT-2"), str(tmp_path / "img"))
    lat3, lon3 = desplazar(lat, lon, 30, 40.0, 0.0)           # 40 m: otro bache
    r3 = logica.registrar_deteccion(con, det(lat3, lon3), str(tmp_path / "img"))
    assert r1["nuevo"] and not r2["nuevo"] and r3["nuevo"]
    assert r1["bache_id"] == r2["bache_id"] != r3["bache_id"]

    b = logica.obtener_bache(con, r1["bache_id"])
    assert b["confirmaciones"] == 2
    assert b["area_m2"] == pytest.approx(0.35)
    assert b["patrullas"] == ["PT-1", "PT-2"]
    assert len(b["detecciones"]) == 2
    assert (tmp_path / "img" / ("%s_foto.jpg" % b["detecciones"][0]["id"])).exists()


def test_reenvio_idempotente(con, tmp_path):
    d = det(19.4, -99.1)
    a = logica.registrar_deteccion(con, d, str(tmp_path))
    b = logica.registrar_deteccion(con, d, str(tmp_path))
    assert b["duplicada"] and a["bache_id"] == b["bache_id"]
    assert logica.obtener_bache(con, a["bache_id"])["confirmaciones"] == 1


def test_reparado_no_absorbe_nuevas(con, tmp_path):
    r1 = logica.registrar_deteccion(con, det(19.4, -99.1), str(tmp_path))
    assert logica.actualizar_estado(con, r1["bache_id"], "reparado")
    r2 = logica.registrar_deteccion(con, det(19.4, -99.1), str(tmp_path))
    assert r2["nuevo"] and r2["bache_id"] != r1["bache_id"]
    with pytest.raises(ValueError):
        logica.actualizar_estado(con, r1["bache_id"], "inventado")


def test_prioridad_y_orden(con, tmp_path):
    logica.registrar_deteccion(con, det(19.40, -99.10, area=0.05, largo=0.3), str(tmp_path))
    g = logica.registrar_deteccion(con, det(19.41, -99.10, area=0.8, largo=1.2), str(tmp_path))
    lista = logica.listar_baches(con)
    assert lista[0]["id"] == g["bache_id"] and lista[0]["severidad"] == "grave"
    assert lista[0]["prioridad"] > lista[1]["prioridad"] > 0
    r = logica.resumen(con)
    assert r["total"] == 2 and r["abiertos_por_severidad"]["grave"] == 1
    gj = logica.a_geojson(lista)
    assert gj["features"][0]["geometry"]["coordinates"] == [lista[0]["lon"], lista[0]["lat"]]


def test_sin_coordenadas(con, tmp_path):
    with pytest.raises(ValueError):
        logica.registrar_deteccion(con, det(None, None), str(tmp_path))


def test_semilla_demo(con, tmp_path):
    from servidor.semilla import cargar_demo

    n = cargar_demo(con, str(tmp_path / "img"))
    assert n > 0
    baches = logica.listar_baches(con)
    assert len(baches) == 16
    assert sum(b["confirmaciones"] > 1 for b in baches) == 8
    assert cargar_demo(con, str(tmp_path / "img")) == 0   # no duplica si ya hay datos


def test_estadisticas_periodo(con, tmp_path):
    import datetime as dt
    from servidor.semilla import cargar_demo, cargar_historial

    cargar_demo(con, str(tmp_path / "img"))
    assert cargar_historial(con, str(tmp_path / "img"), n=120) == 120
    hoy = dt.date.today()
    e = logica.estadisticas(con, (hoy - dt.timedelta(days=200)).isoformat(), hoy.isoformat(), "semana")
    total = sum(sum(v) for v in e["nuevos"].values())
    assert total == e["resumen"]["detectados"] == len(e["calor"]) == 136
    assert sum(e["reparados"]) == e["resumen"]["reparados"]
    assert e["pendientes"][-1] == sum(1 for b in logica.listar_baches(con) if b["estado"] in ("pendiente", "en_proceso"))
    # Marcar reparado guarda la fecha y aparece en las estadísticas de hoy.
    b = logica.listar_baches(con, "pendiente")[0]
    antes = logica.estadisticas(con, hoy.isoformat(), hoy.isoformat())["resumen"]["reparados"]
    logica.actualizar_estado(con, b["id"], "reparado")
    assert logica.estadisticas(con, hoy.isoformat(), hoy.isoformat())["resumen"]["reparados"] == antes + 1
