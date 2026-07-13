import json

from django.db import migrations

# Registra la limpieza diaria de Strategy.logs (ver strategies/tasks.py) en
# django_celery_beat (DatabaseScheduler, ya configurado en settings.py) para
# que un beat real la recoja solo con desplegar — sin este paso, la tarea
# existe en código pero nunca se dispara sin intervención manual.
TASK_NAME = "trim_strategy_logs"
TASK_PATH = "strategies.tasks.trim_strategy_logs"


def seed_periodic_task(apps, schema_editor):
    CrontabSchedule = apps.get_model("django_celery_beat", "CrontabSchedule")
    PeriodicTask = apps.get_model("django_celery_beat", "PeriodicTask")

    if PeriodicTask.objects.filter(name=TASK_NAME).exists():
        return

    schedule, _ = CrontabSchedule.objects.get_or_create(
        minute="0", hour="3", day_of_week="*", day_of_month="*", month_of_year="*",
    )
    PeriodicTask.objects.create(
        name=TASK_NAME,
        task=TASK_PATH,
        crontab=schedule,
        enabled=True,
        kwargs=json.dumps({}),
    )


def remove_periodic_task(apps, schema_editor):
    PeriodicTask = apps.get_model("django_celery_beat", "PeriodicTask")
    PeriodicTask.objects.filter(name=TASK_NAME).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("strategies", "0002_add_strategy_logs"),
        ("django_celery_beat", "0019_alter_periodictasks_options"),
    ]

    operations = [
        migrations.RunPython(seed_periodic_task, remove_periodic_task),
    ]
