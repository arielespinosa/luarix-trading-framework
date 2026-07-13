from django.urls import re_path, path
from ws import consumer

from backtesting.consumer import BacktestConsumer


websocket_urlpatterns = [
    re_path('ws/notification/', consumer.NotificationConsumer.as_asgi()),
    re_path(r'ws/backtest/(?P<run_id>\d+)/$', BacktestConsumer.as_asgi()),
]
