import logging
import uuid

from django.db.models.signals import post_save
from django.dispatch import receiver

from brokers.models import Order, OrderStatusChoices
from copytrading.models import CopyAllocation, CopyAllocationStatusChoices, TraderProfile

logger = logging.getLogger(__name__)

_creating_copy_order = False


@receiver(post_save, sender=Order)
def replicate_order_to_copiers(sender, instance, created, **kwargs):
    """Cuando un trader crea una orden, replicarla a todas las copias activas."""
    global _creating_copy_order
    if _creating_copy_order:
        return
    if not created:
        return
    if instance.status != OrderStatusChoices.NEW:
        return

    try:
        trader_profile = TraderProfile.objects.get(owner_id=instance.owner_id)
    except TraderProfile.DoesNotExist:
        return

    active_copies = CopyAllocation.objects.filter(
        trader=trader_profile,
        status=CopyAllocationStatusChoices.ACTIVE,
    ).select_related("owner")

    if not active_copies.exists():
        return

    logger.info(
        "Copy-trading: replicating order %s from trader %s to %d copiers",
        instance.client_order_id, trader_profile.handle, active_copies.count(),
    )

    _creating_copy_order = True
    try:
        for copy in active_copies:
            if copy.owner_id == instance.owner_id:
                continue

            copier_account = (
                instance.broker_account.__class__.objects.filter(
                    owner=copy.owner,
                    broker=instance.broker_account.broker,
                    is_active=True,
                )
                .order_by("-testnet", "-is_active")
                .first()
            )
            if not copier_account:
                logger.warning(
                    "Copy-trading: copier %d has no broker account for broker %s, skipping",
                    copy.owner_id, instance.broker_account.broker_id,
                )
                continue

            Order.objects.create(
                owner=copy.owner,
                broker_account=copier_account,
                strategy=instance.strategy,
                symbol=instance.symbol,
                side=instance.side,
                order_type=instance.order_type,
                quantity=instance.quantity,
                price=instance.price,
                time_in_force=instance.time_in_force,
                status=OrderStatusChoices.NEW,
                client_order_id=f"copy-{instance.client_order_id}-{copy.id}-{uuid.uuid4().hex[:8]}",
                metadata={
                    **instance.metadata,
                    "copy_trading": {
                        "source_order_id": instance.id,
                        "source_owner_id": instance.owner_id,
                        "copy_allocation_id": copy.id,
                        "allocated_amount": str(copy.allocated_amount),
                    },
                },
            )
            logger.info(
                "Copy-trading: created copy order for user %d (allocation %d)",
                copy.owner_id, copy.id,
            )
    finally:
        _creating_copy_order = False
