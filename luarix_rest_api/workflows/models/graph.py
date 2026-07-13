from django.db import models

from core.models import TimestampedModel


class WorkflowGraphStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    LIVE = "live", "Live"
    PAUSED = "paused", "Paused"


class WorkflowGraph(TimestampedModel):
    """Mirror de StrategyGraph (lib/ai-copilot/graphAdapter.ts, luarix-web-client).
    Una Strategy tiene exactamente un WorkflowGraph vivo (igual que el frontend
    guarda un solo objeto por strategyId en localStorage) — el owner se deriva
    de strategy.owner, no se duplica aquí.

    `status` es el ciclo de vida de deploy (workflows/execution/lifecycle.py):
    draft (editable, no corre por on-candle) -> live (desplegado, dispatch_candle
    lo encuentra) -> paused (desplegado pero no procesa velas nuevas, sin perder
    contexto) -> stop vuelve a draft. "Backtest" NO es un estado de deploy, es
    un WorkflowRunMode (se puede backtestear un grafo en draft)."""

    strategy = models.OneToOneField("strategies.Strategy", on_delete=models.CASCADE, related_name="workflow_graph")
    name = models.CharField(max_length=128)
    version = models.IntegerField(default=1)  # el frontend lo incrementa a mano, sin diffing real
    status = models.CharField(max_length=10, choices=WorkflowGraphStatus.choices, default=WorkflowGraphStatus.DRAFT)
    active_run = models.ForeignKey(
        "workflows.WorkflowRun", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )  # el run que persiste mientras el grafo está live/paused — creado en deploy(), cerrado en stop()

    def __str__(self):
        return f"{self.name} (v{self.version})"
