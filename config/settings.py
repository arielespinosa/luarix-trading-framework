import os

from dotenv import load_dotenv

load_dotenv()

# Trading mode: paper | testnet | live
TRADING_MODE: str = os.getenv("TRADING_MODE", "testnet")

# Safety gate — must be explicitly set to "true" to allow live order submission
ALLOW_LIVE_TRADING: bool = os.getenv("ALLOW_LIVE_TRADING", "false").lower() == "true"

BINANCE_API_KEY: str = os.getenv("BINANCE_API_KEY", "")
BINANCE_API_SECRET: str = os.getenv("BINANCE_API_SECRET", "")

TEST_BINANCE_API_KEY: str = os.getenv("TEST_BINANCE_API_KEY", "")
TEST_BINANCE_API_SECRET: str = os.getenv("TEST_BINANCE_API_SECRET", "")
