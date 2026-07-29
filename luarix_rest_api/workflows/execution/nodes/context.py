from workflows.execution.base import NodeExecutor
from workflows.execution.nodes.variables import coerce_object_value, coerce_value, parse_rows, resolve_row_value, rows_configured
from workflows.execution.registry import register_executor
from workflows.execution.types import ExecutionState, NodeExecutionResult


def _apply_rows(
    node, state: ExecutionState, config_key: str, namespace_key: str, *, coerce_vartype: bool, always_parse_json: bool
) -> dict:
    """Aplica las filas de `node.config[config_key]` (mismo shape que
    `Set Variable`/`Get Variable`, ver `nodes/variables.py`) contra
    `state.run.context_data[namespace_key]` -- lee Y escribe a la vez, fila
    por fila:

    - Fila con valor propio (literal o token), o con un Input conectado que
      resuelve a algo real: ESCRIBE ese valor en el contexto (reemplaza lo
      que hubiera) y lo devuelve.
    - Fila sin valor propio Y sin nada real conectado (`resolve_row_value`
      da `None`): NO escribe nada -- decisión explícita del usuario en la
      revisión nodo-a-nodo, para que una fila mal configurada nunca borre
      por accidente un valor real ya existente. Se limita a devolver lo que
      YA hubiera en el contexto para esa clave (o `None` si tampoco existía).
      El bucket (`context_data[namespace_key]`) recién se crea en el primer
      WRITE real -- una pasada de solo-lectura no debe dejar un `{}` vacío
      donde antes no había nada.

    `coerce_vartype=True` (solo `variables`) aplica el mismo `vartype` que ya
    usa `SetVariableExecutor`. `always_parse_json=True` (solo `structures`)
    fuerza el mismo parseo de `coerce_object_value` que las filas "Add
    Object" de `variables` ya usan, pero SIEMPRE (no solo si `object_type`
    está marcado) -- una estructura es conceptualmente una lista/dict
    siempre, nunca un escalar suelto, así que tipear un JSON a mano en su
    `Value` debe interpretarse como tal sin necesitar un flag aparte que
    `structures` ni siquiera tiene."""
    if not rows_configured(node, config_key):
        return {}

    result = {}
    for row in parse_rows(node.config.get(config_key)):
        name = row.get("name")
        if not name:
            continue
        value = resolve_row_value(row.get("value") if row.get("value") is not None else "", node, state)
        if value is None:
            result[name] = state.run.context_data.get(namespace_key, {}).get(name)
            continue
        if coerce_vartype:
            value = coerce_value(value, row.get("vartype"))
        value = coerce_object_value(value, always_parse_json or bool(row.get("object_type")))
        state.run.context_data.setdefault(namespace_key, {})[name] = value
        result[name] = value
    return result


@register_executor
class ContextNodeExecutor(NodeExecutor):
    """Lee Y escribe el contexto compartido de la estrategia, a la vez --
    combina lo que antes hacían por separado `Set Variable`/`Get Variable`,
    pero acotado a `context_data` (nunca produce un valor "de paso" sin
    persistir, a diferencia de esos dos). Dos listas de filas, mismo tipo de
    param (`variable-list`) y mismo mecanismo de resolución que Set/Get
    Variable:

    - `variables` -- lee/escribe `context_data["variables"]`.
    - `structures` -- lee/escribe `context_data["detectors"]` (los buckets
      que el motor acumula automáticamente al cablear un `context_key`, ver
      `engine.py::execute()`). Escribir acá REEMPLAZA el bucket completo --
      es un override explícito y deliberado, distinto del acumulado
      automático del motor; no lo hace más frecuentemente de lo que el
      usuario configuró filas para eso.

    El output es el merge de ambas -- ni `_internal` ni ninguna otra clave
    interna del motor (`__cached_outputs__`, etc.) se exponen nunca, porque
    ya no se hace un passthrough de `context_data` completo (el diseño
    anterior sí lo hacía -- ver la revisión nodo-a-nodo del grupo Data)."""

    type_key = "context"

    def execute(self, node, state: ExecutionState) -> NodeExecutionResult:
        result = {}
        result.update(_apply_rows(node, state, "variables", "variables", coerce_vartype=True, always_parse_json=False))
        result.update(_apply_rows(node, state, "structures", "detectors", coerce_vartype=False, always_parse_json=True))
        return NodeExecutionResult(output=result)
