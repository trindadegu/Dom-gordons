from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from apps.catalog.models import Barber, BarberTimeOff, WorkingHours
from .models import Appointment

SAO_PAULO = ZoneInfo("America/Sao_Paulo")


@dataclass(frozen=True)
class WorkingWindow:
    opens_at: time
    closes_at: time
    break_start: time | None = None
    break_end: time | None = None


def overlaps(start_a: datetime, end_a: datetime, start_b: datetime, end_b: datetime) -> bool:
    return start_a < end_b and start_b < end_a


def slot_is_available(day: date, starts_at: time, duration_minutes: int,
                      window: WorkingWindow, booked: list[tuple[datetime, datetime]],
                      absences: list[tuple[datetime, datetime]] | None = None) -> bool:
    if duration_minutes <= 0 or starts_at < window.opens_at:
        return False
    start = datetime.combine(day, starts_at, tzinfo=SAO_PAULO)
    end = start + timedelta(minutes=duration_minutes)
    close = datetime.combine(day, window.closes_at, tzinfo=SAO_PAULO)
    if end > close:
        return False
    if window.break_start and window.break_end:
        pause_start = datetime.combine(day, window.break_start, tzinfo=SAO_PAULO)
        pause_end = datetime.combine(day, window.break_end, tzinfo=SAO_PAULO)
        if overlaps(start, end, pause_start, pause_end):
            return False
    for blocked_start, blocked_end in [*(booked or []), *(absences or [])]:
        if overlaps(start, end, blocked_start, blocked_end):
            return False
    return True


def _as_local(day: date, value: time) -> datetime:
    return datetime.combine(day, value, tzinfo=SAO_PAULO)


def available_slots(day: date, service_ids: list[int], barber_id: int | None = None,
                    now: datetime | None = None, step_minutes: int = 20,
                    exclude_appointment_id: int | None = None) -> list[dict]:
    """Consulta catálogo, expediente, folgas e reservas; nunca cria horários fictícios."""
    services = list(__import__("apps.catalog.models", fromlist=["Service"]).Service.objects.filter(
        id__in=service_ids, active=True
    ))
    if len(services) != len(set(service_ids)) or not services:
        return []
    duration = sum(item.duration_minutes for item in services)
    barbers = Barber.objects.filter(active=True, services__in=services).distinct()
    if barber_id:
        barbers = barbers.filter(id=barber_id)
    result = []
    now = now or timezone.now()
    earliest = now + timedelta(minutes=getattr(settings, "BOOKING_MIN_LEAD_MINUTES", 0))
    for barber in barbers:
        if not all(barber.services.filter(id=service.id).exists() for service in services):
            continue
        hours = WorkingHours.objects.filter(barber=barber, weekday=day.weekday(), is_open=True).first()
        if not hours:
            continue
        window = WorkingWindow(hours.opens_at, hours.closes_at, hours.break_start, hours.break_end)
        start = _as_local(day, hours.opens_at)
        close = _as_local(day, hours.closes_at)
        booked_qs = Appointment.objects.filter(
            barber=barber, status__in=[Appointment.Status.CONFIRMED],
            starts_at__lt=close, ends_at__gt=start,
        )
        if exclude_appointment_id:
            booked_qs = booked_qs.exclude(id=exclude_appointment_id)
        booked = list(booked_qs.values_list("starts_at", "ends_at"))
        absences = list(BarberTimeOff.objects.filter(
            barber=barber, starts_at__lt=close, ends_at__gt=start,
        ).values_list("starts_at", "ends_at"))
        cursor = start
        while cursor + timedelta(minutes=duration) <= close:
            if cursor > now and cursor >= earliest and slot_is_available(day, cursor.timetz().replace(tzinfo=None), duration, window, booked, absences):
                result.append({
                    "barber_id": barber.id,
                    "barber_name": barber.name,
                    "starts_at": cursor.isoformat(),
                    "ends_at": (cursor + timedelta(minutes=duration)).isoformat(),
                    "starts_at_dt": cursor,
                    "ends_at_dt": cursor + timedelta(minutes=duration),
                    "duration_minutes": duration,
                    "total_cents": sum(item.price_cents for item in services),
                })
            cursor += timedelta(minutes=step_minutes)
    return sorted(result, key=lambda slot: (slot["starts_at_dt"], slot["barber_name"]))


def check_slot(day: date, starts_at: time, duration_minutes: int, barber,
               now: datetime | None = None,
               exclude_appointment_id: int | None = None) -> dict:
    """Verifica um horário exato no banco e explica por que está livre/ocupado.

    Diferente de ``available_slots`` (grade de sugestões), aceita qualquer
    minuto, ex.: 09:40 ou 09:45, e consulta agendamentos confirmados,
    folgas/bloqueios, pausa e expediente reais daquele barbeiro.
    """
    start = _as_local(day, starts_at)
    end = start + timedelta(minutes=duration_minutes)
    result = {"available": False, "reason": "unavailable", "starts_at_dt": start,
              "ends_at_dt": end, "barber_id": barber.id, "barber_name": barber.name,
              "duration_minutes": duration_minutes}
    now = now or timezone.now()
    if start <= now:
        result["reason"] = "past"
        return result
    if start < now + timedelta(minutes=getattr(settings, "BOOKING_MIN_LEAD_MINUTES", 0)):
        result["reason"] = "lead_time"
        return result
    hours = WorkingHours.objects.filter(barber=barber, weekday=day.weekday(), is_open=True).first()
    if not hours:
        result["reason"] = "closed"
        return result
    if starts_at < hours.opens_at or end > _as_local(day, hours.closes_at):
        result["reason"] = "outside_hours"
        return result
    if hours.break_start and hours.break_end and overlaps(
        start, end, _as_local(day, hours.break_start), _as_local(day, hours.break_end)
    ):
        result["reason"] = "break"
        return result
    if BarberTimeOff.objects.filter(
        barber=barber, starts_at__lt=end, ends_at__gt=start
    ).exists():
        result["reason"] = "time_off"
        return result
    booked_qs = Appointment.objects.filter(
        barber=barber, status=Appointment.Status.CONFIRMED,
        starts_at__lt=end, ends_at__gt=start,
    )
    if exclude_appointment_id:
        booked_qs = booked_qs.exclude(id=exclude_appointment_id)
    if booked_qs.exists():
        result["reason"] = "occupied"
        return result
    result.update({"available": True, "reason": "available",
                   "starts_at": start.isoformat(), "ends_at": end.isoformat()})
    return result


def lead_time_label(minutes: int) -> str:
    if minutes <= 0:
        return "sem antecedência mínima"
    if minutes % 1440 == 0:
        days = minutes // 1440
        return f"{days} dia" + ("s" if days != 1 else "")
    if minutes % 60 == 0:
        hours = minutes // 60
        return f"{hours} hora" + ("s" if hours != 1 else "")
    return f"{minutes} minutos"


def has_minimum_lead(starts_at: datetime, minutes: int, now: datetime | None = None) -> bool:
    """Exatamente no limite é permitido; um instante antes, não."""
    return starts_at - (now or timezone.now()) >= timedelta(minutes=max(0, minutes))
