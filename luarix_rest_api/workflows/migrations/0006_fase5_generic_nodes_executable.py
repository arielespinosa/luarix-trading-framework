# Generated manually on 2026-07-13

from django.db import migrations

NEW_EXECUTABLE_TYPES = ["ema", "rsi", "stochastic", "weighted-score", "entry-condition", "max-trades"]


def mark_executable(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    NodeDefinition.objects.filter(type__in=NEW_EXECUTABLE_TYPES).update(is_executable=True)


def unmark_executable(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    NodeDefinition.objects.filter(type__in=NEW_EXECUTABLE_TYPES).update(is_executable=False)


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0005_fase3_bollinger_bands_executable"),
    ]

    operations = [
        migrations.RunPython(mark_executable, unmark_executable),
    ]
