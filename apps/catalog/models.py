from decimal import Decimal

from django.conf import settings
from django.db import models


class Service(models.Model):
    name = models.CharField(max_length=120)
    description = models.TextField(blank=True)
    price_cents = models.PositiveIntegerField()
    duration_minutes = models.PositiveSmallIntegerField()
    category = models.CharField(max_length=80, blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    @property
    def price_reais(self):
        return Decimal(self.price_cents) / Decimal("100")


class Barber(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="barber_profile", verbose_name="usuário vinculado",
    )
    name = models.CharField(max_length=120)
    whatsapp = models.CharField(
        max_length=32, blank=True,
        help_text="WhatsApp do barbeiro com DDI e DDD. Vazio usa BUSINESS_WHATSAPP.",
    )
    bio = models.TextField(blank=True)
    photo = models.ImageField(upload_to="barbers/", blank=True, null=True)
    active = models.BooleanField(default=True)
    services = models.ManyToManyField(Service, through="BarberService")

    def __str__(self):
        return self.name


class BarberService(models.Model):
    barber = models.ForeignKey(Barber, on_delete=models.CASCADE)
    service = models.ForeignKey(Service, on_delete=models.PROTECT)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["barber", "service"], name="unique_barber_service")]


class WorkingHours(models.Model):
    barber = models.ForeignKey(Barber, on_delete=models.CASCADE, related_name="working_hours")
    weekday = models.PositiveSmallIntegerField()
    opens_at = models.TimeField()
    closes_at = models.TimeField()
    break_start = models.TimeField(null=True, blank=True)
    break_end = models.TimeField(null=True, blank=True)
    is_open = models.BooleanField(default=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["barber", "weekday"], name="unique_barber_weekday")]
        ordering = ["barber", "weekday"]


class BarberTimeOff(models.Model):
    barber = models.ForeignKey(Barber, on_delete=models.CASCADE, related_name="time_off")
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    reason = models.CharField(max_length=200, blank=True)

    def __str__(self):
        return f"{self.barber} — {self.starts_at:%Y-%m-%d}"
