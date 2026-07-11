from django.urls import re_path, path
from ws import consumer


websocket_urlpatterns = [
    re_path('ws/notification/', consumer.NotificationConsumer.as_asgi()),
    #re_path(r'ws/backtesting_(?P<project_id>\w+)/$', consumer.ProjectConsumer.as_asgi()),

    
]
