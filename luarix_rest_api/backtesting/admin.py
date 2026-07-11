from django.contrib import admin

from backtesting.models import BacktestRun, Trade, TradeEvent

admin.site.register(BacktestRun)
admin.site.register(Trade)
admin.site.register(TradeEvent)
