"""APIs internas servidor-a-servidor para o agente n8n da Dom Gordons.

O navegador do cliente nunca chama estas rotas e nunca recebe o token.
O n8n autentica com ``Authorization: Bearer <AGENT_INTERNAL_TOKEN>``
(também aceitamos ``X-Agent-Internal-Token`` para credencial Header Auth).
Django continua dono de preço, duração, expediente, conflito e isolamento.
"""

import hashlib
import hmac
import json
from datetime import date, datetime, timedelta
from functools import wraps

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from apps.catalog.models import Barber, Service, WorkingHours
from apps.scheduling.models import Appointment, AppointmentService
from apps.scheduling.services import available_slots, has_minimum_lead

from .models import AgentHandoff, AgentIdempotencyKey

User = get_user_model()
WEEKDAYS = ["segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo"]


def _error(code, message, status=400, details=None):
    payload = {"ok": False, "error": {"code": code, "message": message}}
    if details is not None:
        payload["error"]["details"] = details
    return JsonResponse(payload, status=status)


def _ok(data, status=200):
    return JsonResponse({"ok": True, "data": data}, status=status)


def _provided_token(request):
    auth = request.headers.get("Authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return request.headers.get("X-Agent-Internal-Token", "").strip()


def agent_auth(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        expected = getattr(settings, "AGENT_INTERNAL_TOKEN", "") or ""
        if not expected:
            return _error(
                "agent_not_configured",
                "API do agente não configurada no servidor (AGENT_INTERNAL_TOKEN ausente).",
                status=503,
            )
        provided = _provided_token(request)
        if not provided or not hmac.compare_digest(provided, expected):
            return _error("unauthorized", "Token interno inválido ou ausente.", status=401)
        # Rate limit simples por IP; 0 desliga. Não registra token nem corpo.
        limit = int(getattr(settings, "AGENT_API_RATE_LIMIT_PER_MINUTE", 120) or 0)
        if limit > 0:
            ip = request.META.get("REMOTE_ADDR", "unknown")
            key = f"agent-api:{ip}:{timezone.now():%Y%m%d%H%M}"
            try:
                count = cache.incr(key)
            except ValueError:
                cache.set(key, 1, timeout=70)
                count = 1
            if count > limit:
                return _error("rate_limited", "Muitas chamadas em pouco tempo. Tente novamente em instantes.", status=429)
        return view(request, *args, **kwargs)

    return csrf_exempt(wrapped)


def _json_body(request):
    if not request.body:
        return {}, None
    try:
        data = json.loads(request.body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None, _error("invalid_json", "Corpo da requisição não é JSON válido.")
    if not isinstance(data, dict):
        return None, _error("invalid_payload", "Esperado um objeto JSON.")
    return data, None


def _as_int(value, field, required=True, allow_zero=False):
    if value in (None, ""):
        if required:
            raise ValueError(f"Campo obrigatório: {field}.")
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"Campo inválido: {field}.")
    if number < 0 or (number == 0 and not allow_zero):
        raise ValueError(f"Campo inválido: {field}.")
    return number


def _service_ids(data):
    raw = data.get("service_ids", data.get("service_id"))
    if raw in (None, "", []):
        raise ValueError("Informe service_id ou service_ids.")
    values = raw if isinstance(raw, list) else [raw]
    ids = [_as_int(value, "service_id") for value in values]
    return list(dict.fromkeys(ids))


def _customer(data_or_value):
    raw = data_or_value.get("customer_id") if isinstance(data_or_value, dict) else data_or_value
    customer_id = _as_int(raw, "customer_id")
    customer = User.objects.filter(id=customer_id, is_active=True).first()
    if customer is None:
        raise LookupError("Cliente não encontrado ou inativo.")
    return customer


def _parse_datetime(value, field="starts_at"):
    if not value or not isinstance(value, str):
        raise ValueError(f"Campo obrigatório: {field} em ISO 8601.")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(f"Campo inválido: {field}. Use ISO 8601 com fuso, ex.: 2027-01-10T10:00:00-03:00.")
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed, timezone.get_current_timezone())
    return parsed


def _money(cents):
    return f"R$ {cents / 100:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _service_payload(service):
    return {
        "id": service.id,
        "name": service.name,
        "description": service.description,
        "category": service.category,
        "price_cents": service.price_cents,
        "price": _money(service.price_cents),
        "duration_minutes": service.duration_minutes,
    }


def _appointment_payload(appointment):
    items = list(appointment.services.all())
    return {
        "id": appointment.id,
        "customer_id": appointment.customer_id,
        "barber_id": appointment.barber_id,
        "barber_name": appointment.barber.name,
        "starts_at": timezone.localtime(appointment.starts_at).isoformat(),
        "ends_at": timezone.localtime(appointment.ends_at).isoformat(),
        "status": appointment.status,
        "duration_minutes": appointment.duration_minutes,
        "total_cents": appointment.total_cents,
        "total": _money(appointment.total_cents),
        "services": [
            {
                "id": item.service_id,
                "name": item.service_name,
                "price_cents": item.price_cents,
                "duration_minutes": item.duration_minutes,
            }
            for item in items
        ],
    }


def _require_confirmed(data):
    # O workflow atual confirma na conversa e pode não enviar o campo.
    # Se enviar confirmed=false, recusamos: ação sem confirmação não executa.
    if data.get("confirmed") is False:
        raise PermissionError("Ação exige confirmação explícita do cliente antes de executar.")


@agent_auth
@require_GET
def services(request):
    items = Service.objects.filter(active=True).order_by("category", "price_cents", "name")
    return _ok({"services": [_service_payload(item) for item in items]})


@agent_auth
@require_GET
def barbers(request):
    items = Barber.objects.filter(active=True).prefetch_related("services").order_by("name")
    return _ok({
        "barbers": [
            {
                "id": barber.id,
                "name": barber.name,
                "bio": barber.bio,
                "service_ids": [service.id for service in barber.services.all() if service.active],
                "services": [service.name for service in barber.services.all() if service.active],
            }
            for barber in items
        ]
    })


@agent_auth
@require_GET
def business_info(request):
    hours = []
    rows = (
        WorkingHours.objects.filter(barber__active=True, is_open=True)
        .order_by("weekday", "opens_at")
    )
    seen = set()
    for row in rows:
        key = (row.weekday, row.opens_at, row.closes_at, row.break_start, row.break_end)
        if key in seen:
            continue
        seen.add(key)
        hours.append({
            "weekday": row.weekday,
            "weekday_name": WEEKDAYS[row.weekday],
            "opens_at": row.opens_at.strftime("%H:%M"),
            "closes_at": row.closes_at.strftime("%H:%M"),
            "break_start": row.break_start.strftime("%H:%M") if row.break_start else None,
            "break_end": row.break_end.strftime("%H:%M") if row.break_end else None,
        })
    return _ok({
        "name": getattr(settings, "BUSINESS_NAME", "Dom Gordons"),
        "address": getattr(settings, "BUSINESS_ADDRESS", "") or None,
        "phone": getattr(settings, "BUSINESS_PHONE", "") or None,
        "email": getattr(settings, "BUSINESS_EMAIL", "") or None,
        "whatsapp": getattr(settings, "BUSINESS_WHATSAPP", "") or None,
        "info_confirmed": bool(getattr(settings, "BUSINESS_INFO_CONFIRMED", False)),
        "opening_hours": hours,
        "timezone": settings.TIME_ZONE,
        "note": None if getattr(settings, "BUSINESS_INFO_CONFIRMED", False) else (
            "Endereço/canais/expediente ainda não marcados como confirmados; "
            "não apresente como definitivo sem confirmação da barbearia."
        ),
    })


@agent_auth
@require_POST
def available_slots_view(request):
    data, error = _json_body(request)
    if error:
        return error
    try:
        service_ids = _service_ids(data)
        barber_id = _as_int(data.get("barber_id"), "barber_id", required=False, allow_zero=True) or None
        raw_date = data.get("date")
        if not raw_date:
            raise ValueError("Campo obrigatório: date (AAAA-MM-DD).")
        chosen_date = date.fromisoformat(str(raw_date))
    except ValueError as exc:
        return _error("validation_error", str(exc))
    if chosen_date < timezone.localdate():
        return _error("validation_error", "Data no passado não tem horários disponíveis.")
    found = Service.objects.filter(id__in=service_ids, active=True)
    if found.count() != len(service_ids):
        return _error("service_not_found", "Serviço não encontrado ou inativo.", status=404)
    if barber_id and not Barber.objects.filter(id=barber_id, active=True).exists():
        return _error("barber_not_found", "Barbeiro não encontrado ou inativo.", status=404)
    slots = available_slots(chosen_date, service_ids, barber_id)
    return _ok({
        "date": chosen_date.isoformat(),
        "service_ids": service_ids,
        "slots": [
            {
                "barber_id": slot["barber_id"],
                "barber_name": slot["barber_name"],
                "starts_at": slot["starts_at"],
                "ends_at": slot["ends_at"],
                "duration_minutes": slot["duration_minutes"],
                "total_cents": slot["total_cents"],
                "total": _money(slot["total_cents"]),
            }
            for slot in slots
        ],
    })


def _fingerprint(customer_id, service_ids, barber_id, starts_at):
    raw = json.dumps(
        {"customer_id": customer_id, "service_ids": service_ids, "barber_id": barber_id,
         "starts_at": starts_at.isoformat()},
        sort_keys=True,
    )
    return hashlib.sha256(raw.encode()).hexdigest()


@agent_auth
@require_POST
def create_booking(request):
    data, error = _json_body(request)
    if error:
        return error
    try:
        _require_confirmed(data)
        customer = _customer(data)
        service_ids = _service_ids(data)
        barber_id = _as_int(data.get("barber_id"), "barber_id")
        starts_at = _parse_datetime(data.get("starts_at"))
    except PermissionError as exc:
        return _error("confirmation_required", str(exc), status=409)
    except LookupError as exc:
        return _error("customer_not_found", str(exc), status=404)
    except ValueError as exc:
        return _error("validation_error", str(exc))

    idempotency_key = str(data.get("idempotency_key") or "").strip()[:200]
    fingerprint = _fingerprint(customer.id, service_ids, barber_id, starts_at)
    if idempotency_key:
        existing = (
            AgentIdempotencyKey.objects.select_related("appointment", "appointment__barber")
            .prefetch_related("appointment__services")
            .filter(key=idempotency_key)
            .first()
        )
        if existing:
            if existing.customer_id != customer.id or existing.request_fingerprint != fingerprint:
                return _error("idempotency_conflict", "idempotency_key já usada para outro pedido.", status=409)
            return _ok({"appointment": _appointment_payload(existing.appointment), "idempotent_replay": True})

    services_qs = list(Service.objects.filter(id__in=service_ids, active=True))
    if len(services_qs) != len(service_ids):
        return _error("service_not_found", "Serviço não encontrado ou inativo.", status=404)
    # Preserva a ordem pedida.
    by_id = {item.id: item for item in services_qs}
    services_qs = [by_id[item_id] for item_id in service_ids]
    if not Barber.objects.filter(id=barber_id, active=True).exists():
        return _error("barber_not_found", "Barbeiro não encontrado ou inativo.", status=404)

    local_start = timezone.localtime(starts_at)
    slots = available_slots(local_start.date(), service_ids, barber_id)
    if not any(slot["starts_at_dt"] == starts_at for slot in slots):
        return _error(
            "slot_unavailable",
            "Horário não está disponível. Consulte available-slots e ofereça outro horário.",
            status=409,
        )

    try:
        with transaction.atomic():
            barber = Barber.objects.select_for_update().get(id=barber_id, active=True)
            end = starts_at + timedelta(minutes=sum(item.duration_minutes for item in services_qs))
            conflict = Appointment.objects.filter(
                barber=barber, status=Appointment.Status.CONFIRMED,
                starts_at__lt=end, ends_at__gt=starts_at,
            ).exists()
            if conflict:
                return _error("slot_unavailable", "Horário acabou de ser reservado.", status=409)
            appointment = Appointment.objects.create(
                customer=customer, barber=barber, starts_at=starts_at, ends_at=end,
                total_cents=sum(item.price_cents for item in services_qs),
            )
            AppointmentService.objects.bulk_create([
                AppointmentService(
                    appointment=appointment, service=item, service_name=item.name,
                    price_cents=item.price_cents, duration_minutes=item.duration_minutes,
                )
                for item in services_qs
            ])
            if idempotency_key:
                AgentIdempotencyKey.objects.create(
                    key=idempotency_key, customer=customer, appointment=appointment,
                    request_fingerprint=fingerprint,
                )
    except IntegrityError:
        # Corrida de retry com a mesma chave: devolve o já criado, se for o mesmo pedido.
        if idempotency_key:
            existing = AgentIdempotencyKey.objects.select_related("appointment", "appointment__barber").prefetch_related(
                "appointment__services"
            ).filter(key=idempotency_key).first()
            if existing and existing.customer_id == customer.id and existing.request_fingerprint == fingerprint:
                return _ok({"appointment": _appointment_payload(existing.appointment), "idempotent_replay": True})
        return _error("conflict", "Não foi possível concluir por conflito simultâneo. Tente novamente.", status=409)

    appointment = Appointment.objects.select_related("barber").prefetch_related("services").get(id=appointment.id)
    return _ok({"appointment": _appointment_payload(appointment), "idempotent_replay": False}, status=201)


@agent_auth
@require_GET
def my_appointments(request):
    try:
        customer = _customer(request.GET.get("customer_id"))
    except LookupError as exc:
        return _error("customer_not_found", str(exc), status=404)
    except ValueError as exc:
        return _error("validation_error", str(exc))
    items = (
        Appointment.objects.filter(
            customer=customer, status=Appointment.Status.CONFIRMED, starts_at__gt=timezone.now()
        )
        .select_related("barber").prefetch_related("services").order_by("starts_at")
    )
    return _ok({"customer_id": customer.id, "appointments": [_appointment_payload(item) for item in items]})


def _own_appointment(customer, appointment_id):
    return (
        Appointment.objects.select_related("barber").prefetch_related("services")
        .filter(id=appointment_id, customer=customer)
        .first()
    )


@agent_auth
@require_POST
def cancel_booking(request):
    data, error = _json_body(request)
    if error:
        return error
    try:
        _require_confirmed(data)
        customer = _customer(data)
        appointment_id = _as_int(data.get("appointment_id"), "appointment_id")
    except PermissionError as exc:
        return _error("confirmation_required", str(exc), status=409)
    except LookupError as exc:
        return _error("customer_not_found", str(exc), status=404)
    except ValueError as exc:
        return _error("validation_error", str(exc))
    with transaction.atomic():
        appointment = (
            Appointment.objects.select_for_update().select_related("barber").prefetch_related("services")
            .filter(id=appointment_id, customer=customer).first()
        )
        if appointment is None:
            return _error("appointment_not_found", "Agendamento não encontrado para este cliente.", status=404)
        if appointment.status != Appointment.Status.CONFIRMED or appointment.starts_at <= timezone.now():
            return _error("not_cancellable", "Só é possível cancelar agendamento futuro confirmado.", status=409)
        if not has_minimum_lead(appointment.starts_at, getattr(settings, "CANCEL_MIN_LEAD_MINUTES", 0)):
            return _error("lead_time", "Fora da antecedência mínima de cancelamento. Chame atendimento humano.", status=409)
        appointment.status = Appointment.Status.CANCELLED
        appointment.save(update_fields=["status", "updated_at"])
    return _ok({"appointment": _appointment_payload(appointment)})


@agent_auth
@require_POST
def reschedule_booking(request):
    data, error = _json_body(request)
    if error:
        return error
    try:
        _require_confirmed(data)
        customer = _customer(data)
        appointment_id = _as_int(data.get("appointment_id"), "appointment_id")
        starts_at = _parse_datetime(data.get("starts_at"))
    except PermissionError as exc:
        return _error("confirmation_required", str(exc), status=409)
    except LookupError as exc:
        return _error("customer_not_found", str(exc), status=404)
    except ValueError as exc:
        return _error("validation_error", str(exc))

    appointment = _own_appointment(customer, appointment_id)
    if appointment is None:
        return _error("appointment_not_found", "Agendamento não encontrado para este cliente.", status=404)
    if appointment.status != Appointment.Status.CONFIRMED or appointment.starts_at <= timezone.now():
        return _error("not_reschedulable", "Só é possível remarcar agendamento futuro confirmado.", status=409)
    if not has_minimum_lead(appointment.starts_at, getattr(settings, "RESCHEDULE_MIN_LEAD_MINUTES", 0)):
        return _error("lead_time", "Fora da antecedência mínima de remarcação. Chame atendimento humano.", status=409)
    service_ids = [item.service_id for item in appointment.services.all() if item.service_id]
    if not service_ids or len(service_ids) != appointment.services.count():
        return _error("service_unavailable", "Serviço do agendamento não está mais no catálogo.", status=409)

    local_start = timezone.localtime(starts_at)
    slots = available_slots(
        local_start.date(), service_ids, appointment.barber_id, exclude_appointment_id=appointment.id
    )
    matching = next((slot for slot in slots if slot["starts_at_dt"] == starts_at), None)
    if not matching:
        return _error("slot_unavailable", "Novo horário não está disponível. Consulte available-slots.", status=409)

    with transaction.atomic():
        barber = Barber.objects.select_for_update().get(id=appointment.barber_id, active=True)
        locked = (
            Appointment.objects.select_for_update().select_related("barber").prefetch_related("services")
            .filter(id=appointment_id, customer=customer).first()
        )
        if locked is None:
            return _error("appointment_not_found", "Agendamento não encontrado para este cliente.", status=404)
        if locked.status != Appointment.Status.CONFIRMED or locked.starts_at <= timezone.now():
            return _error("not_reschedulable", "Agendamento não pode mais ser remarcado.", status=409)
        end = starts_at + timedelta(minutes=matching["duration_minutes"])
        conflict = Appointment.objects.filter(
            barber=barber, status=Appointment.Status.CONFIRMED,
            starts_at__lt=end, ends_at__gt=starts_at,
        ).exclude(id=locked.id).exists()
        if conflict:
            return _error("slot_unavailable", "Horário acabou de ser reservado.", status=409)
        locked.starts_at = starts_at
        locked.ends_at = end
        locked.save(update_fields=["starts_at", "ends_at", "updated_at"])
        appointment = locked
    return _ok({"appointment": _appointment_payload(appointment)})


@agent_auth
@require_POST
def human_handoff(request):
    data, error = _json_body(request)
    if error:
        return error
    reason = str(data.get("reason") or "").strip()[:120]
    summary = str(data.get("summary") or "").strip()[:2000]
    conversation_id = str(data.get("conversation_id") or "").strip()[:120]
    priority = str(data.get("priority") or "normal").strip().lower()
    if priority not in AgentHandoff.Priority.values:
        priority = AgentHandoff.Priority.NORMAL
    if not reason:
        return _error("validation_error", "Campo obrigatório: reason.")
    if not summary:
        summary = reason
    customer = None
    if data.get("customer_id") not in (None, "", 0, "0"):
        try:
            customer = _customer(data)
        except LookupError:
            customer = None  # handoff não deve falhar por cliente ainda não identificado
        except ValueError:
            return _error("validation_error", "Campo inválido: customer_id.")
    handoff = AgentHandoff.objects.create(
        conversation_id=conversation_id, customer=customer, reason=reason,
        summary=summary, priority=priority,
    )
    return _ok({
        "handoff": {
            "id": handoff.id,
            "conversation_id": handoff.conversation_id,
            "customer_id": handoff.customer_id,
            "reason": handoff.reason,
            "priority": handoff.priority,
            "status": handoff.status,
            "created_at": timezone.localtime(handoff.created_at).isoformat(),
        }
    }, status=201)
