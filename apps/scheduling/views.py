from datetime import date, datetime, timedelta
from itertools import groupby

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.catalog.models import Barber, Service
from .models import Appointment, AppointmentService
from .services import available_slots, has_minimum_lead, lead_time_label
from .whatsapp import appointment_whatsapp_url, slot_whatsapp_url


def _group_services(services):
    return [
        {"category": category or "Serviços", "services": list(items)}
        for category, items in groupby(services, key=lambda item: item.category or "Serviços")
    ]


def _context(service_ids=None, barber_id=None, selected_date=None):
    service_ids = [int(value) for value in (service_ids or [])]
    services = list(Service.objects.filter(active=True).order_by("category", "price_cents", "name"))
    barbers = Barber.objects.filter(active=True).prefetch_related("services").order_by("name")
    chosen_date = selected_date or timezone.localdate()
    slots = available_slots(chosen_date, service_ids, barber_id) if service_ids else []
    selected_services = [item for item in services if item.id in set(service_ids)]
    return {
        "services": services,
        "service_groups": _group_services(services),
        "barbers": barbers,
        "slots": slots,
        "selected_service_ids": service_ids,
        "selected_services": selected_services,
        "selected_total_cents": sum(item.price_cents for item in selected_services),
        "selected_duration_minutes": sum(item.duration_minutes for item in selected_services),
        "selected_barber_id": int(barber_id) if barber_id else None,
        "selected_date": chosen_date.isoformat(),
        "min_date": timezone.localdate().isoformat(),
        "searched": bool(service_ids),
    }


def _confirm_draft(request: HttpRequest) -> HttpResponse:
    if not request.user.is_authenticated:
        return render(request, "scheduling/confirm.html", {
            "error": "Entre na sua conta para confirmar o agendamento.", "requires_login": True,
        })
    draft = request.session.get("booking_draft")
    if not draft:
        return render(request, "scheduling/start.html", {
            **_context(), "error": "A seleção expirou. Escolha um novo horário.",
        })
    try:
        start = datetime.fromisoformat(draft["starts_at"])
        service_ids = [int(value) for value in draft["service_ids"]]
        barber_id = int(draft["barber_id"])
    except (KeyError, TypeError, ValueError):
        request.session.pop("booking_draft", None)
        return render(request, "scheduling/start.html", {
            **_context(), "error": "A seleção expirou. Escolha um novo horário.",
        })

    # Revalida expediente, pausa, folga, habilitação e passado no servidor.
    still_available = available_slots(start.date(), service_ids, barber_id)
    if not any(slot["starts_at"] == start.isoformat() for slot in still_available):
        return render(request, "scheduling/start.html", {
            **_context(service_ids, barber_id, start.date()),
            "error": "Esse horário não está mais disponível. Escolha outro.",
        })

    services = list(Service.objects.filter(id__in=service_ids, active=True))
    if len(services) != len(set(service_ids)):
        return render(request, "scheduling/start.html", {
            **_context(), "error": "Um dos serviços não está mais disponível. Monte a seleção novamente.",
        })
    with transaction.atomic():
        barber = Barber.objects.select_for_update().get(id=barber_id, active=True)
        end = start + timedelta(minutes=sum(item.duration_minutes for item in services))
        conflict = Appointment.objects.filter(
            barber=barber, status=Appointment.Status.CONFIRMED,
            starts_at__lt=end, ends_at__gt=start,
        ).exists()
        if conflict:
            return render(request, "scheduling/start.html", {
                **_context(service_ids, barber_id, start.date()),
                "error": "Esse horário acabou de ser reservado. Escolha outro.",
            })
        appointment = Appointment.objects.create(
            customer=request.user, barber=barber, starts_at=start, ends_at=end,
            total_cents=sum(item.price_cents for item in services),
        )
        AppointmentService.objects.bulk_create([
            AppointmentService(
                appointment=appointment, service=item, service_name=item.name,
                price_cents=item.price_cents, duration_minutes=item.duration_minutes,
            )
            for item in services
        ])
    request.session.pop("booking_draft", None)
    messages.success(request, "Agendamento confirmado.")
    return render(request, "scheduling/confirmed.html", {
        "appointment": appointment, "services": services,
        "whatsapp_url": appointment_whatsapp_url(appointment),
    })


def booking_start(request: HttpRequest) -> HttpResponse:
    if request.method == "GET":
        return render(request, "scheduling/start.html", _context())
    if request.POST.get("action") == "confirm":
        return _confirm_draft(request)

    service_ids = request.POST.getlist("service_ids")
    barber_id = request.POST.get("barber_id") or None
    selected_date = request.POST.get("date") or ""
    starts_at = request.POST.get("starts_at") or ""
    try:
        parsed_date = date.fromisoformat(selected_date)
        service_ids_int = [int(value) for value in service_ids]
        barber_id_int = int(barber_id) if barber_id else None
    except (TypeError, ValueError):
        return render(request, "scheduling/start.html", {
            **_context(), "error": "Escolha uma data e serviços válidos.",
        })
    if not service_ids_int:
        return render(request, "scheduling/start.html", {
            **_context([], barber_id_int, parsed_date),
            "error": "Selecione pelo menos um serviço para ver os horários.",
        })
    if parsed_date < timezone.localdate():
        return render(request, "scheduling/start.html", {
            **_context(service_ids_int, barber_id_int, timezone.localdate()),
            "error": "Escolha uma data de hoje em diante.",
        })

    context = _context(service_ids_int, barber_id_int, parsed_date)
    if request.POST.get("action") != "preview":
        return render(request, "scheduling/start.html", {**context, "error": "Escolha uma ação válida."})
    if not starts_at:
        if not context["slots"]:
            context["error"] = "Não há horários disponíveis nessa data. Escolha outra data ou profissional."
        return render(request, "scheduling/start.html", context)

    matching = next(
        (slot for slot in context["slots"]
         if slot["starts_at"].startswith(f"{parsed_date.isoformat()}T{starts_at}:")),
        None,
    )
    if not matching:
        return render(request, "scheduling/start.html", {
            **context, "error": "Esse horário não está mais disponível. Atualize a disponibilidade.",
        })
    request.session["booking_draft"] = {
        "service_ids": service_ids_int,
        "barber_id": matching["barber_id"],
        "starts_at": matching["starts_at"],
    }
    selected = list(Service.objects.filter(id__in=service_ids_int, active=True))
    barber = Barber.objects.filter(id=matching["barber_id"], active=True).first()
    return render(request, "scheduling/confirm.html", {
        "slot": matching, "services": selected,
        "requires_login": not request.user.is_authenticated,
        "whatsapp_url": slot_whatsapp_url(barber, matching, selected) if barber else "",
    })


def _own_future_appointment(request, appointment_id):
    appointment = get_object_or_404(
        Appointment.objects.select_related("barber").prefetch_related("services"),
        id=appointment_id, customer=request.user,
    )
    return appointment


@login_required
@require_POST
def cancel_appointment(request, appointment_id):
    with transaction.atomic():
        appointment = (
            Appointment.objects.select_for_update()
            .filter(id=appointment_id, customer=request.user)
            .first()
        )
        if appointment is None:
            raise Http404("Agendamento não encontrado.")
        if appointment.status != Appointment.Status.CONFIRMED or appointment.starts_at <= timezone.now():
            messages.error(request, "Só é possível cancelar um agendamento futuro confirmado.")
            return redirect("accounts:account")
        cancel_lead = getattr(settings, "CANCEL_MIN_LEAD_MINUTES", 0)
        if not has_minimum_lead(appointment.starts_at, cancel_lead):
            messages.error(request, f"Cancelamentos precisam de pelo menos {lead_time_label(cancel_lead)} de antecedência. Fale com a barbearia para ajudar.")
            return redirect("accounts:account")
        appointment.status = Appointment.Status.CANCELLED
        appointment.save(update_fields=["status", "updated_at"])
    messages.success(request, "Agendamento cancelado. O horário foi liberado.")
    return redirect("accounts:account")


@login_required
def reschedule_appointment(request, appointment_id):
    appointment = _own_future_appointment(request, appointment_id)
    if appointment.status != Appointment.Status.CONFIRMED or appointment.starts_at <= timezone.now():
        messages.error(request, "Só é possível remarcar um agendamento futuro confirmado.")
        return redirect("accounts:account")
    reschedule_lead = getattr(settings, "RESCHEDULE_MIN_LEAD_MINUTES", 0)
    if not has_minimum_lead(appointment.starts_at, reschedule_lead):
        messages.error(request, f"Remarcações precisam de pelo menos {lead_time_label(reschedule_lead)} de antecedência. Fale com a barbearia para ajudar.")
        return redirect("accounts:account")

    service_ids = [item.service_id for item in appointment.services.all() if item.service_id]
    if not service_ids or len(service_ids) != appointment.services.count():
        messages.error(request, "Não foi possível remarcar porque um serviço não está mais no catálogo.")
        return redirect("accounts:account")

    raw_date = request.POST.get("date") or request.GET.get("date") or ""
    try:
        chosen_date = date.fromisoformat(raw_date) if raw_date else timezone.localdate(appointment.starts_at)
    except ValueError:
        chosen_date = timezone.localdate()
        messages.error(request, "Escolha uma data válida.")
    if chosen_date < timezone.localdate():
        chosen_date = timezone.localdate()
        messages.error(request, "Escolha uma data de hoje em diante.")

    slots = available_slots(
        chosen_date, service_ids, appointment.barber_id,
        exclude_appointment_id=appointment.id,
    )
    context = {
        "appointment": appointment,
        "slots": slots,
        "selected_date": chosen_date.isoformat(),
        "min_date": timezone.localdate().isoformat(),
    }

    if request.method == "POST" and request.POST.get("starts_at"):
        requested = request.POST["starts_at"]
        matching = next((slot for slot in slots if slot["starts_at"] == requested), None)
        if not matching:
            context["error"] = "Esse horário não está mais disponível. Escolha outro."
            return render(request, "scheduling/reschedule.html", context)
        start = datetime.fromisoformat(matching["starts_at"])
        duration = timedelta(minutes=matching["duration_minutes"])
        end = start + duration
        with transaction.atomic():
            barber = Barber.objects.select_for_update().get(id=appointment.barber_id, active=True)
            locked = Appointment.objects.select_for_update().get(
                id=appointment.id, customer=request.user
            )
            if locked.status != Appointment.Status.CONFIRMED or locked.starts_at <= timezone.now() or not has_minimum_lead(locked.starts_at, reschedule_lead):
                messages.error(request, "Este agendamento não pode mais ser remarcado dentro da antecedência mínima.")
                return redirect("accounts:account")
            conflict = Appointment.objects.filter(
                barber=barber, status=Appointment.Status.CONFIRMED,
                starts_at__lt=end, ends_at__gt=start,
            ).exclude(id=locked.id).exists()
            if conflict:
                context["error"] = "Esse horário acabou de ser reservado. Escolha outro."
                context["slots"] = available_slots(
                    chosen_date, service_ids, appointment.barber_id,
                    exclude_appointment_id=appointment.id,
                )
                return render(request, "scheduling/reschedule.html", context)
            locked.starts_at = start
            locked.ends_at = end
            locked.save(update_fields=["starts_at", "ends_at", "updated_at"])
        messages.success(request, "Agendamento remarcado com sucesso.")
        return redirect("accounts:account")

    return render(request, "scheduling/reschedule.html", context)
