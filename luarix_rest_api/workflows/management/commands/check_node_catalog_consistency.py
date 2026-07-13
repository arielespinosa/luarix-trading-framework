from django.core.management.base import BaseCommand

from workflows.execution import nodes  # noqa: F401  (puebla el registro de NodeExecutor)
from workflows.execution.registry import registered_type_keys
from workflows.models import NodeDefinition


class Command(BaseCommand):
    """Compara NodeDefinition.is_executable contra los NodeExecutor
    realmente registrados en workflows.execution.registry — salvaguarda
    barata contra el mismo patrón de "catálogo estático que se desincroniza
    del código real" que motivó esta auditoría (ver docs/plans/bugs.md).
    No bloqueante: solo reporta, para correr manualmente o en CI."""

    help = "Reporta discrepancias entre NodeDefinition.is_executable y el registry real de NodeExecutor."

    def handle(self, *args, **options):
        registered = registered_type_keys()
        marked_executable = set(
            NodeDefinition.objects.filter(is_executable=True).values_list("type", flat=True)
        )

        marked_but_missing = sorted(marked_executable - registered)
        registered_but_unmarked = sorted(registered - marked_executable)

        if not marked_but_missing and not registered_but_unmarked:
            self.stdout.write(self.style.SUCCESS(
                f"OK: {len(registered)} NodeExecutor registrados, todos y solo ellos marcados is_executable=True."
            ))
            return

        if marked_but_missing:
            self.stdout.write(self.style.WARNING(
                f"Marcados is_executable=True sin NodeExecutor real: {marked_but_missing}"
            ))
        if registered_but_unmarked:
            self.stdout.write(self.style.WARNING(
                f"Tienen NodeExecutor real pero NO están marcados is_executable=True: {registered_but_unmarked}"
            ))
