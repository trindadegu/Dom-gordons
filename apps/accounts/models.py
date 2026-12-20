from django.conf import settings
from django.db import models


class CustomerProfile(models.Model):
    """Dados opcionais de apresentação/contato do cliente."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="customer_profile"
    )
    display_name = models.CharField("nome de exibição", max_length=120, blank=True)
    phone = models.CharField("telefone", max_length=32, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "perfil do cliente"
        verbose_name_plural = "perfis dos clientes"

    def __str__(self):
        return self.display_name or self.user.get_username()
