import json

from django.db import migrations

# Registra el barrido periódico de BacktestRuns abandonados (ver
# backtesting/execution/staleness.py) en django_celery_beat (DatabaseScheduler,
# ya configurado en settings.py) para que un beat real lo recoja solo con
# desplegar -- mismo patrón que
# strategies/migrations/0003_seed_trim_strategy_logs_periodic_task.py. Cada 3
# minutos y no menos: un poco por encima de STALE_AFTER (5 min) para no
# competir con una corrida legítimamente lenta que todavía no llegó al
# umbral.
TASK_NAME = "reap_stale_backtest_runs"
TASK_PATH = "backtesting.tasks.reap_stale_backtest_runs_task"


def seed_periodic_task(apps, schema_editor):
    IntervalSchedule = apps.get_model("django_celery_beat", "IntervalSchedule")
    PeriodicTask = apps.get_model("django_celery_beat", "PeriodicTask")

    if PeriodicTask.objects.filter(name=TASK_NAME).exists():
        return

    schedule, _ = IntervalSchedule.objects.get_or_create(every=3, period="minutes")
    PeriodicTask.objects.create(
        name=TASK_NAME,
        task=TASK_PATH,
        interval=schedule,
        enabled=True,
        kwargs=json.dumps({}),
    )


def remove_periodic_task(apps, schema_editor):
    PeriodicTask = apps.get_model("django_celery_beat", "PeriodicTask")
    PeriodicTask.objects.filter(name=TASK_NAME).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("backtesting", "0005_alter_backtestrun_timeframe"),
        ("django_celery_beat", "0019_alter_periodictasks_options"),
    ]

    operations = [
        migrations.RunPython(seed_periodic_task, remove_periodic_task),
    ]
