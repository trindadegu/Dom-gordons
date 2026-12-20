from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from apps.catalog.models import Barber, Service


class Appointment(models.Model):
    class Status(models.TextChoices):
        CONFIRMED = "confirmed", "Confirmado"
        CANCELLED = "cancelled", "Cancelado"
        COMPLETED = "completed", "Concluído"
        NO_SHOW = "no_show", "Não compareceu"

    customer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="appointments")
    barber = models.ForeignKey(Barber, on_delete=models.PROTECT, related_name="appointments")
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.CONFIRMED)
    total_cents = models.PositiveIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def service_names(self):
        return ", ".join(item.service_name for item in self.services.all())

    @property
    def duration_minutes(self):
        return int((self.ends_at - self.starts_at).total_seconds() // 60)

    def clean(self):
        if self.ends_at <= self.starts_at:
            raise ValidationError("O término deve ser posterior ao início.")

    class Meta:
        ordering = ["starts_at"]
        indexes = [models.Index(fields=["barber", "starts_at"])]


class AppointmentService(models.Model):
    appointment = models.ForeignKey(Appointment, on_delete=models.CASCADE, related_name="services")
    service = models.ForeignKey(Service, on_delete=models.PROTECT, null=True, blank=True)
    service_name = models.CharField(max_length=120)
    price_cents = models.PositiveIntegerField()
    duration_minutes = models.PositiveSmallIntegerField()

    class Meta:
        ordering = ["id"]
