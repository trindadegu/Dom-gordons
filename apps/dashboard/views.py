from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.agent_api.models import AgentHandoff
from apps.catalog.models import Barber, BarberTimeOff
from apps.scheduling.models import Appointment
from apps.scheduling.services import check_slot, has_minimum_lead, lead_time_label
from apps.scheduling.whatsapp import customer_whatsapp_url
from .permissions import can_access_barber_panel

SAO_PAULO = ZoneInfo("America/Sao_Paulo")


def _require_panel(request):
    if not can_access_barber_panel(request.user):
        raise PermissionDenied("Área restrita à equipe da barbearia.")


def _linked_barber(request):
    linked = getattr(request.user, "barber_profile", None)
    if linked and not (request.user.is_staff or request.user.is_superuser):
        return linked
    return None


def _scoped_appointment(request, appointment_id):
    qs = Appointment.objects.select_related("barber", "customer").prefetch_related("services")
    linked = _linked_barber(request)
    if linked:
        qs = qs.filter(barber=linked)
    return get_object_or_404(qs, id=appointment_id)


def _back(request):
    target = request.POST.get("next") or "/painel/"
    return redirect(target if target.startswith("/painel/") else "/painel/")


@login_required
def panel(request):
    _require_panel(request)
    raw_date = request.GET.get("data") or ""
    try:
        chosen_date = date.fromisoformat(raw_date) if raw_date else timezone.localdate()
    except ValueError:
        chosen_date = timezone.localdate()

    linked_barber = _linked_barber(request)
    restrict_to_linked = bool(linked_barber)
    selected_barber_id = None
    if restrict_to_linked:
        selected_barber_id = linked_barber.id
    else:
        raw_barber = request.GET.get("barbeiro") or ""
        if raw_barber.isdigit():
            selected_barber_id = int(raw_barber)

    day_start = datetime.combine(chosen_date, time.min, tzinfo=SAO_PAULO)
    day_end = day_start + timedelta(days=1)
    appointments = (
        Appointment.objects.filter(starts_at__gte=day_start, starts_at__lt=day_end)
        .select_related("barber", "customer", "customer__customer_profile")
        .prefetch_related("services")
        .order_by("starts_at", "barber__name")
    )
    if selected_barber_id:
        appointments = appointments.filter(barber_id=selected_barber_id)
    appointments = list(appointments)
    for appointment in appointments:
        appointment.whatsapp_url = customer_whatsapp_url(appointment)

    confirmed = [item for item in appointments if item.status == Appointment.Status.CONFIRMED]
    upcoming = (
        Appointment.objects.filter(
            status=Appointment.Status.CONFIRMED,
            starts_at__gt=timezone.now(), starts_at__lte=timezone.now() + timedelta(days=14),
        )
        .select_related("barber", "customer", "customer__customer_profile")
        .prefetch_related("services")
        .order_by("starts_at")
    )
    if selected_barber_id:
        upcoming = upcoming.filter(barber_id=selected_barber_id)
    upcoming = list(upcoming[:30])
    for appointment in upcoming:
        appointment.whatsapp_url = customer_whatsapp_url(appointment)

    blocks = BarberTimeOff.objects.filter(ends_at__gt=timezone.now()).select_related("barber")
    if selected_barber_id:
        blocks = blocks.filter(barber_id=selected_barber_id)
    handoffs = AgentHandoff.objects.exclude(status=AgentHandoff.Status.RESOLVED)[:10]

    return render(request, "dashboard/panel.html", {
        "appointments": appointments,
        "upcoming_appointments": upcoming,
        "barbers": Barber.objects.filter(active=True).order_by("name"),
        "selected_date": chosen_date.isoformat(),
        "selected_date_obj": chosen_date,
        "selected_barber_id": selected_barber_id,
        "restrict_to_linked": restrict_to_linked,
        "total_appointments": len(confirmed),
        "total_revenue_cents": sum(item.total_cents for item in confirmed),
        "cancelled_count": sum(1 for item in appointments if item.status == Appointment.Status.CANCELLED),
        "completed_count": sum(1 for item in appointments if item.status == Appointment.Status.COMPLETED),
        "no_show_count": sum(1 for item in appointments if item.status == Appointment.Status.NO_SHOW),
        "blocks": blocks.order_by("starts_at")[:20],
        "handoffs": handoffs,
        "open_handoffs_count": AgentHandoff.objects.exclude(status=AgentHandoff.Status.RESOLVED).count(),
    })


@login_required
@require_POST
def appointment_action(request, appointment_id):
    _require_panel(request)
    appointment = _scoped_appointment(request, appointment_id)
    action = request.POST.get("action") or ""

    if action == "reschedule":
        raw = request.POST.get("novo_inicio") or ""
        try:
            new_start = datetime.fromisoformat(raw)
        except ValueError:
            messages.error(request, "Informe o novo dia e horário para remarcar.")
            return _back(request)
        if timezone.is_naive(new_start):
            new_start = new_start.replace(tzinfo=SAO_PAULO)
        lead = getattr(settings, "RESCHEDULE_MIN_LEAD_MINUTES", 0)
        if not has_minimum_lead(new_start, lead):
            messages.error(request, f"Remarcação precisa de {lead_time_label(lead)} de antecedência.")
            return _back(request)
        check = check_slot(
            new_start.date(), new_start.timetz().replace(tzinfo=None),
            appointment.duration_minutes, appointment.barber,
            exclude_appointment_id=appointment.id,
        )
        if not check["available"]:
            messages.error(request, "Esse novo horário não está livre para esse barbeiro.")
            return _back(request)
        appointment.starts_at = new_start
        appointment.ends_at = new_start + timedelta(minutes=appointment.duration_minutes)
        appointment.status = Appointment.Status.CONFIRMED
        appointment.save(update_fields=["starts_at", "ends_at", "status", "updated_at"])
        messages.success(request, "Agendamento remarcado.")
        return _back(request)

    transitions = {
        "confirm": Appointment.Status.CONFIRMED,
        "complete": Appointment.Status.COMPLETED,
        "cancel": Appointment.Status.CANCELLED,
        "no_show": Appointment.Status.NO_SHOW,
    }
    if action not in transitions:
        messages.error(request, "Ação inválida.")
        return _back(request)
    if action == "confirm":
        check = check_slot(
            timezone.localdate(appointment.starts_at, SAO_PAULO),
            timezone.localtime(appointment.starts_at, SAO_PAULO).timetz().replace(tzinfo=None),
            appointment.duration_minutes, appointment.barber,
            exclude_appointment_id=appointment.id,
        )
        if not check["available"]:
            messages.error(request, "Não dá para reconfirmar: o horário já está ocupado/indisponível.")
            return _back(request)
    appointment.status = transitions[action]
    appointment.save(update_fields=["status", "updated_at"])
    labels = {"confirm": "confirmado", "complete": "concluído",
              "cancel": "cancelado", "no_show": "marcado como não compareceu"}
    messages.success(request, f"Agendamento {labels[action]}.")
    return _back(request)


@login_required
@require_POST
def create_block(request):
    _require_panel(request)
    linked = _linked_barber(request)
    barber_id = linked.id if linked else request.POST.get("barbeiro")
    barber = get_object_or_404(Barber, id=barber_id, active=True)
    try:
        block_date = date.fromisoformat(request.POST.get("data") or "")
        start_time = time.fromisoformat(request.POST.get("inicio") or "")
        end_time = time.fromisoformat(request.POST.get("fim") or "")
    except ValueError:
        messages.error(request, "Confira data, início e fim do bloqueio.")
        return _back(request)
    starts_at = datetime.combine(block_date, start_time, tzinfo=SAO_PAULO)
    ends_at = datetime.combine(block_date, end_time, tzinfo=SAO_PAULO)
    if ends_at <= starts_at:
        messages.error(request, "O fim do bloqueio precisa ser depois do início.")
        return _back(request)
    conflict = Appointment.objects.filter(
        barber=barber, status=Appointment.Status.CONFIRMED,
        starts_at__lt=ends_at, ends_at__gt=starts_at,
    ).exists()
    if conflict:
        messages.error(
            request,
            "Já existe agendamento confirmado nesse período. Remarque/cancele antes de bloquear.",
        )
        return _back(request)
    BarberTimeOff.objects.create(
        barber=barber, starts_at=starts_at, ends_at=ends_at,
        reason=(request.POST.get("motivo") or "").strip()[:200],
    )
    messages.success(request, f"Horário bloqueado para {barber.name}.")
    return _back(request)


@login_required
@require_POST
def delete_block(request, block_id):
    _require_panel(request)
    qs = BarberTimeOff.objects.all()
    linked = _linked_barber(request)
    if linked:
        qs = qs.filter(barber=linked)
    block = get_object_or_404(qs, id=block_id)
    block.delete()
    messages.success(request, "Bloqueio removido; horário liberado.")
    return _back(request)


@login_required
@require_POST
def handoff_action(request, handoff_id):
    _require_panel(request)
    handoff = get_object_or_404(AgentHandoff, id=handoff_id)
    status = request.POST.get("status") or ""
    if status not in AgentHandoff.Status.values:
        messages.error(request, "Status inválido.")
        return _back(request)
    handoff.status = status
    handoff.save(update_fields=["status", "updated_at"])
    messages.success(request, "Atendimento do agente atualizado.")
    return _back(request)
