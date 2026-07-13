from workflows.execution.base import NodeExecutor

_REGISTRY: dict[str, NodeExecutor] = {}


def register_executor(executor_cls: type[NodeExecutor]) -> type[NodeExecutor]:
    """Decorador: instancia el executor y lo registra bajo su `type_key`."""
    instance = executor_cls()
    _REGISTRY[instance.type_key] = instance
    return executor_cls


def get_executor(type_key: str) -> NodeExecutor | None:
    return _REGISTRY.get(type_key)


def registered_type_keys() -> set[str]:
    return set(_REGISTRY.keys())
