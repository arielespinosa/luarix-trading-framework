from django.contrib import admin

from core.models import Instrument, WatchlistItem

admin.site.register(Instrument)
admin.site.register(WatchlistItem)
