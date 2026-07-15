from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from billing.models import Plan, UserPlan
from billing.serializers.user_plan import UserPlanSerializer


class MyPlanView(APIView):
    """"Me"-shaped endpoint (no es list/detail CRUD, un solo objeto por
    usuario) -- mismo criterio que `security.viewsets.user.MeView`.
    GET crea un `UserPlan` en "free" si el usuario todavía no tiene uno
    (evita un estado nulo en el frontend)."""

    permission_classes = [IsAuthenticated]

    def _get_or_create(self, user) -> UserPlan:
        user_plan, _ = UserPlan.objects.get_or_create(owner=user, defaults={"plan_id": "free"})
        return user_plan

    def get(self, request):
        return Response(UserPlanSerializer(self._get_or_create(request.user)).data)

    def put(self, request):
        plan_id = request.data.get("plan")
        try:
            plan = Plan.objects.get(pk=plan_id)
        except Plan.DoesNotExist:
            raise ValidationError({"plan": "Plan desconocido."})

        user_plan = self._get_or_create(request.user)
        user_plan.plan = plan
        user_plan.save(update_fields=["plan", "updated_at"])
        return Response(UserPlanSerializer(user_plan).data)
