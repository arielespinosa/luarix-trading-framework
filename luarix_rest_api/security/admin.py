from django.contrib import admin
from security.models import NotificationPreference, PersonalApiKey, User


admin.site.register(User)
admin.site.register(PersonalApiKey)
admin.site.register(NotificationPreference)
