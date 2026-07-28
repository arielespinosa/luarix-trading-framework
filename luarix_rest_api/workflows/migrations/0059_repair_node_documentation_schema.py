from django.db import migrations

# Repara `workflows_nodedocumentation`, cuya tabla quedó DESINCRONIZADA del
# modelo: la columna `description_md` no existe y en su lugar hay
# `sections`/`tags`/`version`. Consecuencia visible: TODO
# `GET /api/v1/workflows/node-docs/<tipo>/` devuelve 500
# (`ProgrammingError: column workflows_nodedocumentation.description_md does
# not exist`) y el modal de documentación se queda en "Cargando
# documentación…" para cualquier nodo.
#
# Cómo se llegó acá: `django_migrations` tiene registradas como aplicadas
# tres migraciones cuyos ficheros NO existen en ninguna rama --
# `0058_get_candles_broker_and_date_params`,
# `0059_node_documentation_sections` y
# `0060_seed_node_documentation_sections` (aplicadas el 2026-07-28). El
# código de esa feature (modelo, viewset, catálogo del frontend, executor de
# get-candles) se revirtió, pero la base de datos se quedó con el esquema
# nuevo. Django construye su estado a partir de los FICHEROS, así que cree
# que todo está bien -- `makemigrations --check` dice "No changes detected"
# -- y nunca va a generar esta reparación por su cuenta.
#
# Por eso `SeparateDatabaseAndState` con SOLO `database_operations`: el
# estado de Django ya dice `description_md`, tocarlo sería describir un
# cambio que para él no existe. Acá únicamente se pone la tabla real de
# acuerdo con ese estado.
#
# El SQL es idempotente (`IF NOT EXISTS`/`IF EXISTS`): en una base que nunca
# divergió -- la de un compañero, CI, una instalación nueva -- no hace nada
# y no falla.
#
# ⚠ Queda una mina pendiente que esta migración NO desactiva: las filas
# huérfanas siguen en `django_migrations`. Si esos tres ficheros vuelven
# (rebase, cherry-pick, restaurar la rama), Django los dará por aplicados y
# NO los ejecutará, dejando la base otra vez sin las columnas que esperan.
# Antes de reintroducir esa feature hay que borrar esas tres filas a mano.
#
# Lo mismo con `get-candles`: la base tiene los params `broker`/`start_date`/
# `end_date` que la migración 0058 perdida le añadió, pero ni el fixture ni
# `GetCandlesExecutor` ni el catálogo del frontend los conocen. No se tocan
# acá (no rompen nada hoy, solo sobran), pero cualquier migración futura que
# recargue el fixture sobre `get-candles` los va a borrar en silencio.

RESTORE_COLUMN = """
ALTER TABLE workflows_nodedocumentation
    ADD COLUMN IF NOT EXISTS description_md text NOT NULL DEFAULT '';
"""

DROP_ORPHAN_COLUMNS = """
ALTER TABLE workflows_nodedocumentation
    DROP COLUMN IF EXISTS sections,
    DROP COLUMN IF EXISTS tags,
    DROP COLUMN IF EXISTS version;
"""

# La ÚNICA fila con documentación real escrita era `get-candles` (las otras
# 308 eran esqueletos vacíos que sembró la 0060). Se rescata acá, convertida
# a Markdown plano, para no perderla al soltar la columna `sections`.
# `WHERE description_md = ''` para no pisar nada si alguien ya la reescribió.
GET_CANDLES_DOC = """
Lee velas históricas ya guardadas en la base de datos (tabla `Candle`) — no llama a ningún broker en tiempo real, solo consulta lo que ya está persistido.

Es una fuente de datos "manual": si `Timeframe`/`Broker` quedan en blanco, usa el timeframe/proveedor de la corrida actual (`tick.timeframe` / broker de datos del backtest o del grafo en vivo). `End Date` nunca puede superar la vela actual de la corrida, aunque se configure una fecha futura — evita look-ahead bias en un backtest.

Con `Start Date` vacío, trae las últimas `Limit` velas hasta `End Date`. Con `Start Date` con valor, trae todo el rango `Start Date`–`End Date` y recién ahí recorta a las últimas `Limit` (si `Limit` es `0`, no recorta: devuelve el rango completo).

## Entradas

| Puerto | Tipo | Requerido | Descripción |
|---|---|---|---|
| Input | `any` | No | Solo dispara la lectura — el valor que trae no se usa. |
| Chart | `chart` (sub-node slot) | No | Slot "Use in Chart" — conecta un sub-nodo para dibujar las velas leídas en el chart del builder. |

## Salida

Un único puerto `Output` (`any`):

| Campo | Tipo | Descripción |
|---|---|---|
| status | string | `"success"` o `"error"`. |
| symbol | string | Símbolo de la corrida (`tick.symbol`). |
| timeframe | string | Timeframe efectivamente usado (ya resuelto, no el parámetro crudo). |
| candles | list | Velas leídas como registros. Vacío si `status` es `"error"` o si no hay datos en el rango. |
| message | string | Solo presente cuando `status` es `"error"` — detalle de la excepción. |

## Parámetros

| Parámetro | Tipo | Default | Descripción |
|---|---|---|---|
| Timeframe | select | (vacío) | Vacío = mismo timeframe que la corrida actual. |
| Limit | number | 500 | Máximo de velas a traer. Con `Start Date` vacío, `0` devuelve 0 velas (no "sin límite"). Con `Start Date` configurado, `0` sí significa "sin límite" (trae todo el rango). |
| Broker | select | (vacío) | Vacío = mismo broker/proveedor de datos que la corrida. Opciones = brokers activos reales. |
| Start Date | text (ISO) | (vacío) | Vacío = sin límite inferior, la ventana queda acotada solo por `Limit`/`End Date`. |
| End Date | text (ISO) | (vacío) | Vacío = hasta la vela actual de la corrida. Nunca puede superar el tick actual aunque se configure a futuro. |

> Los parámetros `Broker`, `Start Date` y `End Date` están declarados en la base de datos pero `GetCandlesExecutor` todavía no los lee — quedaron a medias tras revertirse la feature. Configurarlos hoy no cambia nada.
"""


def rescue_get_candles_doc(apps, schema_editor):
    """Vuelca a `description_md` la única documentación real que vivía en
    `sections`. Se ejecuta ENTRE restaurar la columna y soltar las huérfanas.
    Silencioso si `sections` no existe (base que nunca divergió)."""
    with schema_editor.connection.cursor() as cursor:
        cursor.execute(
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_name = 'workflows_nodedocumentation' AND column_name = 'sections'"
        )
        if cursor.fetchone() is None:
            return
        cursor.execute(
            "UPDATE workflows_nodedocumentation SET description_md = %s "
            "WHERE node_type_id = 'get-candles' AND description_md = ''",
            [GET_CANDLES_DOC.strip()],
        )


def noop(apps, schema_editor):
    """Sin reverso: el esquema al que se volvería es precisamente el que
    está roto para el código de esta rama."""


class Migration(migrations.Migration):

    dependencies = [
        ("workflows", "0058_balance_executable"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunSQL(RESTORE_COLUMN, migrations.RunSQL.noop),
                migrations.RunPython(rescue_get_candles_doc, noop),
                migrations.RunSQL(DROP_ORPHAN_COLUMNS, migrations.RunSQL.noop),
            ],
            state_operations=[],
        ),
    ]
