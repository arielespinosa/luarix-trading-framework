from django.contrib import admin

from billing.models import Plan, UserPlan

admin.site.register(Plan)
admin.site.register(UserPlan)
