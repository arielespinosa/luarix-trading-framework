from django.contrib import admin

from workflows.models import (
    NodeCategory,
    NodeDefinition,
    NodeDocumentation,
    NodeExecutionLog,
    WorkflowDeployment,
    WorkflowEdge,
    WorkflowGraph,
    WorkflowGraphSnapshot,
    WorkflowNode,
    WorkflowRun,
)

admin.site.register(WorkflowGraph)
admin.site.register(WorkflowNode)
admin.site.register(WorkflowEdge)
admin.site.register(NodeCategory)
admin.site.register(NodeDefinition)
admin.site.register(NodeDocumentation)
admin.site.register(WorkflowRun)
admin.site.register(NodeExecutionLog)
admin.site.register(WorkflowGraphSnapshot)
admin.site.register(WorkflowDeployment)
