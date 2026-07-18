"""Formateador del template de label de un NodeDefinition (`label_template`,
ver catalog.py) contra el config real de un WorkflowNode -- mismo mecanismo
de sustitución de tokens `{clave}` que su contraparte en el cliente
(lib/builder-nodes.ts's `formatNodeLabel`), para que ambos lados calculen
exactamente el mismo string a partir de la misma expresión."""

import re

_TOKEN_RE = re.compile(r"\{(\w+)\}")


def format_node_label(template: str, base_label: str, config: dict) -> str:
    if not template:
        return base_label
    values = {"label": base_label, **config}

    def replace(match: re.Match) -> str:
        key = match.group(1)
        value = values.get(key)
        return str(value) if value not in (None, "") else match.group(0)

    return _TOKEN_RE.sub(replace, template)
