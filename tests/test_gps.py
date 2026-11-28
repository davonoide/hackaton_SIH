import pytest

from sih.gps import (Fix, HistorialGPS, checksum_valido, desplazar, distancia_m, parsear_nmea,
                     rumbo_entre)

RMC = "$GPRMC,123519,A,4807.038,N,01131.000,E,022.4,084.4,230394,003.1,W*6A"
GGA = "$GPGGA,123519,4807.038,N,01131.000,E,1,08,0.9,545.4,M,46.9,M,,*47"


def test_checksum():
    assert checksum_valido(RMC)
    assert not checksum_valido(RMC[:-2] + "00")


def test_rmc():
    d = parsear_nmea(RMC)
    assert d["valido"]
    assert d["lat"] == pytest.approx(48.1173, abs=1e-4)
    assert d["lon"] == pytest.approx(11.516667, abs=1e-5)
    assert d["rumbo"] == pytest.approx(84.4)
    assert d["velocidad_kmh"] == pytest.approx(22.4 * 1.852)


def test_gga():
    d = parsear_nmea(GGA)
    assert d["valido"] and d["satelites"] == 8 and d["hdop"] == pytest.approx(0.9)


def test_desplazar_y_distancia():
    lat, lon = 19.4326, -99.1332
    lat2, lon2 = desplazar(lat, lon, 0.0, 100.0, 0.0)          # 100 m al norte
    assert distancia_m(lat, lon, lat2, lon2) == pytest.approx(100.0, rel=1e-3)
    assert rumbo_entre(lat, lon, lat2, lon2) == pytest.approx(0.0, abs=0.01)
    lat3, lon3 = desplazar(lat, lon, 90.0, 10.0, 5.0)          # hacia el este, 5 m a la derecha (sur)
    assert lat3 < lat and lon3 > lon
    assert distancia_m(lat, lon, lat3, lon3) == pytest.approx((10 ** 2 + 5 ** 2) ** 0.5, rel=1e-3)


def test_interpolacion_y_rumbo_a_baja_velocidad():
    h = HistorialGPS(velocidad_min_rumbo_kmh=5)
    lat0, lon0 = 19.4, -99.1
    lat1, lon1 = desplazar(lat0, lon0, 45.0, 10.0, 0.0)
    h.agregar(Fix(t=0.0, lat=lat0, lon=lon0, rumbo=45.0, velocidad_kmh=36))
    h.agregar(Fix(t=1.0, lat=lat1, lon=lon1, rumbo=47.0, velocidad_kmh=36))
    medio = h.fix_en(0.5)
    assert distancia_m(lat0, lon0, medio.lat, medio.lon) == pytest.approx(5.0, rel=1e-2)
    assert medio.rumbo == pytest.approx(46.0)
    # Detenido: el GPS manda rumbo basura, se conserva el último bueno.
    h.agregar(Fix(t=2.0, lat=lat1, lon=lon1, rumbo=271.0, velocidad_kmh=0.5))
    assert h.fix_en(2.0).rumbo == pytest.approx(47.0)
    assert h.fix_en(100.0) is None   # demasiado lejos del último fix
