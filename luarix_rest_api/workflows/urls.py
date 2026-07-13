from django.urls import path
from rest_framework.routers import DefaultRouter

from workflows.viewsets import (
    NodeCatalogView,
    WorkflowDeploymentViewSet,
    WorkflowGraphLifecycleView,
    WorkflowGraphSnapshotViewSet,
    WorkflowGraphView,
)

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
    path("workflows/node-catalog/", NodeCatalogView.as_view(), name="node-catalog"),
] + router.urls
