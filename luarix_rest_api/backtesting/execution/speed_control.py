import redis

_client = redis.Redis(host="127.0.0.1", port=6379, db=0)

_KEY_TEMPLATE = "backtest:speed:{run_id}"
_TTL_SECONDS = 60 * 60 * 12


def set_speed(run_id: int, seconds: int) -> None:
    _client.set(_KEY_TEMPLATE.format(run_id=run_id), seconds, ex=_TTL_SECONDS)


def get_speed(run_id: int) -> int:
    raw = _client.get(_KEY_TEMPLATE.format(run_id=run_id))
    return int(raw) if raw is not None else 0
