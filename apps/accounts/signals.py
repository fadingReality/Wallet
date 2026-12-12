from django.conf import settings
from django.db.models.signals import post_save
from django.dispatch import receiver

from .models import Customer, User


@receiver(post_save, sender=settings.AUTH_USER_MODEL)
def create_user_customer(sender, instance, created, raw=False, **kwargs):
    if created and not raw and instance.role == User.Role.USER:
        Customer.objects.get_or_create(user=instance)
