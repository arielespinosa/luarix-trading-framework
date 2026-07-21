# Testing

## Correr la suite

```bash
cd nexora-trading-framework
pytest pandas_luarix/test_pandas_luarix.py -v
```

Al momento de escribir esta página: **20/20 tests pasan**.

```text
pandas_luarix\test_pandas_luarix.py::test_accessors_register_on_import PASSED
pandas_luarix\test_pandas_luarix.py::test_missing_columns_raises_value_error PASSED
pandas_luarix\test_pandas_luarix.py::test_insufficient_rows_raises_value_error PASSED
pandas_luarix\test_pandas_luarix.py::test_invalid_choice_params_raise PASSED
pandas_luarix\test_pandas_luarix.py::test_no_crash_at_minimum_row_boundary PASSED
pandas_luarix\test_pandas_luarix.py::test_swings_returns_row_subset_of_df PASSED
pandas_luarix\test_pandas_luarix.py::test_swing_high_low_include_mitigated_toggles_count PASSED
pandas_luarix\test_pandas_luarix.py::test_equal_high_pct_range_detects_engineered_pair PASSED
pandas_luarix\test_pandas_luarix.py::test_equal_high_atr_pivot_runs_and_returns_groups PASSED
pandas_luarix\test_pandas_luarix.py::test_equal_high_low_composed_returns_two_lists PASSED
pandas_luarix\test_pandas_luarix.py::test_bos_choch_returns_expected_columns PASSED
pandas_luarix\test_pandas_luarix.py::test_order_blocks_top_bottom_bounds PASSED
pandas_luarix\test_pandas_luarix.py::test_order_blocks_mitigated_retained_not_dropped PASSED
pandas_luarix\test_pandas_luarix.py::test_order_blocks_composed_adds_direction_column PASSED
pandas_luarix\test_pandas_luarix.py::test_fair_value_gaps_detects_engineered_gap PASSED
pandas_luarix\test_pandas_luarix.py::test_fair_value_gaps_include_filled_toggle PASSED
pandas_luarix\test_pandas_luarix.py::test_fair_value_gaps_min_gap_atr_multiple_filters PASSED
pandas_luarix\test_pandas_luarix.py::test_liquidity_sweep_detects_engineered_stop_hunt PASSED
pandas_luarix\test_pandas_luarix.py::test_real_data_smoke_all_public_methods PASSED
pandas_luarix\test_pandas_luarix.py::test_equal_high_low_matches_reference_smc_indicator PASSED

20 passed in 1.49s
```

!!! danger "No corre en un checkout aislado de solo `pandas_luarix` — asume el monorepo completo"
    Un test, `test_equal_high_low_matches_reference_smc_indicator`, hace:
    ```python
    from app.tradingview.smc_indicator import SMCIndicator
    from app.tradingview.types import SMCConfig
    ```
    Esto importa el port bar-a-bar (estilo Pine Script) que vive en `app/`, **fuera** de `pandas_luarix/` — el propio código lo comenta explícitamente: `pandas_luarix` se mantiene independiente de `app/tradingview` en producción, ese import es *solo* para esta comparación de regresión puntual. Consecuencia real: si alguna vez se extrae `pandas_luarix` como paquete standalone (fuera de este monorepo), este test específico **no correrá** — no por un bug, sino porque su dependencia (`app.tradingview`) no estaría disponible. El resto de la suite (19/20 tests) sí es completamente autocontenida.

## Qué cubre la suite (grupos de tests)

- **Registro y validación** (4 tests): que los 3 accessors se registren al importar, que columnas OHLC faltantes o filas insuficientes levanten `ValueError`, que un valor de enum inválido (ej. `method="bogus"`) también levante `ValueError` en vez de fallar en silencio.
- **`swings`/`swing_high`/`swing_low`** (2 tests): que el resultado sea subconjunto de filas de `df`, que `include_mitigated` cambie la cuenta de resultados.
- **`equal_high`/`equal_high_low`** (3 tests): detección del par engineered en las barras 30/150 con `method="pct_range"`, que `method="atr_pivot"` corra sin errores, que `equal_high_low` devuelva la tupla de 2 listas.
- **`bos_choch`/`order_blocks`** (4 tests): columnas esperadas, `top >= bottom` siempre, que un order block mitigado **no** se descarte (se mantiene con `mitigated=True`, no se filtra), que la versión combinada agregue `direction`.
- **`fair_value_gaps`** (3 tests): detección del gap engineered en 100-102, que `include_filled` cambie qué se devuelve, que `min_gap_atr_multiple` filtre por tamaño.
- **`liquidity_sweep`** (1 test): detección del stop-hunt engineered en la barra 70.
- **Smoke test con datos reales** (1 test, `test_real_data_smoke_all_public_methods`): corre casi todos los métodos de `.smc` sobre velas diarias reales de BTCUSDT (`backtests_data/BTCUSDT/1d.csv`, un CSV fuera del paquete — otra dependencia implícita del monorepo, aunque menos grave que la del punto anterior porque solo afecta este smoke test).
- **Regresión contra el port de referencia** (1 test, el de `app.tradingview.smc_indicator` mencionado arriba).

## Datos de prueba: `synthetic_ohlc`

La mayoría de los tests comparten un fixture (`synthetic_ohlc`, function-scoped) — un zigzag senoidal de 260 barras con 4 anomalías construidas a mano en posiciones conocidas: un FVG alcista (barras 100-102, rellenado en la 110), un par de altos iguales (barras 30/150), y un swing low aislado (barra 60) barrido en la barra 70. Todos los ejemplos de código de este sitio (páginas de `.smc`, `.indicators`, `.analysis`) usan exactamente este mismo generador — así el output mostrado en la documentación es reproducible corriendo el mismo código.

## `pandas_luarix/tests/` — no es infraestructura de test

Existe un subpaquete `pandas_luarix/tests/` (con `__init__.py` y `builders.py`) que **no** es donde vive la suite real (`test_pandas_luarix.py` está afuera, en la raíz del paquete, y no importa nada de `tests/`). Parece un scaffold huérfano de un refactor anterior — ver [Known Issues](known-issues.md) antes de asumir que hay que mantenerlo o extenderlo.
