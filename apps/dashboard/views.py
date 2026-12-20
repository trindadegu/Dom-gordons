from datetime import date, timedelta

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Sum
from django.shortcuts import render
from django.utils import timezone

from apps.catalog.models import Barber
from apps.scheduling.models import Appointment
from .permissions import can_access_barber_panel


@login_required
def panel(request):
    if not can_access_barber_panel(request.user):
        raise PermissionDenied("Área restrita à equipe da barbearia.")

    raw_date = request.GET.get("data") or ""
    try:
        chosen_date = date.fromisoformat(raw_date) if raw_date else timezone.localdate()
    except ValueError:
        chosen_date = timezone.localdate()

    linked_barber = getattr(request.user, "barber_profile", None)
    restrict_to_linked = bool(linked_barber and not (request.user.is_staff or request.user.is_superuser))
    selected_barber_id = None
    if restrict_to_linked:
        selected_barber_id = linked_barber.id
    else:
        raw_barber = request.GET.get("barbeiro") or ""
        if raw_barber.isdigit():
            selected_barber_id = int(raw_barber)

    day_start = timezone.make_aware(
        timezone.datetime.combine(chosen_date, timezone.datetime.min.time())
    )
    day_end = day_start + timedelta(days=1)
    appointments = (
        Appointment.objects.filter(starts_at__gte=day_start, starts_at__lt=day_end)
        .select_related("barber", "customer")
        .prefetch_related("services")
        .order_by("starts_at", "barber__name")
    )
    if selected_barber_id:
        appointments = appointments.filter(barber_id=selected_barber_id)

    confirmed = appointments.filter(status=Appointment.Status.CONFIRMED)
    totals = confirmed.aggregate(count=Count("id"), revenue_cents=Sum("total_cents"))
    upcoming_end = timezone.now() + timedelta(days=14)
    upcoming = (
        Appointment.objects.filter(
            status=Appointment.Status.CONFIRMED,
            starts_at__gt=timezone.now(), starts_at__lte=upcoming_end,
        )
        .select_related("barber", "customer")
        .prefetch_related("services")
        .order_by("starts_at")
    )
    if selected_barber_id:
        upcoming = upcoming.filter(barber_id=selected_barber_id)
    upcoming = upcoming[:30]

    return render(request, "dashboard/panel.html", {
        "appointments": appointments,
        "upcoming_appointments": upcoming,
        "barbers": Barber.objects.filter(active=True).order_by("name"),
        "selected_date": chosen_date.isoformat(),
        "selected_date_obj": chosen_date,
        "selected_barber_id": selected_barber_id,
        "restrict_to_linked": restrict_to_linked,
        "total_appointments": totals["count"] or 0,
        "total_revenue_cents": totals["revenue_cents"] or 0,
        "cancelled_count": appointments.filter(status=Appointment.Status.CANCELLED).count(),
    })
