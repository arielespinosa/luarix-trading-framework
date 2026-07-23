from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0042_activate_operations_and_gate_nodes"),
    ]

    operations = [
        migrations.CreateModel(
            name="NodeDocumentation",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "description_md",
                    models.TextField(
                        blank=True,
                        help_text="Documentación en Markdown. Explica qué hace el nodo, "
                        "cómo se configura, qué entra y qué sale.",
                    ),
                ),
                (
                    "media",
                    models.FileField(
                        blank=True,
                        help_text="Video MP4 o GIF animado para minitutorial (opcional).",
                        null=True,
                        upload_to="node_docs/",
                    ),
                ),
                (
                    "order",
                    models.PositiveIntegerField(
                        default=0, help_text="Orden de presentación"
                    ),
                ),
                (
                    "node_type",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="documentation",
                        to="workflows.nodedefinition",
                    ),
                ),
            ],
            options={
                "verbose_name_plural": "node documentation",
                "ordering": ["order", "node_type__type"],
            },
        ),
    ]
