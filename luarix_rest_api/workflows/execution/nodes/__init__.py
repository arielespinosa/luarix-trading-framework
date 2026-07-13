# Importar cada módulo puebla el registro (workflows.execution.registry) vía
# el decorador @register_executor — sin este import, ningún NodeExecutor
# quedaría registrado.
from workflows.execution.nodes import classic, context, events, execution, smc, variables  # noqa: F401
