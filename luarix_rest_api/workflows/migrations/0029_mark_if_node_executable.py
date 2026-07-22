from django.db import migrations


def mark_if_executable(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    NodeDefinition.objects.filter(pk="if").update(is_executable=True)


def reverse(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    NodeDefinition.objects.filter(pk="if").update(is_executable=False)


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0028_detector_output_fields"),
    ]

    operations = [
        migrations.RunPython(mark_if_executable, reverse),
    ]
