from django.urls import path

from .consumers import BridgeConsumer

websocket_urlpatterns = [
    path("ws/treatwell", BridgeConsumer.as_asgi()),
]
