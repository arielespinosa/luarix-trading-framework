from django.core.management.base import BaseCommand

from workflows.execution.live_manager import LiveFeedManager


class Command(BaseCommand):
    """Proceso worker de larga duración que alimenta `dispatch_candle` con
    velas en vivo para todo `WorkflowGraph` en estado LIVE — ver
    `workflows/execution/live_manager.py::LiveFeedManager` para el diseño
    completo (por qué esto es un proceso dedicado y no una tarea Celery).
    Correr bajo supervisor/systemd/docker en producción, ej.:

        python manage.py run_live_market_feeds
    """

    help = "Corre el LiveFeedManager: suscribe velas en vivo para estrategias desplegadas y dispara dispatch_candle."

    def add_arguments(self, parser):
        parser.add_argument(
            "--resync-seconds",
            type=float,
            default=15.0,
            help="Cada cuántos segundos re-consulta qué WorkflowGraph están LIVE (default: 15).",
        )

    def handle(self, *args, **options):
        manager = LiveFeedManager(resync_seconds=options["resync_seconds"])
        self.stdout.write(self.style.SUCCESS("LiveFeedManager arrancado. Ctrl+C para detener."))
        try:
            manager.run_forever()
        except KeyboardInterrupt:
            self.stdout.write("Deteniendo LiveFeedManager...")
        finally:
            manager.stop()
