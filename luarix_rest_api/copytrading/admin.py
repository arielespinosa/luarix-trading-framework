from django.contrib import admin

from copytrading.models import CopyAllocation, Follow, TraderProfile

admin.site.register(TraderProfile)
admin.site.register(Follow)
admin.site.register(CopyAllocation)
