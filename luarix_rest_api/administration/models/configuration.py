from django.db import models
from luarix_rest_api.mixins.models.abstracts import TimestampedModel


DEFAULT_CONFIG = {

    "trading":{
        "min_"
    }
}



class Configuration(TimestampedModel, models.Model):
    values = models.JSONField(default=DEFAULT_CONFIG)