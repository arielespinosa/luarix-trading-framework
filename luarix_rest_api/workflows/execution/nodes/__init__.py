# Importar cada módulo puebla el registro (workflows.execution.registry) vía
# el decorador @register_executor — sin este import, ningún NodeExecutor
# quedaría registrado.
from workflows.execution.nodes import (  # noqa: F401
    classic,
    context,
    database,
    debug,
    events,
    execution,
    flow_control,
    market_structure,
    mock,
    processing,
    risk,
    smc,
    strategy_logic,
    variables,
    zones,
)
