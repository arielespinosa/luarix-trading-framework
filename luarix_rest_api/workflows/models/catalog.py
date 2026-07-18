from django.db import models


class NodeTierChoices(models.TextChoices):
    BASIC = "basic", "Basic"
    ADVANCED = "advanced", "Advanced"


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


class NodeDefinition(models.Model):
    """Mirror de NodeDefinition (lib/builder-nodes.ts). Catálogo de tipos de
    nodo del constructor visual — `WorkflowNode.type` es FK a esta tabla, y
    `workflows/execution/registry.py` busca el NodeExecutor real por este
    mismo `type` (pk). Sin timestamps: es catálogo, no una instancia real."""

    type = models.CharField(max_length=64, primary_key=True)
    label = models.CharField(max_length=128)
    category = models.ForeignKey(NodeCategory, on_delete=models.PROTECT, related_name="node_definitions")
    tier = models.CharField(max_length=8, choices=NodeTierChoices.choices, default=NodeTierChoices.BASIC)
    icon = models.CharField(max_length=64)  # nombre del ícono en @hugeicons/core-free-icons
    description = models.TextField(blank=True)
    summary_key = models.CharField(max_length=64, blank=True)  # qué param maneja el subtítulo del nodo en el canvas
    label_template = models.CharField(max_length=200, blank=True, default="")  # expresión con placeholders
    # {param_key} (contra WorkflowNode.config) + {label} (este mismo NodeDefinition.label) -- ej. "{label} {period}"
    # para EMA, "{label} {value}%" para Stop Loss. Vacío = usar `label` tal cual, sin sufijo. A diferencia de
    # `summary_key` (que alimenta el SUBTÍTULO de la tarjeta), esto alimenta el TÍTULO de una instancia nueva --
    # ver workflows/models/node_label.py::format_node_label y lib/builder-nodes.ts's formatNodeLabel (mismo cliente).
    inputs = models.JSONField(default=list, blank=True)  # [{id, label}]
    outputs = models.JSONField(default=list, blank=True)  # [{id, label}]
    params = models.JSONField(default=list, blank=True)  # [{key, label, type, default, options?, hint?, unit?}]
    dynamic_inputs = models.BooleanField(null=True, blank=True)  # override de canAddInputs(); None = sin override
    is_executable = models.BooleanField(default=False)  # True solo si hay un NodeExecutor real registrado (ver
    # workflows/execution/registry.py y management command check_node_catalog_consistency) — el resto del catálogo
    # es visible en la paleta pero deshabilitado para agregar al grafo, porque quedaría SKIPPED al ejecutar.

    class Meta:
        ordering = ["category_id", "type"]

    def __str__(self):
        return f"{self.type} ({self.category_id})"
