# Generated manually on 2026-07-13

from django.db import migrations


def reencrypt_existing_rows(apps, schema_editor):
    # Re-guarda cada BrokerAccount existente -- EncryptedCharField.get_prep_value
    # cifra en el UPDATE; las filas que ya estaban en texto plano (creadas
    # antes de 0005) quedan cifradas de verdad, no solo el field type nuevo.
    BrokerAccount = apps.get_model("brokers", "BrokerAccount")
    for account in BrokerAccount.objects.all().iterator():
        account.save(update_fields=["api_key", "api_secret", "api_passphrase"])


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("brokers", "0005_fase5_encrypt_broker_credentials"),
    ]

    operations = [
        migrations.RunPython(reencrypt_existing_rows, noop_reverse),
    ]
