from django.apps import AppConfig


class CopytradingConfig(AppConfig):
    name = "copytrading"

    def ready(self):
        import copytrading.signals  # noqa: F401
