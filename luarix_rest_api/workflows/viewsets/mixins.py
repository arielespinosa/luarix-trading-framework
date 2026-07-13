from django.shortcuts import get_object_or_404

from strategies.models import Strategy


class StrategyScopedMixin:
    """Resuelve la Strategy del owner autenticado por `strategy_id` de URL —
    compartido por WorkflowGraphView y WorkflowGraphLifecycleView."""

    def _get_strategy(self, strategy_id):
        return get_object_or_404(Strategy, pk=strategy_id, owner=self.request.user)
