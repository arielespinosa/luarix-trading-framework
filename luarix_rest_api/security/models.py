from django.db import models
from django.contrib.auth.models import AbstractUser


class User(AbstractUser):
    avatar = models.ImageField(upload_to="avatars", blank=True, null=True)

    class Meta:
        ordering = ['first_name', 'last_name', 'username']

    def __str__(self):
        return self.username
