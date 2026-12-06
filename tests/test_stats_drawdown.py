# -*- coding: utf-8 -*-
"""El drawdown maximo, fijado con casos de resultado conocido.

Por que existe este fichero: `max_drawdown_pct` dividia el peor drawdown en
dolares entre el pico GLOBAL de la curva, no entre el pico vigente cuando ese
drawdown ocurrio. Eso **subestima el riesgo**, y el drawdown maximo es
justamente la cifra con la que alguien decide cuanto dinero arriesga.

Nadie lo habia notado porque ninguna metrica de `BacktestStats` tenia un test
numerico: el unico que habia fijaba `pnl` y `win_rate`. La leccion no es la
formula, es esa.

La definicion canonica es `max_t (pico_t - eq_t) / pico_t`, con `pico_t` el
maximo acumulado HASTA ese instante. Es la que ya usaban, bien, el marketplace
(`marketplace/services/stats.py`) y el Monte Carlo
(`trading/simulations/montecarlo/metrics.py`) del web server: la mala era la
del motor, que es la mas visible.
"""
from __future__ import annotations

from datetime import datetime

from luarix_trading.core.stats import BacktestStats


def _stats_con_curva(valores: list[float]) -> BacktestStats:
    stats = BacktestStats(initial_capital=valores[0])
    for dia, valor in enumerate(valores, start=1):
        stats.update_capital(valor, timestamp=datetime(2026, 1, dia))
    return stats


def test_el_pico_vigente_manda_y_no_el_global() -> None:
    """EL caso que destapo el defecto.

    La curva cae de 150 a 75: son 75 dolares, que sobre el pico vigente (150)
    es el 50 %. El codigo dividia entre el pico global (200, alcanzado
    DESPUES) y reportaba 37,5 %.
    """
    stats = _stats_con_curva([100.0, 150.0, 75.0, 200.0, 150.0])

    assert stats.max_drawdown == 75.0
    assert stats.max_drawdown_pct == 50.0


def test_una_curva_que_solo_sube_no_tiene_drawdown() -> None:
    stats = _stats_con_curva([100.0, 120.0, 140.0])

    assert stats.max_drawdown == 0.0
    assert stats.max_drawdown_pct == 0.0


def test_la_caida_mas_profunda_en_porcentaje_es_la_que_cuenta() -> None:
    """Dos tramos: -20 % desde 100 y -25 % desde 200. El segundo pierde mas
    dolares (50 contra 20) y ademas es peor en porcentaje, asi que los dos
    criterios coinciden; el test fija que el porcentaje sale del pico de SU
    tramo (200), no del global."""
    stats = _stats_con_curva([100.0, 80.0, 200.0, 150.0])

    assert stats.max_drawdown == 50.0
    assert stats.max_drawdown_pct == 25.0


def test_el_peor_en_dolares_y_el_peor_en_porcentaje_pueden_no_ser_el_mismo() -> None:
    """El caso incomodo, y la razon de que las dos metricas se midan aparte.

    Tramo A: 100 -> 50, son 50 dolares y el 50 %.
    Tramo B: 1000 -> 900, son 100 dolares y solo el 10 %.
    El peor en dolares es B; el peor en porcentaje es A. `max_drawdown` tiene
    que dar 100 y `max_drawdown_pct` 50: no son el mismo tramo, asi que
    derivar uno del otro -- que es lo que hacia el codigo viejo -- no puede
    estar bien ni arreglando el denominador.
    """
    stats = _stats_con_curva([100.0, 50.0, 1000.0, 900.0])

    assert stats.max_drawdown == 100.0
    assert stats.max_drawdown_pct == 50.0


def test_sin_curva_no_hay_drawdown() -> None:
    stats = BacktestStats(initial_capital=1_000.0)

    assert stats.max_drawdown == 0.0
    assert stats.max_drawdown_pct == 0.0
