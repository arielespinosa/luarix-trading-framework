# -*- coding: utf-8 -*-
"""Un caso numerico por metrica publicada de `BacktestStats`.

Por que existe: de las ~25 metricas que esta clase publica, SOLO `pnl` y
`win_rate` tenian un test que fijara su valor. Asi entro el defecto del
drawdown maximo (corregido el 2026-12-06), y asi seguirian entrando los
demas. Esto es la tarea F2.1 del plan de remediacion: escribir los casos
PRIMERO, y que los que fallen sean la lista de trabajo real.

Criterio para cada aserción, en este orden de preferencia:

1. un numero literal, cuando la metrica se calcula a mano sin ambiguedad;
2. una **implementacion de referencia escrita en el test** desde la
   definicion canonica, cuando el numero literal no se puede teclear con
   honestidad (CAGR, Sharpe). Nunca una copia de la implementacion de
   produccion: eso solo probaria que el codigo es igual a si mismo.

Lo que este fichero NO hace: juzgar si la CONVENCION elegida es la correcta
(Sharpe mensual contra diario, por ejemplo). Eso es una decision de producto
y vive en el plan, no en un test.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta

import pytest

from luarix_trading.core.stats import BacktestStats

ENERO = datetime(2026, 1, 1)


def _dia(n: int) -> datetime:
    """Dia `n` de enero de 2026, para que las fechas se lean solas."""
    return datetime(2026, 1, n)


class _Operacion:
    """Una operacion LONG de cantidad 1, asi que su PnL es `salida - entrada`."""

    def __init__(self, entry_id, entrada, salida, motivo, dia_fill, dia_salida):
        self.entry_id = entry_id
        self.entrada = entrada
        self.salida = salida
        self.motivo = motivo
        self.dia_fill = dia_fill
        self.dia_salida = dia_salida

    @property
    def pnl(self) -> float:
        return self.salida - self.entrada


#: Cuatro operaciones cerradas, en orden de cierre: gana, pierde, gana, pierde.
#: Los PnL (+20, -10, +50, -5) suman 55 y estan elegidos para que ninguna
#: metrica derivada empate con otra por casualidad.
_OPERACIONES = [
    _Operacion("t1", 100.0, 120.0, "TP", dia_fill=1, dia_salida=2),    # +20, 1 vela
    _Operacion("t2", 100.0, 90.0, "SL", dia_fill=3, dia_salida=5),     # -10, 2 velas
    _Operacion("t3", 100.0, 150.0, "TP", dia_fill=6, dia_salida=10),   # +50, 4 velas
    _Operacion("t4", 100.0, 95.0, "SL", dia_fill=11, dia_salida=12),   # -5,  1 vela
]


@pytest.fixture
def stats() -> BacktestStats:
    """Las cuatro operaciones, mas una curva de capital que acaba en 1055.

    La curva se mueve 1000 -> 1020 -> 1010 -> 1060 -> 1055 para que haya un
    drawdown y un run-up de valor conocido, y termina en el capital que
    corresponde a la suma de los PnL (1000 + 55), de modo que `total_pnl`
    -- que se calcula como `capital - initial_capital`, no sumando
    operaciones -- coincida con esa suma y el test no dependa de comisiones.
    """
    s = BacktestStats(initial_capital=1000.0, symbol="BTCUSDT", start_time=_dia(1), timeframe="1d")
    for op in _OPERACIONES:
        s.on_signal(op.entry_id, "LONG", _dia(op.dia_fill))
        s.on_fill(op.entry_id, op.entrada, None, None, _dia(op.dia_fill), 1.0, "LONG")
        cerrar = s.on_tp_hit if op.motivo == "TP" else s.on_sl_hit
        cerrar(op.entry_id, op.salida, _dia(op.dia_salida))
    for dia, capital in ((1, 1000.0), (3, 1020.0), (5, 1010.0), (10, 1060.0), (11, 1055.0)):
        s.update_capital(capital, timestamp=_dia(dia))
    s.finish(end_time=_dia(11))
    return s


# --- Conteos y tasas --------------------------------------------------------


def test_los_conteos_de_operaciones(stats: BacktestStats) -> None:
    assert stats.n_trades == 4
    assert stats.n_tp == 2
    assert stats.n_sl == 2
    assert stats.win_rate == 50.0


def test_todas_son_largas_en_este_escenario(stats: BacktestStats) -> None:
    assert stats.long_trades == 4
    assert stats.short_trades == 0
    assert stats.long_win_rate == 50.0


def test_el_pnl_de_cada_operacion(stats: BacktestStats) -> None:
    assert [stats.trades[op.entry_id].pnl for op in _OPERACIONES] == [20.0, -10.0, 50.0, -5.0]


def test_el_porcentaje_de_cada_operacion_va_contra_el_nocional_de_entrada(stats: BacktestStats) -> None:
    """`pnl_pct = pnl / (precio_entrada * cantidad)`. Con entrada 100 y
    cantidad 1, +20 son el 20 %."""
    assert stats.trades["t1"].pnl_pct == 20.0
    assert stats.trades["t2"].pnl_pct == -10.0


# --- Resultado agregado -----------------------------------------------------


def test_el_resultado_total_y_su_porcentaje(stats: BacktestStats) -> None:
    assert stats.total_pnl == 55.0
    assert stats.total_pnl_pct == 5.5


def test_beneficio_y_perdida_brutos(stats: BacktestStats) -> None:
    assert stats.gross_profit == 70.0   # 20 + 50
    assert stats.gross_loss == 15.0     # |-10| + |-5|


def test_el_factor_de_beneficio(stats: BacktestStats) -> None:
    assert stats.profit_factor == pytest.approx(70.0 / 15.0)


def test_sin_perdidas_el_factor_de_beneficio_es_infinito(stats: BacktestStats) -> None:
    """Documentado a proposito: el serializador lo convierte en `None` al
    publicarlo, y conviene que el test diga que ese `inf` es intencional y no
    una division por cero que se cole."""
    s = BacktestStats(initial_capital=1000.0)
    s.on_signal("w", "LONG", _dia(1))
    s.on_fill("w", 100.0, None, None, _dia(1), 1.0, "LONG")
    s.on_tp_hit("w", 110.0, _dia(2))

    assert s.profit_factor == math.inf


def test_medias_y_extremos_por_operacion(stats: BacktestStats) -> None:
    assert stats.avg_win == 35.0        # (20 + 50) / 2
    assert stats.avg_loss == -7.5       # (-10 + -5) / 2
    assert stats.largest_win == 50.0
    assert stats.largest_loss == -10.0


def test_la_esperanza_matematica(stats: BacktestStats) -> None:
    """`total_pnl / n_trades` = 55/4. Ojo: el numerador es la variacion de
    CAPITAL, no la suma de operaciones cerradas -- en esta curva coinciden a
    proposito para que el test no dependa de comisiones."""
    assert stats.expectancy == pytest.approx(13.75)


def test_la_operacion_media_es_hoy_la_misma_expresion_que_la_esperanza(stats: BacktestStats) -> None:
    """`avg_trade` y `expectancy` son literalmente la misma formula, y las dos
    se publican por separado. Queda fijado para que, si alguna vez se separan,
    sea una decision y no un accidente."""
    assert stats.avg_trade == stats.expectancy


# --- Rachas -----------------------------------------------------------------


def test_las_rachas_consecutivas(stats: BacktestStats) -> None:
    """La secuencia de cierres es G, P, G, P: ninguna racha pasa de 1."""
    assert stats.max_consecutive_wins == 1
    assert stats.max_consecutive_losses == 1


def test_la_mejor_y_la_peor_racha_en_dinero(stats: BacktestStats) -> None:
    """Suma acumulada de la mejor racha ganadora y de la peor perdedora. Con
    rachas de una sola operacion, son la mejor y la peor."""
    assert stats.best_run == 50.0
    assert stats.worst_run == -10.0


def test_una_racha_de_varias_se_suma(stats: BacktestStats) -> None:
    s = BacktestStats(initial_capital=1000.0)
    for i, (salida, motivo) in enumerate(((120.0, "TP"), (130.0, "TP"), (90.0, "SL")), start=1):
        s.on_signal(f"e{i}", "LONG", _dia(i))
        s.on_fill(f"e{i}", 100.0, None, None, _dia(i), 1.0, "LONG")
        (s.on_tp_hit if motivo == "TP" else s.on_sl_hit)(f"e{i}", salida, _dia(i + 1))

    assert s.max_consecutive_wins == 2
    assert s.best_run == 50.0   # 20 + 30
    assert s.worst_run == -10.0


# --- Velas por operacion ----------------------------------------------------


def test_velas_por_operacion(stats: BacktestStats) -> None:
    """Duraciones de 1, 2, 4 y 1 dias con temporalidad diaria."""
    assert stats.avg_bars_in_trades == pytest.approx(2.0)      # (1+2+4+1)/4
    assert stats.avg_bars_in_winners == pytest.approx(2.5)     # (1+4)/2
    assert stats.avg_bars_in_losers == pytest.approx(1.5)      # (2+1)/2


def test_sin_temporalidad_no_se_puede_contar_en_velas(stats: BacktestStats) -> None:
    s = BacktestStats(initial_capital=1000.0)  # timeframe=None
    s.on_signal("e", "LONG", _dia(1))
    s.on_fill("e", 100.0, None, None, _dia(1), 1.0, "LONG")
    s.on_tp_hit("e", 110.0, _dia(3))

    assert s.avg_bars_in_trades == 0.0


# --- Curva de capital -------------------------------------------------------


def test_el_drawdown_de_la_curva(stats: BacktestStats) -> None:
    """1020 -> 1010 son 10 $ sobre un pico de 1020; 1060 -> 1055 son 5 $ sobre
    1060. El peor en dinero y en porcentaje es el primero."""
    assert stats.max_drawdown == 10.0
    assert stats.max_drawdown_pct == pytest.approx(10.0 / 1020.0 * 100)


def test_el_run_up_de_la_curva(stats: BacktestStats) -> None:
    """Un tramo de subida se cuenta cuando la curva RECUPERA su pico anterior:
    de 1010 sube a 1060, son 50 $."""
    assert stats.max_run_up == 50.0


def test_el_drawdown_medio_de_los_tramos(stats: BacktestStats) -> None:
    """Solo hay un tramo de caida cerrado (1020 -> 1010): la media es el."""
    assert stats.avg_drawdown == pytest.approx(10.0)


# --- Tasas de calendario ----------------------------------------------------


def test_operaciones_por_dia(stats: BacktestStats) -> None:
    """4 operaciones en una ventana de 10 dias (1 -> 11 de enero)."""
    assert stats.trades_per_day == pytest.approx(0.4)


def test_la_tasa_anual_es_un_crecimiento_compuesto(stats: BacktestStats) -> None:
    """Definicion canonica de CAGR, escrita aqui: `(final/inicial)^(1/anos) - 1`
    con los anos de la ventana de calendario."""
    anos = 10 / 365.25
    esperado = ((1055.0 / 1000.0) ** (1 / anos) - 1) * 100

    assert stats.apr == pytest.approx(esperado)


def test_el_retorno_mensual_es_geometrico_y_no_una_media(stats: BacktestStats) -> None:
    """El nombre dice "medio" y la formula es una tasa COMPUESTA mensual, no
    la media de los retornos mensuales reales. Queda fijado tal como es: si
    alguna vez se cambia el nombre o la formula, que sea a la vista."""
    meses = 10 / 30.4375
    esperado = ((1055.0 / 1000.0) ** (1 / meses) - 1) * 100

    assert stats.avg_monthly_return == pytest.approx(esperado)


def test_una_corrida_en_perdida_total_no_revienta(stats: BacktestStats) -> None:
    """Capital final <= 0: la raiz de un negativo no existe, asi que las dos
    tasas devuelven el centinela -100."""
    s = BacktestStats(initial_capital=1000.0, start_time=_dia(1))
    s.update_capital(0.0, timestamp=_dia(11))
    s.finish(end_time=_dia(11))

    assert s.apr == -100.0
    assert s.avg_monthly_return == -100.0


# --- Sharpe y Sortino -------------------------------------------------------


_RF = 0.02
_PERIODOS = 365


def _curva_diaria(valores: list[float]) -> BacktestStats:
    """Un punto por dia, que es la granularidad a la que esta clase mide el
    riesgo desde el 2026-12-06 (ver `_daily_returns`)."""
    s = BacktestStats(initial_capital=valores[0], start_time=datetime(2026, 1, 1))
    for dia, valor in enumerate(valores, start=1):
        s.update_capital(valor, timestamp=_dia(dia))
    s.finish(end_time=_dia(len(valores)))
    return s


def _retornos(valores: list[float]) -> list[float]:
    """En FRACCION, que es la unidad de la formula compartida."""
    return [b / a - 1 for a, b in zip(valores, valores[1:])]


def _sharpe_canonico(retornos: list[float]) -> float:
    """Definicion de libro, escrita aqui y no copiada del codigo: exceso de
    retorno medio sobre su desviacion tipica MUESTRAL, anualizado por la raiz
    del numero de periodos del ano."""
    media = sum(retornos) / len(retornos)
    rf_periodo = _RF / _PERIODOS
    varianza = sum((r - media) ** 2 for r in retornos) / (len(retornos) - 1)
    return (media - rf_periodo) / math.sqrt(varianza) * math.sqrt(_PERIODOS)


_CURVA = [10_000.0, 10_200.0, 9_990.0, 10_400.0, 10_150.0, 10_500.0]


def test_sharpe_contra_la_definicion_canonica() -> None:
    """Seis puntos diarios -> cinco retornos. El tramo
    `capital_inicial -> cierre del primer dia` NO entra: los retornos salen de
    puntos CONSECUTIVOS de la curva registrada. Es una propiedad del codigo, y
    queda fijada."""
    stats = _curva_diaria(_CURVA)

    assert stats.sharpe_ratio == pytest.approx(_sharpe_canonico(_retornos(_CURVA)))


def test_el_sharpe_resta_la_tasa_libre_de_riesgo() -> None:
    """Ganar lo que paga un bono no es merito. Con la tasa a 0 el ratio sube,
    y la diferencia es exactamente el termino que se resta."""
    stats_con_tasa = _curva_diaria(_CURVA)
    retornos = _retornos(_CURVA)
    media = sum(retornos) / len(retornos)
    varianza = sum((r - media) ** 2 for r in retornos) / (len(retornos) - 1)
    sin_tasa = media / math.sqrt(varianza) * math.sqrt(_PERIODOS)

    assert sin_tasa > stats_con_tasa.sharpe_ratio
    esperado = (_RF / _PERIODOS) / math.sqrt(varianza) * math.sqrt(_PERIODOS)
    assert sin_tasa - stats_con_tasa.sharpe_ratio == pytest.approx(esperado)


def test_se_anualiza_con_365_y_no_con_252() -> None:
    """Cripto opera todos los dias del año, fines de semana incluidos."""
    from luarix_trading.core.stats import PERIODS_PER_YEAR

    assert PERIODS_PER_YEAR == 365


def test_sin_dos_retornos_no_hay_ratio() -> None:
    """Con un solo retorno no hay desviacion tipica muestral que calcular."""
    stats = _curva_diaria([10_000.0, 11_000.0])

    assert stats.sharpe_ratio == 0.0
    assert stats.sortino_ratio == 0.0


def test_sortino_solo_castiga_la_volatilidad_a_la_baja() -> None:
    """Sortino usa la semidesviacion: solo los retornos negativos entran en el
    numerador de la varianza, pero el denominador es el total de periodos."""
    retornos = _retornos(_CURVA)
    media = sum(retornos) / len(retornos)
    rf_periodo = _RF / _PERIODOS
    bajada = [r for r in retornos if r < 0]
    semidesviacion = math.sqrt(sum(r ** 2 for r in bajada) / len(retornos))
    esperado = (media - rf_periodo) / semidesviacion * math.sqrt(_PERIODOS)

    stats = _curva_diaria(_CURVA)

    assert stats.sortino_ratio == pytest.approx(esperado)


def test_sortino_premia_lo_que_el_sharpe_castiga() -> None:
    """La razon de ser del Sortino: una curva con un salto grande AL ALZA
    tiene mucha volatilidad total pero poca a la baja, asi que su Sortino
    tiene que ser mejor que su Sharpe. A nadie le dolio nunca acertar."""
    stats = _curva_diaria([10_000.0, 10_050.0, 9_990.0, 13_000.0, 12_900.0, 13_100.0])

    assert stats.sortino_ratio > stats.sharpe_ratio


def test_sortino_de_una_curva_que_nunca_pierde_no_es_cero() -> None:
    """EL caso que importa. Sin ningun periodo perdedor no hay volatilidad a
    la baja, asi que el ratio no esta definido -- y desde luego no es `0.0`,
    que es lo que diria de una estrategia PLANA. La mejor curva posible no
    puede parecer la peor.
    """
    stats = _curva_diaria([10_000.0, 10_100.0, 10_250.0, 10_400.0, 10_600.0])

    assert stats.sharpe_ratio > 0, "control: Sharpe si tiene que ser positivo"
    assert stats.sortino_ratio is None


# --- Calmar -----------------------------------------------------------------


def test_el_calmar_es_retorno_anual_sobre_el_peor_drawdown(stats: BacktestStats) -> None:
    """La cifra que responde "cuanto puede dolerme esto, y me compensa": un
    Calmar de 2 dice que el retorno anual es el doble de la peor caida que
    hubo que aguantar."""
    assert stats.calmar_ratio == pytest.approx(stats.apr / stats.max_drawdown_pct)


def test_sin_drawdown_el_calmar_no_esta_definido() -> None:
    """Dividir por cero. `None` y no un numero enorme: "insuperable" y "no
    medible" no son lo mismo."""
    stats = _curva_diaria([10_000.0, 10_100.0, 10_250.0])

    assert stats.max_drawdown_pct == 0.0
    assert stats.calmar_ratio is None


def test_la_misma_ganancia_con_mas_dolor_da_un_calmar_peor() -> None:
    """La propiedad que hace util la metrica: dos curvas que acaban igual, la
    que pasa por una caida mas honda puntua peor."""
    suave = _curva_diaria([10_000.0, 10_100.0, 10_050.0, 10_300.0])
    brusca = _curva_diaria([10_000.0, 10_100.0, 8_000.0, 10_300.0])

    assert suave.calmar_ratio > brusca.calmar_ratio
