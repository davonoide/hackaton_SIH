import numpy as np
import pytest

from sih.camara_virtual import CamaraVirtual
from sih.geometria import (Calibracion, imagen_a_piso, medir_poligono, ordenar_esquinas,
                           piso_a_imagen, puntos_piso_rectangulo)


def calibrar(cam, ancho=2.0, largo=4.0, dist=3.0, desplazamiento=0.0):
    piso = puntos_piso_rectangulo(ancho, largo, dist, desplazamiento)
    u, v, ok = cam.piso_a_imagen(piso[:, 0], piso[:, 1])
    assert ok.all()
    pts = np.stack([u, v], 1)[[3, 1, 0, 2]]  # desordenados a propósito
    return Calibracion.desde_puntos(pts, (cam.ancho, cam.alto), ancho, largo, dist, desplazamiento)


def test_ordenar_esquinas():
    pts = [[900, 540], [500, 340], [350, 545], [770, 335]]
    o = ordenar_esquinas(pts)
    assert o.tolist() == [[500, 340], [770, 335], [900, 540], [350, 545]]


@pytest.mark.parametrize("altura,inclinacion", [(1.2, 8.0), (1.4, 12.0), (1.8, 20.0)])
def test_cuadro_de_medio_metro(altura, inclinacion):
    cam = CamaraVirtual(altura_m=altura, inclinacion_deg=inclinacion)
    cal = calibrar(cam)
    cuadro = np.array([[0.45, 7.75], [0.95, 7.75], [0.95, 8.25], [0.45, 8.25]])
    u, v, _ = cam.piso_a_imagen(cuadro[:, 0], cuadro[:, 1])
    m = medir_poligono(cal.H, np.stack([u, v], 1), (cam.ancho, cam.alto))
    assert m.valido and m.completo
    assert m.area_m2 == pytest.approx(0.25, rel=1e-3)
    assert m.largo_m == pytest.approx(0.5, rel=1e-3)
    assert m.centro_x_m == pytest.approx(0.7, abs=1e-3)
    assert m.centro_y_m == pytest.approx(8.0, abs=1e-3)


def test_horizonte_invalido():
    cam = CamaraVirtual()
    cal = calibrar(cam)
    _, ok = imagen_a_piso(cal.H, [[640, 5], [640, 700]])
    assert ok.tolist() == [False, True]
    _, ok = piso_a_imagen(cal.H_inv, [[0, -2.0], [0, 10.0]])
    assert ok.tolist() == [False, True]
    m = medir_poligono(cal.H, [[600, 5], [700, 5], [700, 60], [600, 60]], (cam.ancho, cam.alto))
    assert not m.valido


def test_borde_incompleto():
    cam = CamaraVirtual()
    cal = calibrar(cam)
    m = medir_poligono(cal.H, [[600, 650], [700, 650], [700, 719], [600, 719]], (cam.ancho, cam.alto))
    assert m.valido and not m.completo


def test_guardar_cargar_y_escalar(tmp_path):
    cam = CamaraVirtual()
    cal = calibrar(cam, desplazamiento=0.4)
    ruta = tmp_path / "cal.json"
    cal.guardar(str(ruta))
    cal2 = Calibracion.cargar(str(ruta))
    assert np.allclose(cal.H, cal2.H)
    # A la mitad de resolución, el mismo píxel (escalado) cae en el mismo punto del piso.
    media = cal2.escalada_a(640, 360)
    a, _ = imagen_a_piso(cal.H, [[700, 600]])
    b, _ = imagen_a_piso(media.H, [[350, 300]])
    assert np.allclose(a, b, atol=1e-6)
