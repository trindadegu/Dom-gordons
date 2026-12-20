from decimal import Decimal

from django import template

register = template.Library()


@register.filter
def brl(cents):
    """Formata centavos como moeda brasileira: 123456 -> R$ 1.234,56."""
    try:
        value = Decimal(int(cents)) / Decimal("100")
    except (TypeError, ValueError):
        return "R$ 0,00"
    formatted = f"{value:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"R$ {formatted}"


@register.filter
def duration_label(minutes):
    try:
        minutes = int(minutes)
    except (TypeError, ValueError):
        return ""
    if minutes < 60:
        return f"{minutes} min"
    hours, rest = divmod(minutes, 60)
    return f"{hours}h" if not rest else f"{hours}h{rest:02d}"
