from django.contrib import admin

from .models import Barber, BarberService, BarberTimeOff, Service, WorkingHours


@admin.register(Service)
class ServiceAdmin(admin.ModelAdmin):
    list_display = ("name", "category", "price_cents", "duration_minutes", "active")
    list_filter = ("category", "active")
    search_fields = ("name", "category")


@admin.register(Barber)
class BarberAdmin(admin.ModelAdmin):
    list_display = ("name", "whatsapp", "user", "active")
    list_filter = ("active",)
    search_fields = ("name", "user__username", "user__email")
    autocomplete_fields = ("user",)


admin.site.register([BarberService, WorkingHours, BarberTimeOff])
