from django.urls import re_path, path
from ws import consumer

from backtesting.consumer import BacktestConsumer
from workflows.consumer import WorkflowRunConsumer


websocket_urlpatterns = [
    re_path('ws/notification/', consumer.NotificationConsumer.as_asgi()),
    re_path(r'ws/backtest/(?P<run_id>\d+)/$', BacktestConsumer.as_asgi()),
    re_path(r'ws/workflow_run/(?P<run_id>\d+)/$', WorkflowRunConsumer.as_asgi()),
]
