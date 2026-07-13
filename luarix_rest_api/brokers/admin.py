from django.contrib import admin

from brokers.models import Broker, BrokerAccount, Fill, Order, Position

admin.site.register(Broker)
admin.site.register(BrokerAccount)
admin.site.register(Order)
admin.site.register(Fill)
admin.site.register(Position)
