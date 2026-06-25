import os
from dotenv import load_dotenv

load_dotenv()


# Factor del ATR para el SL
ATR_FACTOR = 1.2

# Trading mode: paper | testnet | live
TRADING_MODE: str = os.getenv("TRADING_MODE", "testnet")

# Safety gate — must be explicitly set to "true" to allow live order submission
ALLOW_LIVE_TRADING: bool = os.getenv("ALLOW_LIVE_TRADING", "false").lower() == "true"

BINANCE_API_KEY: str = os.getenv("BINANCE_API_KEY", "")
BINANCE_API_SECRET: str = os.getenv("BINANCE_API_SECRET", "")

TEST_BINANCE_API_KEY: str = os.getenv("TEST_BINANCE_API_KEY", "")
TEST_BINANCE_API_SECRET: str = os.getenv("TEST_BINANCE_API_SECRET", "")

BITUNIX_API_KEY: str = os.getenv("BITUNIX_API_KEY", "")
BITUNIX_API_SECRET: str = os.getenv("BITUNIX_API_SECRET", "")

TEST_BITUNIX_API_KEY: str = os.getenv("TEST_BITUNIX_API_KEY", "")
TEST_BITUNIX_API_SECRET: str = os.getenv("TEST_BITUNIX_API_SECRET", "")

# Pipeline defaults (sobreescribibles vía .env)
PIPELINE_BROKER: str = os.getenv("PIPELINE_BROKER", "binance").lower()
PIPELINE_SYMBOL: str = os.getenv("PIPELINE_SYMBOL", "BTCUSDT")
PIPELINE_INTERVAL: str = os.getenv("PIPELINE_INTERVAL", "1m")
PIPELINE_TESTNET: bool = os.getenv("PIPELINE_TESTNET", "true").lower() == "true"
