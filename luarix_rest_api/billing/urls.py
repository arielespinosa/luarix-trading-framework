from django.urls import path
from rest_framework.routers import DefaultRouter

from billing.viewsets import MyPlanView, PlanViewSet

router = DefaultRouter()
router.register("billing/plans", PlanViewSet, basename="plan")

urlpatterns = [
    path("billing/my-plan/", MyPlanView.as_view(), name="my-plan"),
] + router.urls
