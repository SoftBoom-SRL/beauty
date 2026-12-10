"""Processo ASGI: serve i WebSocket (oggi il plugin Treatwell, `/ws/treatwell`).

Le richieste HTTP restano a gunicorn (`config.wsgi`), che regge lo stream SSE
della dashboard con i suoi thread: spostarle qui avrebbe cambiato il modo in
cui gira tutto il portale per aggiungere un canale. In produzione questo
processo è un servizio a parte con la stessa immagine (`SERVER=asgi`, vedi
entrypoint.sh e DEPLOY.md); il proxy gli manda solo i percorsi `/ws/`.
"""

import os

from django.core.asgi import get_asgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

# Prima di importare i consumer: carica le app di Django.
django_asgi_app = get_asgi_application()

from channels.routing import ProtocolTypeRouter, URLRouter  # noqa: E402

from apps.treatwell.routing import websocket_urlpatterns  # noqa: E402

application = ProtocolTypeRouter(
    {
        # HTTP qui serve all'healthcheck del container (e in sviluppo a tutto,
        # se si lancia uvicorn da solo).
        "http": django_asgi_app,
        "websocket": URLRouter(websocket_urlpatterns),
    }
)
