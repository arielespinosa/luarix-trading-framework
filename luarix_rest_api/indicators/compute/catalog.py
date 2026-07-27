# Catálogo estático de indicadores/SMC/análisis calculables on-demand.
# Portado originalmente 1:1 desde fastapi_server/catalog/indicators.py (mismo
# id/name/description/group/category/icon/kind) -- solo se listan acá los que
# tienen un endpoint de cómputo real en Django (indicators/compute/views.py).
#
# `node_types`: qué tipo(s) de nodo del catálogo del workflow builder
# (`lib/builder-nodes.ts`/`workflows/fixtures/node_definitions.json`) cubre
# esta entrada -- lo usa el panel de `/markets/chart` para saber cuáles de
# los ~63 tipos indicador/market-structure/smart-money del workflow ya se
# pueden arrastrar-y-computar acá (los que no aparecen en ningún
# `node_types` se muestran como "Preview", ver el plan). Es una relación
# CHICA y EXPLÍCITA a mantener a mano -- la garantía real de consistencia es
# que la vista de cómputo llame a la MISMA función de pandas_luarix que el
# executor del tipo de nodo listado, no este campo en sí (ver cada
# ComputeView en views.py, cada una documenta contra qué executor se
# corresponde).
INDICATORS: list[dict] = [
    {
        "id": "swings",
        "name": "Swings",
        "description": "Pivotes confirmados (máximos y mínimos), marcados en su vela de origen.",
        "group": "smc",
        "category": "Pivots",
        "icon": "waypoints",
        "endpoint": "/api/v1/indicators/compute/swings/",
        "kind": "marker",
        "node_types": ["swing-high", "swing-low"],
    },
    {
        "id": "bos_choch",
        "name": "BOS / CHoCH",
        "description": "Rupturas de estructura (Break of Structure) y cambios de carácter (Change of Character).",
        "group": "smc",
        "category": "Market Structure",
        "icon": "git-branch",
        "endpoint": "/api/v1/indicators/compute/bos-choch/",
        "kind": "line",
        "node_types": ["bos", "choch"],
    },
    {
        "id": "order_blocks",
        "name": "Order Blocks",
        "description": "Order blocks alcistas y bajistas combinados, con columna de dirección.",
        "group": "smc",
        "category": "Order Blocks",
        "icon": "layers",
        "endpoint": "/api/v1/indicators/compute/order-blocks/",
        "kind": "box",
        "node_types": ["bullish-ob", "bearish-ob"],
    },
    {
        "id": "bb",
        "name": "Bollinger Bands",
        "description": "Bandas de Bollinger (media móvil + desviación estándar) sobre el cierre.",
        "group": "indicator",
        "category": "Volatility",
        "icon": "activity",
        "endpoint": "/api/v1/indicators/compute/bb50/",
        "kind": "multiline_series",
        "node_types": ["bollinger-bands"],
    },
    {
        "id": "stochastic_oscillator",
        "name": "Stochastic Oscillator",
        "description": "Oscilador %K/%D que mide la posición del cierre respecto al rango high/low reciente.",
        "group": "indicator",
        "category": "Oscillators",
        "icon": "gauge",
        "endpoint": "/api/v1/indicators/compute/stochastic/",
        "kind": "multiline_series",
        "node_types": ["stochastic"],
    },
    {
        "id": "liquidity_sweep",
        "name": "Liquidity Sweep",
        "description": "Mecha que rompe un swing o equal level y cuyo cierre vuelve dentro (caza de stops).",
        "group": "smc",
        "category": "Liquidity",
        "icon": "crosshair",
        "endpoint": "/api/v1/indicators/compute/liquidity-sweeps/",
        "kind": "line",
        "node_types": ["liquidity-sweep"],
    },
    {
        "id": "fair_value_gaps",
        "name": "Fair Value Gaps",
        "description": "Gaps clásicos de 3 velas, opcionalmente filtrados por tamaño mínimo relativo al ATR.",
        "group": "smc",
        "category": "Gaps",
        "icon": "square-dashed",
        "endpoint": "/api/v1/indicators/compute/fair-value-gaps/",
        "kind": "box",
        "node_types": ["fvg-bullish", "fvg-bearish"],
    },
    {
        "id": "fractal",
        "name": "Fractal",
        "description": "Vela de origen de un swing (alto o bajo), representada como caja desde su origen hasta su confirmación.",
        "group": "smc",
        "category": "Fractals",
        "icon": "scan",
        "endpoint": "/api/v1/indicators/compute/fractals/",
        "kind": "box",
        # Sin equivalente en el workflow -- el nodo "fractal" del catálogo es
        # un concepto distinto (kill-switch IPDA), no este cálculo. Huérfano
        # heredado de fastapi_server, ver el plan.
        "node_types": [],
    },
    {
        "id": "divergence",
        "name": "Divergence",
        "description": "Detector genérico de divergencias regulares/ocultas entre el precio y cualquier oscilador.",
        "group": "analysis",
        "category": "Divergence",
        "icon": "git-compare",
        "endpoint": "/api/v1/indicators/compute/divergence/",
        "kind": "line",
        "node_types": ["bullish-divergence", "bearish-divergence"],
    },
    {
        "id": "ema",
        "name": "EMA",
        "description": "Media móvil exponencial.",
        "group": "indicator",
        "category": "Moving Averages",
        "icon": "trending-up",
        "endpoint": "/api/v1/indicators/compute/ema/",
        "kind": "multiline_series",
        "node_types": ["ema"],
    },
    {
        "id": "rsi",
        "name": "RSI",
        "description": "Relative Strength Index -- oscilador de momentum.",
        "group": "indicator",
        "category": "Oscillators",
        "icon": "activity",
        "endpoint": "/api/v1/indicators/compute/rsi/",
        "kind": "multiline_series",
        "node_types": ["rsi"],
    },
    {
        "id": "atr",
        "name": "ATR",
        "description": "Average True Range -- volatilidad.",
        "group": "indicator",
        "category": "Volatility",
        "icon": "activity",
        "endpoint": "/api/v1/indicators/compute/atr/",
        "kind": "multiline_series",
        "node_types": ["atr"],
    },
    {
        "id": "equal_high",
        "name": "Equal High",
        "description": "Máximos iguales (liquidez).",
        "group": "smc",
        "category": "Liquidity",
        "icon": "arrow-up",
        "endpoint": "/api/v1/indicators/compute/equal-high/",
        "kind": "line",
        "node_types": ["equal-high"],
    },
    {
        "id": "equal_low",
        "name": "Equal Low",
        "description": "Mínimos iguales (liquidez).",
        "group": "smc",
        "category": "Liquidity",
        "icon": "arrow-down",
        "endpoint": "/api/v1/indicators/compute/equal-low/",
        "kind": "line",
        "node_types": ["equal-low"],
    },
    {
        "id": "demand_zone",
        "name": "Demand Zone",
        "description": "Zona de oferta/demanda anclada a un origen (fractal por ahora).",
        "group": "smc",
        "category": "Zones",
        "icon": "box",
        "endpoint": "/api/v1/indicators/compute/demand-zone/",
        "kind": "box",
        "node_types": ["demand-zone"],
    },
]


def get_by_group(group: str) -> list[dict]:
    return [item for item in INDICATORS if item["group"] == group]
