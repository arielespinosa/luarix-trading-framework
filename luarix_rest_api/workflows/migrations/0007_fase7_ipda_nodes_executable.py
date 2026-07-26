import json

from django.conf import settings
from django.db import migrations

# 6 ya existían en el catálogo sin executor (fractal/atr/bullish-divergence/
# bearish-divergence/semester-range/yearly-range); tranche-entry y
# numeric-threshold son entradas NUEVAS -- se leen del fixture (única fuente
# de verdad, evita duplicar los campos acá) en vez de recrearlas a mano.
FIXTURE_PATH = settings.BASE_DIR / "workflows" / "fixtures" / "node_definitions.json"
CATEGORIES_FIXTURE_PATH = settings.BASE_DIR / "workflows" / "fixtures" / "node_categories.json"

NEW_EXECUTABLE_TYPES = [
    "fractal", "atr", "bullish-divergence", "bearish-divergence",
    "semester-range", "yearly-range", "tranche-entry", "numeric-threshold",
]


def mark_and_create_executable(apps, schema_editor):
    NodeCategory = apps.get_model("workflows", "NodeCategory")
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    # El fixture es un archivo mutable en HEAD -- ya le agregaron campos
    # (ej. `label_template`, migración 0009) que no existían todavía en el
    # esquema histórico de ESTA migración. `apps.get_model(...)` da el
    # modelo histórico correcto; filtrar por sus columnas reales evita que
    # un `migrate` desde cero (recrear la BD de test, por ejemplo) rompa acá
    # por una columna que otra migración posterior es la que agrega.
    # `.attname` (no solo `.name`) para que un FK como `category` también
    # cubra la clave `category_id` que este código arma más abajo --
    # `_meta.get_fields()` da `.name == "category"` pero la columna/kwarg
    # real de creación es `category_id` (`.attname`).
    known_fields = set()
    for f in NodeDefinition._meta.get_fields():
        known_fields.add(f.name)
        known_fields.add(getattr(f, "attname", f.name))

    with open(FIXTURE_PATH, encoding="utf-8") as f:
        fixture_by_pk = {entry["pk"]: entry["fields"] for entry in json.load(f)}
    with open(CATEGORIES_FIXTURE_PATH, encoding="utf-8") as f:
        categories_by_pk = {entry["pk"]: entry["fields"] for entry in json.load(f)}

    for type_key in NEW_EXECUTABLE_TYPES:
        if type_key not in fixture_by_pk:
            # Ya no existe con este pk en el fixture actual (renombrado o
            # removido por una migración posterior, ej. semester-range/
            # yearly-range -> HH/LL) -- esa migración posterior ya se
            # encarga de la entrada real; no hay nada que hacer acá para un
            # pk que ya no existe.
            continue
        fields = dict(fixture_by_pk[type_key])
        fields["is_executable"] = True
        category_id = fields.pop("category")
        # La categoría del fixture ACTUAL puede no existir todavía en este
        # punto histórico (ej. "smart-money", creada recién en la migración
        # 0016) -- asegurarla acá, mismo patrón que 0015/0016.
        if category_id in categories_by_pk:
            category_fields = categories_by_pk[category_id]
            NodeCategory.objects.get_or_create(
                pk=category_id,
                defaults={
                    "label": category_fields["label"],
                    "icon": category_fields["icon"],
                    "color_var": category_fields["color_var"],
                },
            )
        fields["category_id"] = category_id
        fields = {k: v for k, v in fields.items() if k in known_fields}
        NodeDefinition.objects.update_or_create(type=type_key, defaults=fields)


def unmark_executable(apps, schema_editor):
    NodeDefinition = apps.get_model("workflows", "NodeDefinition")
    NodeDefinition.objects.filter(type__in=NEW_EXECUTABLE_TYPES).update(is_executable=False)


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0006_fase5_generic_nodes_executable"),
    ]

    operations = [
        migrations.RunPython(mark_and_create_executable, unmark_executable),
    ]
