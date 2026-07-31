from django.urls import path
from rest_framework.routers import DefaultRouter

from workflows.viewsets import (
    ConditionOperatorCatalogView,
    NodeCatalogView,
    NodeDocsView,
    StrategyTradesResyncView,
    StrategyTradesView,
    WorkflowChartCandlesView,
    WorkflowDeploymentViewSet,
    WorkflowGraphContextView,
    WorkflowGraphLifecycleView,
    WorkflowGraphOperationsView,
    WorkflowGraphSnapshotViewSet,
    WorkflowGraphView,
    WorkflowNodeExecuteView,
    WorkflowNodePreviewView,
)
from workflows.viewsets.manual_run import WorkflowManualRunView

router = DefaultRouter()
router.register("workflows/snapshots", WorkflowGraphSnapshotViewSet, basename="workflow-graph-snapshot")
router.register("workflows/deployments", WorkflowDeploymentViewSet, basename="workflow-deployment")

urlpatterns = [
    path("workflows/strategies/<int:strategy_id>/graph/", WorkflowGraphView.as_view(), name="workflow-graph"),
    path(
        "workflows/strategies/<int:strategy_id>/graph/lifecycle/",
        WorkflowGraphLifecycleView.as_view(),
        name="workflow-graph-lifecycle",
    ),
    path(
        "workflows/strategies/<int:strategy_id>/graph/operations/",
        WorkflowGraphOperationsView.as_view(),
        name="workflow-graph-operations",
    ),
    # Operaciones REALES persistidas (`workflows.models.trade.Trade`), no el
    # snapshot volátil del run activo que sirve `.../graph/operations/`.
    path(
        "workflows/strategies/<int:strategy_id>/trades/",
        StrategyTradesView.as_view(),
        name="strategy-trades",
    ),
    path(
        "workflows/strategies/<int:strategy_id>/trades/resync/",
        StrategyTradesResyncView.as_view(),
        name="strategy-trades-resync",
    ),
    path(
        "workflows/strategies/<int:strategy_id>/graph/context/",
        WorkflowGraphContextView.as_view(),
        name="workflow-graph-context",
    ),
    path(
        "workflows/strategies/<int:strategy_id>/graph/nodes/<str:node_client_id>/execute/",
        WorkflowNodeExecuteView.as_view(),
        name="workflow-node-execute",
    ),
    path(
        "workflows/strategies/<int:strategy_id>/graph/nodes/<str:node_client_id>/preview/",
        WorkflowNodePreviewView.as_view(),
        name="workflow-node-preview",
    ),
    path(
        "workflows/strategies/<int:strategy_id>/graph/chart/candles/",
        WorkflowChartCandlesView.as_view(),
        name="workflow-chart-candles",
    ),
    path(
        "workflows/strategies/<int:strategy_id>/graph/manual-run/",
        WorkflowManualRunView.as_view(),
        name="workflow-manual-run",
    ),
    path("workflows/node-catalog/", NodeCatalogView.as_view(), name="node-catalog"),
    path("workflows/node-docs/<str:node_type>/", NodeDocsView.as_view(), name="node-docs"),
    path(
        "workflows/condition-operators/",
        ConditionOperatorCatalogView.as_view(),
        name="condition-operators",
    ),
] + router.urls
