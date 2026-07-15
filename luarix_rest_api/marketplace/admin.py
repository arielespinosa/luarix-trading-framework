from django.contrib import admin

from marketplace.models import MarketplaceListing, MarketplaceReview, MarketplaceSubscription

admin.site.register(MarketplaceListing)
admin.site.register(MarketplaceReview)
admin.site.register(MarketplaceSubscription)
