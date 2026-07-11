import os


os.environ.setdefault('DJANGO_SETTINGS_MODULE', f'luarix_rest_api.settings')


from channels.routing import ProtocolTypeRouter, URLRouter
from channels.security.websocket import AllowedHostsOriginValidator
from django.core.asgi import get_asgi_application

application = ProtocolTypeRouter({
    "http": get_asgi_application(),
    "websocket": AllowedHostsOriginValidator(
        URLRouter(
            __import__('luarix_rest_api.routing').routing.websocket_urlpatterns
        )
    ),
})

