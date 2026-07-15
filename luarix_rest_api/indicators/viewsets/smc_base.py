from rest_framework import mixins, viewsets
from rest_framework.permissions import IsAuthenticated


class SMCElementReadOnlyViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """Base para los 6 tipos de elemento SMC — de solo lectura (se crean solo
    por detección automática vía indicator_persistence.py, no por CRUD de
    usuario). `?strategy_id=` filtra por la cadena
    detection_run->workflow_run->graph->strategy; `?since=`/`?until=`
    filtran sobre `time_field` (definido por cada subclase). Mismo endpoint
    sirve tanto la tabla histórica completa (sin filtros) como el overlay
    "vigente" sobre el gráfico (agregando el filtro de mutable_field propio
    de cada subclase, ej. ?mitigated=false, vía filterset_fields)."""

    permission_classes = [IsAuthenticated]
    time_field: str = ""

    def get_queryset(self):
        qs = self.queryset.filter(owner=self.request.user).select_related("detection_run")

        strategy_id = self.request.query_params.get("strategy_id")
        if strategy_id:
            qs = qs.filter(detection_run__workflow_run__graph__strategy_id=strategy_id)

        since = self.request.query_params.get("since")
        until = self.request.query_params.get("until")
        if self.time_field and since:
            qs = qs.filter(**{f"{self.time_field}__gte": since})
        if self.time_field and until:
            qs = qs.filter(**{f"{self.time_field}__lte": until})

        return qs
