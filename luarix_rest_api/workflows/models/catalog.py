from django.db import models

from core.models import TimestampedModel


class NodeTierChoices(models.TextChoices):
    BASIC = "basic", "Basic"
    ADVANCED = "advanced", "Advanced"


class NodeKindChoices(models.TextChoices):
    STANDARD = "standard", "Standard"
    # n8n-style sub-node: doesn't run/produce data flowing through the graph
    # on its own -- feeds capability/configuration into whichever "standard"
    # node it's connected to (ver `inputs`' `is_subnode_slot`/`required` más
    # abajo). Primer caso: "Broker" alimentando al nodo "On Candle" — ver
    # docs/plans/ para el diseño completo (root/sub-node, Type Graph
    # reusado vía un nuevo `PortDataType` en vez de un mecanismo paralelo).
    SUBNODE = "subnode", "Sub-node"


class NodeCategory(models.Model):
    """Mirror de CategoryMeta (lib/builder-nodes.ts, luarix-web-client) — la
    paleta de categorías del constructor visual de estrategias. `id` es el
    mismo slug que usa el frontend (ej. "market-structure", "smart-money").
    Sin timestamps: es catálogo/referencia, no una instancia real — el
    timestamp de "cuándo se creó" solo tiene sentido en un WorkflowNode ya
    agregado a un grafo."""

    id = models.CharField(max_length=32, primary_key=True)
    label = models.CharField(max_length=64)
    icon = models.CharField(max_length=64)  # nombre del ícono en @hugeicons/core-free-icons
    color_var = models.CharField(max_length=32)  # CSS custom property, ej. "var(--chart-2)"

    class Meta:
        verbose_name_plural = "node categories"
        ordering = ["label"]

    def __str__(self):
        return self.label


class NodeGroup(models.Model):
    """Segundo nivel de agrupación DENTRO de una NodeCategory -- hoy solo
    "Broker" (bajo "connections": Binance/Kucoin como hijos concretos). No
    usa django-mptt ni ningún mecanismo de árbol de profundidad arbitraria:
    la jerarquía real es de 3 niveles fijos y conocidos de antemano
    (Category -> Group -> NodeDefinition), así que un FK más alcanza sin la
    complejidad de lft/rght/tree_id que aportaría una librería de árboles."""

    id = models.CharField(max_length=32, primary_key=True)
    label = models.CharField(max_length=64)
    category = models.ForeignKey(NodeCategory, on_delete=models.PROTECT, related_name="groups")
    icon = models.CharField(max_length=64)
    color_var = models.CharField(max_length=32)

    class Meta:
        ordering = ["category_id", "label"]

    def __str__(self):
        return f"{self.label} ({self.category_id})"


class NodeDefinition(models.Model):
    """Mirror de NodeDefinition (lib/builder-nodes.ts). Catálogo de tipos de
    nodo del constructor visual — `WorkflowNode.type` es FK a esta tabla, y
    `workflows/execution/registry.py` busca el NodeExecutor real por este
    mismo `type` (pk). Sin timestamps: es catálogo, no una instancia real."""

    type = models.CharField(max_length=64, primary_key=True)
    label = models.CharField(max_length=128)
    category = models.ForeignKey(NodeCategory, on_delete=models.PROTECT, related_name="node_definitions")
    # Tercer nivel opcional de agrupación dentro de la categoría (ver
    # NodeGroup arriba) -- SET_NULL porque perder el grupo no debe bloquear
    # borrar la definición: simplemente degrada a agrupamiento plano por
    # categoría en el picker, igual criterio que WorkflowGraph.data_broker_account.
    group = models.ForeignKey(NodeGroup, null=True, blank=True, on_delete=models.SET_NULL, related_name="node_definitions")
    tier = models.CharField(max_length=8, choices=NodeTierChoices.choices, default=NodeTierChoices.BASIC)
    icon = models.CharField(max_length=64)  # nombre del ícono en @hugeicons/core-free-icons
    description = models.TextField(blank=True)
    summary_key = models.CharField(max_length=64, blank=True)  # qué param maneja el subtítulo del nodo en el canvas
    label_template = models.CharField(max_length=200, blank=True, default="")  # expresión con placeholders
    # {param_key} (contra WorkflowNode.config) + {label} (este mismo NodeDefinition.label) -- ej. "{label} {period}"
    # para EMA, "{label} {value}%" para Stop Loss. Vacío = usar `label` tal cual, sin sufijo. A diferencia de
    # `summary_key` (que alimenta el SUBTÍTULO de la tarjeta), esto alimenta el TÍTULO de una instancia nueva --
    # ver workflows/models/node_label.py::format_node_label y lib/builder-nodes.ts's formatNodeLabel (mismo cliente).
    inputs = models.JSONField(default=list, blank=True)  # [{id, label, data_type?, is_subnode_slot?, required?}]
    # {id, label, data_type?, fields?}] -- `data_type` is a coarse port-
    # compatibility tag only (see execution/validation.py::_port_type_errors),
    # NOT a field-level shape. `fields?: [{key, type, description?}]` is the
    # real per-type output SHAPE (hand-authored to mirror each executor's
    # actual columns, e.g. smart-money detector nodes) -- optional, absent
    # for most types today. Consumed by the frontend's `sampleFieldsFor`
    # (schema-first branch) and the Strategy Context tab's schema-preview
    # rows for a not-yet-run `set-variable`.
    outputs = models.JSONField(default=list, blank=True)
    params = models.JSONField(default=list, blank=True)  # [{key, label, type, default, options?, hint?, unit?, expression_toggle?}]
    # `expression_toggle: true` -- this param's frontend widget (picked from
    # `type` as usual: switch/date/datetime/number/text) gets wrapped with a
    # Fixed/Expression toggle (see `ParamField` in
    # `node-properties-dialog.tsx`, frontend repo). The corresponding
    # executor must resolve the value via `resolve_node_template` before
    # coercing it (same pattern as `numeric-threshold.threshold`) -- never
    # set on a `"select"` param (predefined/closed choice, no "reference
    # another node" escape hatch makes sense there).
    dynamic_inputs = models.BooleanField(null=True, blank=True)  # override de canAddInputs(); None = sin override
    is_executable = models.BooleanField(default=False)  # True solo si hay un NodeExecutor real registrado (ver
    # workflows/execution/registry.py y management command check_node_catalog_consistency) — el resto del catálogo
    # es visible en la paleta pero deshabilitado para agregar al grafo, porque quedaría SKIPPED al ejecutar.
    node_kind = models.CharField(max_length=10, choices=NodeKindChoices.choices, default=NodeKindChoices.STANDARD)
    # Sub-nodos (node_kind=SUBNODE) se dibujan con una tarjeta redonda en vez
    # de la rectangular normal (ver flow-node.tsx/sub-node-card.tsx) y no
    # producen output ejecutable propio -- solo alimentan al nodo "raíz" al
    # que se conectan. Un input con `is_subnode_slot: true` en un nodo
    # ESTÁNDAR (ver `inputs` arriba) es lo que activa, en ESE nodo, el
    # conector especial de abajo con el botón "+" y el label+asterisco de
    # obligatorio (`required: true`) — ver On Candle -> Broker.

    class Meta:
        ordering = ["category_id", "type"]

    def __str__(self):
        return f"{self.type} ({self.category_id})"


# Claves fijas de `NodeDocumentation.sections` -- una por tab del Dialog de
# documentación (`node-docs-modal.tsx`, Tabs verticales de shadcn). "ai" es
# un tab puramente de maqueta hoy -- nunca llama a un LLM real, ver el plan.
NODE_DOC_SECTION_KEYS = ("description", "inputs", "parameters", "outputs", "examples", "notes", "ai")


class NodeDocumentation(TimestampedModel):
    """Documentación en Markdown para un tipo de nodo (NodeDefinition),
    organizada en secciones/tabs (`sections`, ver `NODE_DOC_SECTION_KEYS`)
    en vez de un solo bloque -- permite revisar/redactar cada tipo de nodo
    de a un tab por vez durante la auditoría nodo-por-nodo del catálogo.
    Soporta video/gif incrustado para minitutoriales."""

    node_type = models.ForeignKey(
        NodeDefinition, on_delete=models.CASCADE, related_name="documentation"
    )
    sections = models.JSONField(
        default=dict, blank=True,
        help_text="Markdown por tab -- una clave por cada una de NODE_DOC_SECTION_KEYS.",
    )
    # Badges libres (ej. "Indicator", "SMC", "Price Action") -- dependen del
    # nodo real, nunca prellenados en bloque para todo el catálogo.
    tags = models.JSONField(default=list, blank=True)
    version = models.CharField(max_length=16, default="1.0")
    media = models.FileField(
        null=True, blank=True, upload_to="node_docs/",
        help_text="Video MP4 o GIF animado para minitutorial (opcional)."
    )
    order = models.PositiveIntegerField(default=0, help_text="Orden de presentación")

    class Meta:
        verbose_name_plural = "node documentation"
        ordering = ["order", "node_type__type"]

    def __str__(self):
        return f"Docs for {self.node_type_id}"
