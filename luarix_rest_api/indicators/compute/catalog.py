# Catálogo estático de indicadores/SMC/análisis calculables on-demand.
# Portado 1:1 desde fastapi_server/catalog/indicators.py (mismo id/name/
# description/group/category/icon/kind) -- solo se listan acá los que
# tienen un endpoint de cómputo real en Django (indicators/compute/views.py).
# Las variantes atómicas de swing-high/swing-low, order-block bullish/bearish
# sueltos, y equal-high/equal-low/equal-high-low NO se portaron: el frontend
# no las consume hoy (solo usa las versiones combinadas/otros indicadores) y
# no había endpoint Django para ellas -- ver docs/plans/bugs.md.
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
    },
]


def get_by_group(group: str) -> list[dict]:
    return [item for item in INDICATORS if item["group"] == group]
