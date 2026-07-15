from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.db import models


def _fernet():
    return Fernet(settings.FIELD_ENCRYPTION_KEY.encode())


class EncryptedCharField(models.CharField):
    """CharField cifrado en reposo con Fernet (simétrico). Pensado para
    credenciales de broker (BrokerAccount.api_key/api_secret/api_passphrase).
    """

    def get_prep_value(self, value):
        value = super().get_prep_value(value)
        if not value:
            return value
        return _fernet().encrypt(value.encode()).decode()

    def from_db_value(self, value, expression, connection):
        if not value:
            return value
        try:
            return _fernet().decrypt(value.encode()).decode()
        except InvalidToken:
            # Fila preexistente escrita antes de este campo, todavia en texto
            # plano -- ver migracion de re-cifrado (brokers/migrations).
            return value
