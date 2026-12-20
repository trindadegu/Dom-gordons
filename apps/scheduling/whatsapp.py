import re
from urllib.parse import quote

from django.conf import settings
from django.utils import timezone


def whatsapp_digits(value):
    digits = re.sub(r"\D", "", value or "")
    # Número brasileiro sem DDI: acrescenta 55. Não inventa número ausente.
    if len(digits) in {10, 11}:
        digits = "55" + digits
    return digits if 12 <= len(digits) <= 15 else ""


def barber_whatsapp_url(barber, message):
    number = whatsapp_digits(getattr(barber, "whatsapp", "")) or whatsapp_digits(
        getattr(settings, "BUSINESS_WHATSAPP", "")
    )
    if not number:
        return ""
    return f"https://wa.me/{number}?text={quote(message)}"


def appointment_whatsapp_url(appointment):
    starts = timezone.localtime(appointment.starts_at)
    services = ", ".join(item.service_name for item in appointment.services.all())
    message = (
        f"Olá, {appointment.barber.name}! Sou cliente da Dom Gordons e quero confirmar "
        f"meu agendamento de {services} em {starts:%d/%m/%Y} às {starts:%H:%M}. Obrigado!"
    )
    return barber_whatsapp_url(appointment.barber, message)


def slot_whatsapp_url(barber, slot, services):
    starts = slot["starts_at_dt"]
    names = ", ".join(service.name for service in services)
    message = (
        f"Olá, {barber.name}! Quero confirmar {names} em {starts:%d/%m/%Y} "
        f"às {starts:%H:%M} na Dom Gordons. Pode me ajudar?"
    )
    return barber_whatsapp_url(barber, message)


def customer_whatsapp_url(appointment):
    """Link para a equipe chamar o cliente, só se ele cadastrou telefone."""
    profile = getattr(appointment.customer, "customer_profile", None)
    number = whatsapp_digits(getattr(profile, "phone", ""))
    if not number:
        return ""
    starts = timezone.localtime(appointment.starts_at)
    services = ", ".join(item.service_name for item in appointment.services.all())
    name = appointment.customer.get_full_name() or appointment.customer.username
    message = (
        f"Olá, {name}! Aqui é da Dom Gordons, sobre seu agendamento de {services} "
        f"em {starts:%d/%m/%Y} às {starts:%H:%M} com {appointment.barber.name}. "
        "Podemos confirmar?"
    )
    return f"https://wa.me/{number}?text={quote(message)}"
