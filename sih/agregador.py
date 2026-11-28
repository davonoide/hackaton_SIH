"""Junta las observaciones de un mismo bache (mismo track) en un solo reporte.

Un bache aparece en decenas de cuadros mientras la patrulla se acerca. En
cada uno se mide y se georreferencia; cuando el bache sale de la imagen se
cierra el track y se genera UN reporte con:
  * medidas = mediana de las k observaciones más cercanas (las más precisas),
  * posición = mediana de todas las posiciones estimadas (reduce el error del GPS),
  * evidencia = el cuadro donde el bache se vio completo y más cerca.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from typing import Dict, List, Optional

import numpy as np

from .geometria import Medicion
from .gps import Fix


@dataclass
class Observacion:
    indice_cuadro: int
    t: float
    medicion: Medicion
    confianza: float
    lat: Optional[float] = None
    lon: Optional[float] = None
    hdop: Optional[float] = None


@dataclass
class BacheEnCurso:
    track_id: int
    observaciones: List[Observacion] = field(default_factory=list)
    ultimo_cuadro: int = 0
    mejor: Optional[Observacion] = None
    mejor_cuadro: Optional[np.ndarray] = None
    mejor_poligono_px: Optional[np.ndarray] = None


@dataclass
class ReporteBache:
    track_id: int
    t: float
    lat: Optional[float]
    lon: Optional[float]
    area_m2: float
    largo_m: float
    ancho_m: float
    distancia_m: float
    confianza: float
    observaciones: int
    hdop: Optional[float]
    cuadro: Optional[np.ndarray]
    poligono_px: Optional[np.ndarray]
    medicion: Optional[Medicion]


class Agregador:
    def __init__(self, cuadros_para_cerrar: int = 15, min_observaciones: int = 3, mejores_k: int = 5):
        self.cerrar_tras = cuadros_para_cerrar
        self.min_obs = min_observaciones
        self.k = mejores_k
        self._activos: Dict[int, BacheEnCurso] = {}

    def observar(self, track_id: int, indice_cuadro: int, t: float, med: Medicion, confianza: float,
                 fix: Optional[Fix], posicion: Optional[tuple], cuadro: np.ndarray,
                 poligono_px: np.ndarray) -> None:
        b = self._activos.get(track_id)
        if b is None:
            b = self._activos[track_id] = BacheEnCurso(track_id)
        obs = Observacion(indice_cuadro, t, med, confianza,
                          lat=posicion[0] if posicion else None,
                          lon=posicion[1] if posicion else None,
                          hdop=fix.hdop if fix else None)
        b.observaciones.append(obs)
        b.ultimo_cuadro = indice_cuadro
        # La mejor evidencia: completa y lo más cerca posible.
        if med.completo and (b.mejor is None or not b.mejor.medicion.completo
                             or med.centro_y_m < b.mejor.medicion.centro_y_m):
            b.mejor, b.mejor_cuadro, b.mejor_poligono_px = obs, cuadro.copy(), poligono_px.copy()
        elif b.mejor is None:
            b.mejor, b.mejor_cuadro, b.mejor_poligono_px = obs, cuadro.copy(), poligono_px.copy()

    def visto(self, track_id: int, indice_cuadro: int) -> None:
        """Marca un track como visto aunque no se haya podido medir en este cuadro."""
        if track_id in self._activos:
            self._activos[track_id].ultimo_cuadro = indice_cuadro

    def cerrar_inactivos(self, indice_cuadro: int) -> List[ReporteBache]:
        terminados = [tid for tid, b in self._activos.items()
                      if indice_cuadro - b.ultimo_cuadro > self.cerrar_tras]
        return [r for r in (self._cerrar(tid) for tid in terminados) if r is not None]

    def cerrar_todos(self) -> List[ReporteBache]:
        return [r for r in (self._cerrar(tid) for tid in list(self._activos)) if r is not None]

    def _cerrar(self, track_id: int) -> Optional[ReporteBache]:
        b = self._activos.pop(track_id)
        obs = b.observaciones
        if len(obs) < self.min_obs:
            return None  # muy pocas vistas: probablemente un falso positivo
        completas = [o for o in obs if o.medicion.completo] or obs
        cercanas = sorted(completas, key=lambda o: o.medicion.centro_y_m)[: self.k]
        con_pos = [o for o in obs if o.lat is not None]
        mediana = statistics.median
        return ReporteBache(
            track_id=track_id,
            t=b.mejor.t if b.mejor else obs[-1].t,
            lat=mediana([o.lat for o in con_pos]) if con_pos else None,
            lon=mediana([o.lon for o in con_pos]) if con_pos else None,
            area_m2=mediana([o.medicion.area_m2 for o in cercanas]),
            largo_m=mediana([o.medicion.largo_m for o in cercanas]),
            ancho_m=mediana([o.medicion.ancho_m for o in cercanas]),
            distancia_m=mediana([o.medicion.centro_y_m for o in cercanas]),
            confianza=float(np.mean([o.confianza for o in obs])),
            observaciones=len(obs),
            hdop=mediana([o.hdop for o in con_pos if o.hdop is not None]) if any(
                o.hdop is not None for o in con_pos) else None,
            cuadro=b.mejor_cuadro,
            poligono_px=b.mejor_poligono_px,
            medicion=b.mejor.medicion if b.mejor else None,
        )

    @property
    def activos(self) -> Dict[int, BacheEnCurso]:
        return self._activos
