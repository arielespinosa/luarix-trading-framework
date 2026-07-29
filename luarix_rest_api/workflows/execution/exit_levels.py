"""Dónde va el TP/SL de una posición, y -- lo importante -- CUÁNDO se decide.

# El problema que resuelve

Hasta ahora `stop-loss`/`take-profit` calculaban un PRECIO durante la pasada
del grafo, tomando como referencia `state.tick.close` (el cierre de la vela
que estaba corriendo), y lo dejaban en
`context_data["_internal"]["_pending_stop_loss"]`. Cuando la entrada llenaba,
`execution_report_bridge` colocaba el OCO con ese número.

Eso está mal en cuanto la entrada NO es a mercado. Caso real reportado:

    · Vela A (cierre 63.872): un `limit-order` deja la entrada en 60.000.
      `take-profit` (1%) escribe 64.510 y `stop-loss` (1%) escribe 63.233.
    · Vela B: el precio baja, la entrada llena a 60.000, y el motor coloca
      el OCO con 64.510 / 63.233.

El stop-loss de un LARGO comprado a 60.000 queda en 63.233, o sea POR ENCIMA
del precio de entrada. En el simulador salta en la misma vela (`_filled()`
compara `candle.low <= stop_price`, que ya se cumple); en un exchange real es
una orden que no significa nada. Y si la entrada tarda tres velas en llenar,
los niveles son los de la tercera, porque cada pasada pisaba los de la
anterior.

# La solución

Los nodos ya no calculan un precio: guardan un PLAN (la receta), y el precio
se resuelve en el instante del fill, con el `fill_price` REAL que informa el
broker. Un plan es un dict:

    {
      "kind": "percent",        # cómo se calcula
      "value": 2.0,             # el número del parámetro `value`
      "atr_mult": 0.5,          # el del parámetro `atrMultiplier`
      "refs": {...},            # estructura leída corriente arriba EN LA PASADA
      "preview": 63233.29,      # solo para mostrar en el log/panel, ver abajo
    }

`refs` existe porque las variantes basadas en estructura (Order Block, swing,
ATR, BB50) sólo pueden leerse mientras el grafo corre -- el nodo tiene los
cables; el bridge, que corre después y fuera del grafo, no. Así que la pasada
captura los NÚMEROS de referencia y el fill los combina con el precio real.

`preview` es el nivel que saldría si la entrada llenara al cierre de esa
misma vela. NO se usa para colocar nada: es lo que se enseña en el log y en
el panel para que el nodo siga diciendo algo legible cuando corre.

# Compatibilidad

`resolve_exit_level` acepta también un float pelado y lo devuelve tal cual.
Eso cubre un `WorkflowRun` que quedó a medias con el formato viejo en su
`context_data` (una entrada colocada antes de este cambio y llenada después),
sin necesidad de migrar datos vivos.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

# El catálogo guarda los `type` con guion ("structure-atr") y el código
# histórico los escribía con guion bajo ("structure_atr"). Los dos existen en
# grafos ya guardados -- y hasta ahora eso era un bug silencioso: el usuario
# elegía "Structure + ATR buffer" en el panel, se guardaba "structure-atr", y
# `_compute_exit_level` (que comparaba contra "structure_atr") no lo
# reconocía y caía al cálculo por porcentaje sin decir nada. Se normaliza acá
# de una vez para que las dos escrituras signifiquen lo mismo.
def normalize_kind(raw: object) -> str:
    return str(raw or "percent").strip().lower().replace("-", "_")


def _percent_level(fill_price: float, pct: float, direction: int, is_buy: bool) -> float:
    """El nivel a `pct`% del precio de entrada, en la dirección correcta.

    `direction` = -1 para stop-loss (en contra de la posición), +1 para
    take-profit (a favor). `is_buy` invierte el sentido para un corto."""
    sign = 1 if is_buy else -1
    return fill_price * (1 + sign * direction * pct / 100)


def _structure_atr_level(refs: dict, atr_mult: float, is_buy: bool) -> float | None:
    """Fórmula de docs/Estrategia Luis.md: para una compra, el mínimo entre el
    borde inferior del Order Block y el último swing bajo, menos un colchón de
    ATR; espejado para una venta. `None` si falta cualquiera de las tres
    referencias -- quien llama decide el fallback."""
    atr = refs.get("atr")
    if atr is None:
        return None
    if is_buy:
        floors = [refs.get("ob_bottom"), refs.get("swing_low")]
        floors = [f for f in floors if f is not None]
        return min(floors) - atr_mult * atr if floors else None
    ceilings = [refs.get("ob_top"), refs.get("swing_high")]
    ceilings = [c for c in ceilings if c is not None]
    return max(ceilings) + atr_mult * atr if ceilings else None


def resolve_exit_level(
    plan, *, direction: int, is_buy: bool, fill_price: float, stop_loss_level: float | None = None
) -> float | None:
    """El precio al que hay que colocar esta salida, ya conocido el fill.

    `direction`: -1 stop-loss, +1 take-profit.
    `stop_loss_level`: solo lo necesita `kind="rr"` (Risk/Reward) -- por eso
    el bridge resuelve SIEMPRE el stop-loss primero y le pasa el resultado al
    take-profit. Antes "rr" era una opción del catálogo que no existía en el
    código: se elegía y silenciosamente hacía lo mismo que "percent".

    Devuelve `None` solo si `plan` es `None` (no había nada que colocar).
    Cualquier variante que no pueda calcularse por falta de referencias cae al
    porcentaje sobre el precio de entrada, que es un nivel real y conservador
    -- nunca `None`, porque quedarse sin stop-loss es peor que tener uno
    aproximado."""
    if plan is None:
        return None
    # Formato viejo: un precio ya calculado. Ver "Compatibilidad" arriba.
    if isinstance(plan, (int, float)):
        return float(plan)
    if not isinstance(plan, dict):
        logger.warning("Plan de salida con forma inesperada (%r) -- se ignora.", plan)
        return None

    kind = normalize_kind(plan.get("kind"))
    value = float(plan.get("value", 2) or 0)
    atr_mult = float(plan.get("atr_mult", 0.5) or 0)
    refs = plan.get("refs") or {}

    if kind == "price":
        # Precio absoluto tecleado a mano: no se ancla a nada, es el nivel.
        return value

    if kind == "atr" and direction == -1:
        atr = refs.get("atr")
        if atr is not None:
            return fill_price - atr_mult * atr if is_buy else fill_price + atr_mult * atr

    if kind == "structure_atr" and direction == -1:
        level = _structure_atr_level(refs, atr_mult, is_buy)
        if level is not None:
            return level

    if kind == "rr" and direction == 1 and stop_loss_level is not None:
        # El riesgo real de ESTA entrada (distancia al stop), multiplicado por
        # la R objetivo. Solo se puede calcular acá: durante la pasada no se
        # conocía ni el precio de entrada ni, por tanto, el riesgo.
        risk = abs(fill_price - stop_loss_level)
        return fill_price + risk * value if is_buy else fill_price - risk * value

    if kind == "bb50_target" and direction == 1:
        middle = refs.get("bb50_middle")
        if middle is not None:
            pct_target = _percent_level(fill_price, value, direction, is_buy)
            return min(pct_target, middle) if is_buy else max(pct_target, middle)

    return _percent_level(fill_price, value, direction, is_buy)


def resolve_exit_pair(
    sl_plan, tp_plan, *, is_buy: bool, fill_price: float
) -> tuple[float | None, float | None]:
    """Los dos niveles de una salida, en el orden correcto.

    El stop-loss primero SIEMPRE, porque un take-profit con `kind="rr"` se
    define como un múltiplo de la distancia al stop y no puede calcularse sin
    él. Envolverlo acá (en vez de dejar el orden a criterio de cada llamador)
    es lo que evita que un futuro caller lo haga al revés y obtenga un TP
    silenciosamente caído al porcentaje."""
    sl_level = resolve_exit_level(sl_plan, direction=-1, is_buy=is_buy, fill_price=fill_price)
    tp_level = resolve_exit_level(
        tp_plan, direction=1, is_buy=is_buy, fill_price=fill_price, stop_loss_level=sl_level
    )
    return sl_level, tp_level
