"""
constants.py

Constants extracted verbatim from the original
LuxAlgo Smart Money Concepts Pine Script.

NO ALGORITHMIC MODIFICATIONS.
"""

# ==========================================================
# MARKET BIAS
# ==========================================================

BULLISH_LEG = 1
BEARISH_LEG = 0

BULLISH = 1
BEARISH = -1


# ==========================================================
# COLORS
# ==========================================================

GREEN = "#089981"
RED = "#F23645"
BLUE = "#2157F3"
GRAY = "#878B94"

MONO_BULLISH = "#B2B5BE"
MONO_BEARISH = "#5D606B"


# ==========================================================
# DISPLAY MODES
# ==========================================================

HISTORICAL = "Historical"
PRESENT = "Present"


# ==========================================================
# COLOR STYLE
# ==========================================================

COLORED = "Colored"
MONOCHROME = "Monochrome"


# ==========================================================
# STRUCTURE LABELS
# ==========================================================

ALL = "All"

BOS = "BOS"
CHOCH = "CHoCH"


# ==========================================================
# LABEL SIZES
#
# Pine uses:
#     size.tiny
#     size.small
#     size.normal
#
# Python has no equivalent, so we preserve
# the semantic value.
# ==========================================================

TINY = "tiny"
SMALL = "small"
NORMAL = "normal"


# ==========================================================
# ORDER BLOCK FILTERS
# ==========================================================

ATR = "Atr"
RANGE = "Cumulative Mean Range"


# ==========================================================
# MITIGATION MODE
# ==========================================================

CLOSE = "Close"
HIGHLOW = "High/Low"


# ==========================================================
# LINE STYLE
# ==========================================================

SOLID = "solid"
DASHED = "dashed"
DOTTED = "dotted"


# ==========================================================
# INPUT GROUPS
# ==========================================================

SMART_GROUP = "Smart Money Concepts"

INTERNAL_GROUP = "Real Time Internal Structure"

SWING_GROUP = "Real Time Swing Structure"

BLOCKS_GROUP = "Order Blocks"

EQUAL_GROUP = "EQH/EQL"

GAPS_GROUP = "Fair Value Gaps"

LEVELS_GROUP = "Highs & Lows MTF"

ZONES_GROUP = "Premium & Discount Zones"