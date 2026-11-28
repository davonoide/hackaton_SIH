import numpy as np
import pytest

from sih.agregador import Agregador
from sih.geometria import Medicion


def med(y, area, completo=True):
    return Medicion(valido=True, completo=completo, area_m2=area, largo_m=area ** 0.5,
                    ancho_m=area ** 0.5, centro_x_m=0.0, centro_y_m=y)


def test_usa_las_mediciones_mas_cercanas():
    ag = Agregador(cuadros_para_cerrar=3, min_observaciones=3, mejores_k=3)
    cuadro = np.zeros((10, 10, 3), np.uint8)
    poli = np.array([[1, 1], [5, 1], [5, 5]], np.float32)
    # Lejos mide peor (0.5); cerca mide bien (0.3).
    for i, (y, area) in enumerate([(11, 0.5), (9, 0.45), (7, 0.31), (5, 0.30), (4, 0.29)]):
        ag.observar(7, i, i / 10, med(y, area), 0.9, None, (19.0 + i * 1e-6, -99.0), cuadro, poli)
    assert ag.cerrar_inactivos(5) == []          # aún no pasan 3 cuadros
    reps = ag.cerrar_inactivos(9)
    assert len(reps) == 1
    r = reps[0]
    assert r.area_m2 == pytest.approx(0.30)
    assert r.observaciones == 5
    assert r.lat == pytest.approx(19.000002)
    assert r.medicion.centro_y_m == 4               # evidencia = la más cercana


def test_descarta_tracks_cortos():
    ag = Agregador(cuadros_para_cerrar=1, min_observaciones=3)
    c = np.zeros((4, 4, 3), np.uint8)
    p = np.zeros((3, 2), np.float32)
    ag.observar(1, 0, 0.0, med(6, 0.2), 0.5, None, None, c, p)
    assert ag.cerrar_todos() == []
