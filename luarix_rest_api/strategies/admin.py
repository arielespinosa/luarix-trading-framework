from django.contrib import admin

from strategies.models import Condition, ConditionType, Fractal, Strategy

admin.site.register(Fractal)
admin.site.register(Strategy)
admin.site.register(ConditionType)
admin.site.register(Condition)
