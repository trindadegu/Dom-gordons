"""Assistente conversacional da Dom Gordons.

O Django é a fonte de verdade. Pedidos determinísticos (data, serviço,
disponibilidade, agendar, cancelar e remarcar) são resolvidos aqui com dados
atuais do banco, mesmo quando o n8n está configurado. O n8n é opcional e só
recebe dúvidas gerais; assim uma resposta do modelo nunca inventa mês, preço
ou disponibilidade. Sem n8n, o fallback local continua completo.
"""

import calendar
import json
import re
import unicodedata
import urllib.error
import urllib.request
import uuid
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.catalog.models import Barber, Service, WorkingHours
from apps.scheduling.models import Appointment, AppointmentService
from apps.scheduling.services import available_slots, check_slot, has_minimum_lead, lead_time_label
from apps.scheduling.whatsapp import barber_whatsapp_url

SAO_PAULO = ZoneInfo("America/Sao_Paulo")
WEEKDAYS = ["segunda-feira", "terça-feira", "quarta-feira", "quinta-feira",
            "sexta-feira", "sábado", "domingo"]
MONTHS = {
    "janeiro": 1, "fevereiro": 2, "marco": 3, "abril": 4, "maio": 5,
    "junho": 6, "julho": 7, "agosto": 8, "setembro": 9, "outubro": 10,
    "novembro": 11, "dezembro": 12,
}
WEEKDAY_WORDS = {
    "segunda": 0, "terca": 1, "quarta": 2, "quinta": 3, "sexta": 4,
    "sabado": 5, "domingo": 6,
}
YES_WORDS = {"sim", "confirmo", "confirmar", "pode", "pode marcar", "marca",
             "agendar", "isso", "perfeito", "fechado", "ok", "quero"}
NO_WORDS = {"nao", "cancela isso", "deixa", "deixa pra la", "agora nao"}


def _norm(text):
    text = unicodedata.normalize("NFKD", (text or "").lower())
    return "".join(ch for ch in text if not unicodedata.combining(ch))


def _money(cents):
    return f"R$ {cents / 100:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _local_now(now=None):
    now = now or timezone.now()
    if timezone.is_naive(now):
        now = timezone.make_aware(now, SAO_PAULO)
    return timezone.localtime(now, SAO_PAULO)


def _next_month(year, month):
    return (year + 1, 1) if month == 12 else (year, month + 1)


def _safe_date(year, month, day):
    if day < 1 or day > calendar.monthrange(year, month)[1]:
        return None
    return date(year, month, day)


def parse_time_pt(message):
    """Extrai 9:40, 9h40, 9h, às 9 e períodos do dia."""
    text = _norm(message)
    match = re.search(r"\b([01]?\d|2[0-3])[:h]([0-5]\d)\b", text)
    if not match:
        match = re.search(r"\b([01]?\d|2[0-3])h\b", text)
        if match:
            hour, minute = int(match.group(1)), 0
        else:
            match = re.search(r"\b(?:as|a|para|pras|para as)\s+([01]?\d|2[0-3])(?:\s*(?:horas|hrs))?\b", text)
            if not match:
                return None
            hour, minute = int(match.group(1)), 0
    else:
        hour, minute = int(match.group(1)), int(match.group(2))
    if hour < 12 and re.search(r"\b(tarde|noite)\b", text):
        hour += 12
    if hour == 12 and "meia noite" in text:
        hour = 0
    return time(hour, minute)


def parse_date_pt(message, now=None, requested_time=None):
    """Interpreta datas pt-BR sempre a partir da data atual em São Paulo.

    ``dia 23`` significa o próximo dia 23: neste mês se ainda não passou;
    se já passou, no mês seguinte. Nunca usa um mês lembrado pelo modelo.
    """
    current = _local_now(now)
    today = current.date()
    text = _norm(message)

    if "depois de amanha" in text:
        return today + timedelta(days=2)
    if "amanha" in text:
        return today + timedelta(days=1)
    if re.search(r"\bhoje\b", text):
        return today

    match = re.search(r"\b(\d{1,2})[/-](\d{1,2})(?:[/-](\d{2,4}))?\b", text)
    if match:
        day, month = int(match.group(1)), int(match.group(2))
        year = int(match.group(3)) if match.group(3) else today.year
        if year < 100:
            year += 2000
        parsed = _safe_date(year, month, day)
        if parsed and not match.group(3) and parsed < today:
            parsed = _safe_date(year + 1, month, day)
        return parsed

    month_names = "|".join(MONTHS)
    match = re.search(rf"\b(?:dia\s*)?(\d{{1,2}})\s+de\s+({month_names})(?:\s+de\s+(\d{{4}}))?\b", text)
    if match:
        day, month = int(match.group(1)), MONTHS[match.group(2)]
        year = int(match.group(3)) if match.group(3) else today.year
        parsed = _safe_date(year, month, day)
        if parsed and not match.group(3) and parsed < today:
            parsed = _safe_date(year + 1, month, day)
        return parsed

    match = re.search(r"\b(?:dia|dai|dya|dja|di)\s*(\d{1,2})\b", text) or re.search(r"\b(?:no|pro|para o)\s+(\d{1,2})\b(?!\s*[:h])", text)
    if match:
        day = int(match.group(1))
        year, month = today.year, today.month
        parsed = _safe_date(year, month, day)
        passed = parsed is None or parsed < today
        if parsed == today and requested_time and requested_time <= current.time().replace(second=0, microsecond=0):
            passed = True
        if passed:
            year, month = _next_month(year, month)
            parsed = _safe_date(year, month, day)
        return parsed

    for word, weekday in WEEKDAY_WORDS.items():
        if re.search(rf"\b{word}(?:-feira)?\b", text):
            delta = (weekday - today.weekday()) % 7
            if delta == 0 and re.search(r"\b(proxima|que vem|semana que vem)\b", text):
                delta = 7
            return today + timedelta(days=delta)
    return None


def _service_aliases(service):
    name = _norm(service.name)
    words = [w for w in re.findall(r"[a-z0-9]+", name) if len(w) >= 3 and w not in {"com", "para"}]
    aliases = {name}
    # Palavras que identificam o serviço sem confundir combos longos.
    aliases.update(words)
    if "sobrancelha" in name:
        aliases.add("sobrancelha")
    if "hidratacao" in name:
        aliases.add("hidratacao")
    return aliases


def mentioned_services(message, services):
    """Reconhece serviço único, combo cadastrado e combinações com +/mais/e."""
    text = _norm(message)
    found, occupied = [], []

    def overlaps(span):
        return any(span[0] < end and start < span[1] for start, end in occupied)

    # Nomes completos primeiro: "Corte & Sobrancelha" vence "Corte".
    for service in sorted(services, key=lambda item: -len(item.name)):
        name = _norm(service.name)
        for match in re.finditer(rf"\b{re.escape(name)}\b", text):
            if not overlaps(match.span()):
                found.append((match.start(), service))
                occupied.append(match.span())
                break

    # Depois palavras-chave, preferindo o serviço-base mais curto.
    keyword_candidates = []
    for service in services:
        for alias in _service_aliases(service):
            if " " in alias or len(alias) < 4:
                continue
            for match in re.finditer(rf"\b{re.escape(alias)}\b", text):
                if not overlaps(match.span()):
                    keyword_candidates.append((match.start(), len(service.name), service, match.span()))
    used_spans = list(occupied)
    for start, _length, service, span in sorted(keyword_candidates, key=lambda item: (item[0], item[1])):
        if any(span[0] < end and start < span[1] for start, end in used_spans):
            continue
        if service.id not in {item.id for _pos, item in found}:
            found.append((start, service))
            used_spans.append(span)

    selected = [service for _pos, service in sorted(found)]
    # "corte mais sobrancelha" casa a palavra corte e o combo cadastrado;
    # o combo já inclui o corte, então não cobra os dois.
    combo_parts_all = set()
    for item in selected:
        parts = {part.strip() for part in re.split(r"[&,]", _norm(item.name)) if part.strip()}
        if len(parts) >= 2:
            combo_parts_all.update(parts)
    if combo_parts_all:
        selected = [item for item in selected if _norm(item.name) not in combo_parts_all]
    # Se existe combo exato para dois serviços-base, usa o combo/preço dele.
    if len(selected) >= 2:
        names = {_norm(item.name) for item in selected}
        for combo in services:
            combo_parts = {part.strip() for part in re.split(r"[&,]", _norm(combo.name)) if part.strip()}
            if combo_parts and combo_parts.issubset(names) and len(combo_parts) >= 2:
                remaining = [item for item in selected if _norm(item.name) not in combo_parts]
                selected = [combo, *remaining]
                break
    return selected


def _mentioned_barber(message, barbers):
    text = _norm(message)
    for barber in sorted(barbers, key=lambda item: -len(item.name)):
        if re.search(rf"\b{re.escape(_norm(barber.name))}\b", text):
            return barber
    return None


ANY_BARBER_WORDS = ("qualquer um", "qualquer barbeiro", "qualquer profissional",
                    "tanto faz", "sem preferencia", "qualquer dos dois", "qualquer")


def _wants_any_barber(message):
    text = _norm(message)
    return any(word in text for word in ANY_BARBER_WORDS)


def _barber_question(barbers):
    names = " ou ".join(item.name for item in barbers)
    return f"Você prefere com {names}, ou qualquer um dos dois serve?"


REASON_LABELS = {
    "occupied": "já existe agendamento confirmado nesse horário",
    "time_off": "o barbeiro está com esse horário bloqueado/folga",
    "break": "é o horário de pausa",
    "outside_hours": "está fora do expediente",
    "closed": "a barbearia não abre nesse dia",
    "past": "esse horário já passou",
    "lead_time": "está muito em cima da hora para reservar",
}


def _date_label(day):
    return f"{WEEKDAYS[day.weekday()]}, {day:%d/%m/%Y}"


def _services_label(services):
    return " + ".join(item.name for item in services)


def _totals(services):
    return sum(item.price_cents for item in services), sum(item.duration_minutes for item in services)


def _slot_label(slot):
    return f"{slot['starts_at'][11:16]} com {slot['barber_name']}"


def _nearest_slots(slots, requested_time, limit=4):
    if not requested_time:
        return slots[:limit]
    target = requested_time.hour * 60 + requested_time.minute
    return sorted(
        slots,
        key=lambda slot: abs((slot["starts_at_dt"].hour * 60 + slot["starts_at_dt"].minute) - target),
    )[:limit]


def _state(request):
    if request is None:
        return {}
    return dict(request.session.get("chat_booking_state") or {})


def _save_state(request, state):
    if request is not None:
        request.session["chat_booking_state"] = state
        request.session.modified = True


def _clear_pending(state):
    for key in ("pending_action", "appointment_id", "starts_at"):
        state.pop(key, None)
    return state


def _is_yes(text):
    clean = re.sub(r"[^a-z ]", "", _norm(text)).strip()
    return clean in YES_WORDS or clean.startswith(("sim ", "confirmo", "pode marcar"))


def _is_no(text):
    clean = re.sub(r"[^a-z ]", "", _norm(text)).strip()
    return clean in NO_WORDS


def _future_appointments(request):
    if request is None or not request.user.is_authenticated:
        return []
    return list(
        Appointment.objects.filter(
            customer=request.user, status=Appointment.Status.CONFIRMED,
            starts_at__gt=timezone.now(),
        ).select_related("barber").prefetch_related("services").order_by("starts_at")
    )


def _appointment_label(appointment):
    local = timezone.localtime(appointment.starts_at, SAO_PAULO)
    return (f"{appointment.service_names} em {_date_label(local.date())} às {local:%H:%M} "
            f"com {appointment.barber.name} ({_money(appointment.total_cents)})")


def _create_booking(request, state, services, slot):
    start = slot["starts_at_dt"]
    with transaction.atomic():
        barber = Barber.objects.select_for_update().get(id=slot["barber_id"], active=True)
        end = start + timedelta(minutes=sum(item.duration_minutes for item in services))
        conflict = Appointment.objects.filter(
            barber=barber, status=Appointment.Status.CONFIRMED,
            starts_at__lt=end, ends_at__gt=start,
        ).exists()
        if conflict:
            return None
        appointment = Appointment.objects.create(
            customer=request.user, barber=barber, starts_at=start, ends_at=end,
            total_cents=sum(item.price_cents for item in services),
        )
        AppointmentService.objects.bulk_create([
            AppointmentService(
                appointment=appointment, service=item, service_name=item.name,
                price_cents=item.price_cents, duration_minutes=item.duration_minutes,
            ) for item in services
        ])
    return appointment


def _confirm_pending(request, state, services_by_id):
    action = state.get("pending_action")
    if action == "book":
        services = [services_by_id[item] for item in state.get("service_ids", []) if item in services_by_id]
        starts_at = state.get("starts_at")
        barber_id = state.get("barber_id")
        if not services or not starts_at or not barber_id:
            return "Perdi os dados dessa reserva. Me fala serviço, dia e horário de novo que eu confiro na hora."
        if request is None or not request.user.is_authenticated:
            start = datetime.fromisoformat(starts_at)
            if request is not None:
                request.session["booking_draft"] = {
                    "service_ids": [item.id for item in services],
                    "barber_id": barber_id,
                    "starts_at": starts_at,
                }
            return (
                f"Deixei separado {_services_label(services)} em {_date_label(start.date())} às {start:%H:%M}. "
                "Para finalizar preciso que você entre ou crie sua conta e confirme em Agendar; "
                "não vou pedir senha nem inventar cadastro por aqui. Se preferir, me passa seu nome e telefone "
                "para atendimento humano, mas a reserva só fecha com login/confirmação."
            )
        start = datetime.fromisoformat(starts_at)
        barber_obj = Barber.objects.filter(id=barber_id, active=True).first()
        slot = check_slot(start.date(), start.timetz().replace(tzinfo=None),
                          sum(item.duration_minutes for item in services), barber_obj,
                          now=timezone.now()) if barber_obj else None
        if not slot or not slot["available"]:
            _clear_pending(state)
            _save_state(request, state)
            return "Esse horário acabou de sair da agenda. Quer que eu mostre os horários livres mais próximos?"
        appointment = _create_booking(request, state, services, slot)
        _clear_pending(state)
        _save_state(request, state)
        if not appointment:
            return "Esse horário acabou de ser reservado. Quer os horários livres mais próximos?"
        return f"Agendamento confirmado: {_appointment_label(appointment)}. Te esperamos!"

    if action in {"cancel", "reschedule"}:
        if request is None or not request.user.is_authenticated:
            return "Para cancelar ou remarcar preciso que você esteja logado, assim mexo só nos seus agendamentos."
        appointment = next(
            (item for item in _future_appointments(request) if item.id == state.get("appointment_id")), None
        )
        if not appointment:
            _clear_pending(state)
            _save_state(request, state)
            return "Não encontrei esse agendamento futuro na sua conta."
        if action == "cancel":
            lead = getattr(settings, "CANCEL_MIN_LEAD_MINUTES", 0)
            if not has_minimum_lead(appointment.starts_at, lead):
                return f"Esse cancelamento precisa de {lead_time_label(lead)} de antecedência. Fala com a equipe para ajudar."
            appointment.status = Appointment.Status.CANCELLED
            appointment.save(update_fields=["status", "updated_at"])
            _clear_pending(state)
            _save_state(request, state)
            return f"Cancelado: {_appointment_label(appointment)}. O horário foi liberado."
        starts_at = state.get("starts_at")
        if not starts_at:
            return "Me fala o novo dia e horário para remarcar."
        start = datetime.fromisoformat(starts_at)
        slot = check_slot(start.date(), start.timetz().replace(tzinfo=None),
                          appointment.duration_minutes, appointment.barber,
                          exclude_appointment_id=appointment.id)
        if not slot["available"]:
            return "Esse novo horário não está livre. Quer que eu mostre os mais próximos?"
        appointment.starts_at = start
        appointment.ends_at = start + timedelta(minutes=slot["duration_minutes"])
        appointment.save(update_fields=["starts_at", "ends_at", "updated_at"])
        _clear_pending(state)
        _save_state(request, state)
        return f"Remarcado: {_appointment_label(appointment)}."
    return None


def local_reply(message, request=None, now=None):
    current = _local_now(now)
    services = list(Service.objects.filter(active=True).order_by("category", "price_cents", "name"))
    barbers = list(Barber.objects.filter(active=True).order_by("name"))
    services_by_id = {item.id: item for item in services}
    state = _state(request)
    text = _norm(message)

    if _is_no(message) and state.get("pending_action"):
        _clear_pending(state)
        _save_state(request, state)
        return "Beleza, não confirmei nada. Quer outro serviço, dia ou horário?"
    if _is_yes(message) and state.get("pending_action"):
        return _confirm_pending(request, state, services_by_id)

    # Contexto persistente: cada mensagem pode trocar só um pedaço
    # (serviço, barbeiro, dia ou horário) sem perder o resto.
    new_selected = mentioned_services(message, services)
    new_barber = _mentioned_barber(message, barbers)
    wants_any = _wants_any_barber(message)
    new_time = parse_time_pt(message)
    new_day = parse_date_pt(message, now=current, requested_time=new_time)
    changed = False

    if new_selected and [item.id for item in new_selected] != state.get("service_ids"):
        state["service_ids"] = [item.id for item in new_selected]
        changed = True
    selected = [services_by_id[item] for item in state.get("service_ids", []) if item in services_by_id]

    if wants_any:
        if state.get("barber_id") or not state.get("barber_any"):
            changed = True
        state.pop("barber_id", None)
        state["barber_any"] = True
        barber = None
    elif new_barber:
        if state.get("barber_id") != new_barber.id:
            changed = True
        state["barber_id"] = new_barber.id
        state["barber_any"] = False
        barber = new_barber
    elif state.get("barber_id"):
        barber = next((item for item in barbers if item.id == state["barber_id"]), None)
    else:
        barber = None

    if new_time and state.get("time") != new_time.strftime("%H:%M"):
        state["time"] = new_time.strftime("%H:%M")
        changed = True
    requested_time = time.fromisoformat(state["time"]) if state.get("time") else None

    if new_day and state.get("date") != new_day.isoformat():
        state["date"] = new_day.isoformat()
        changed = True
    day = date.fromisoformat(state["date"]) if state.get("date") else None

    # Mudou serviço/barbeiro/dia/horário: a confirmação pendente antiga
    # (ex.: Claudinho dia 23) não vale mais para a nova escolha.
    if changed and state.get("pending_action") == "book":
        _clear_pending(state)
    _save_state(request, state)
    context_update = bool(new_selected or new_barber or wants_any or new_day or new_time)

    wants_book = any(word in text for word in (
        "marcar", "marca", "agendar", "agenda", "reservar", "reserva", "quero um horario",
    ))
    wants_availability = any(word in text for word in (
        "horario", "horarios", "livre", "livres", "disponivel", "disponiveis", "vaga", "tem horario",
    )) or (bool(day and requested_time) and not wants_book) or (
        context_update and bool(selected) and bool(day or requested_time or barber or wants_any)
        and not any(word in text for word in ("quanto", "preco", "custa", "valor"))
    )
    wants_cancel = any(word in text for word in ("cancelar", "cancela", "desmarcar"))
    wants_reschedule = any(word in text for word in ("remarcar", "remarca", "trocar meu horario", "mudar meu horario"))

    if wants_cancel or wants_reschedule:
        if request is None or not request.user.is_authenticated:
            return ("Consigo cancelar/remarcar por aqui depois do login, para mexer só nos seus agendamentos. "
                    "Entre na conta e me fala, por exemplo: “cancelar meu corte do dia 23”.")
        appointments = _future_appointments(request)
        if not appointments:
            return "Não encontrei agendamento futuro confirmado na sua conta."
        # Data citada escolhe o agendamento; sem data, se houver um só usa ele.
        candidates = appointments
        if new_day:
            candidates = [item for item in appointments if timezone.localdate(item.starts_at, SAO_PAULO) == new_day] or appointments
        if len(candidates) > 1 and not new_day:
            lines = "\n".join(f"• {_appointment_label(item)}" for item in candidates[:5])
            return f"Qual você quer {'cancelar' if wants_cancel else 'remarcar'}?\n{lines}\nMe fala o dia dele."
        appointment = candidates[0]
        if wants_cancel:
            state.update({"pending_action": "cancel", "appointment_id": appointment.id})
            _save_state(request, state)
            return f"Confirma cancelar {_appointment_label(appointment)}? Responde “sim” que eu cancelo."
        if not new_day or not new_time:
            state.update({"pending_action": "reschedule", "appointment_id": appointment.id})
            _save_state(request, state)
            return f"Para remarcar {_appointment_label(appointment)}, me fala o novo dia e horário. Ex.: “dia 23 às 9:40”."
        service_ids = [item.service_id for item in appointment.services.all() if item.service_id]
        slots = available_slots(new_day, service_ids, appointment.barber_id, exclude_appointment_id=appointment.id)
        exact = [slot for slot in slots if slot["starts_at_dt"].time().replace(second=0) == new_time]
        if not exact:
            near = _nearest_slots(slots, new_time)
            options = ", ".join(_slot_label(slot) for slot in near) or "nenhum horário livre nesse dia"
            return f"Às {new_time:%H:%M} em {_date_label(new_day)} não está livre para remarcar. Mais próximos: {options}."
        state.update({
            "pending_action": "reschedule", "appointment_id": appointment.id,
            "starts_at": exact[0]["starts_at_dt"].isoformat(),
        })
        _save_state(request, state)
        return (f"Confirma remarcar {_appointment_label(appointment)} para {_date_label(new_day)} "
                f"às {new_time:%H:%M}? Responde “sim”.")

    if wants_book or wants_availability:
        eligible = [item for item in barbers
                    if all(item.services.filter(id=svc.id).exists() for svc in selected)] if selected else barbers
        preference_known = bool(barber) or bool(state.get("barber_any")) or len(eligible) <= 1
        if not selected:
            when = f" em {_date_label(day)}" if day else ""
            hour = f" às {requested_time:%H:%M}" if requested_time else ""
            ask_barber = "" if preference_known else f" {_barber_question(barbers)}"
            ask_when = "" if day and requested_time else " E qual dia e horário você prefere?"
            return (f"Consigo conferir{when}{hour}.{ask_barber} "
                    f"Qual serviço você quer? Ex.: corte, barba, corte + sobrancelha.{ask_when}")
        total, duration = _totals(selected)
        if barber and barber not in eligible:
            return (f"{barber.name} não faz {_services_label(selected)} no cadastro atual. "
                    f"Quem faz: {', '.join(item.name for item in eligible) or 'ninguém cadastrado'}. Quer com outro barbeiro?")
        if not day:
            ask_barber = "" if preference_known else f" {_barber_question(eligible)}"
            return (f"{_services_label(selected)}: {_money(total)}, {duration} min.{ask_barber} "
                    "Para qual dia e horário? Pode falar “hoje”, “amanhã”, “quarta” ou “dia 23 às 9:40”.")
        header = f"{_services_label(selected)} em {_date_label(day)} — {_money(total)}, {duration} min"
        slots = available_slots(day, [item.id for item in selected], barber.id if barber else None, now=current)
        if requested_time:
            candidates = [barber] if barber else eligible
            checks = [check_slot(day, requested_time, duration, item, now=current) for item in candidates]
            free = [item for item in checks if item["available"]]
            if free:
                slot = free[0]
                state.update({
                    "pending_action": "book", "service_ids": [item.id for item in selected],
                    "barber_id": slot["barber_id"], "starts_at": slot["starts_at_dt"].isoformat(),
                    "date": day.isoformat(), "time": requested_time.strftime("%H:%M"),
                })
                _save_state(request, state)
                names = " e ".join(item["barber_name"] for item in free)
                if not preference_known:
                    return (f"Tem sim: {header}, às {requested_time:%H:%M} com {names}. "
                            f"{_barber_question(eligible)} Se tanto faz, responde “sim” que eu marco com {slot['barber_name']}.")
                return (f"Tem sim: {header}, às {requested_time:%H:%M} com {slot['barber_name']}. "
                        "Confirma que eu marco? Responde “sim”.")
            # Ocupado/indisponível de verdade no banco: explica e sugere próximos.
            near = _nearest_slots(slots, requested_time)
            if barber:
                reason = REASON_LABELS.get(checks[0]["reason"], "não está livre")
                options = ", ".join(_slot_label(item) for item in near)
                if not options:
                    upcoming = []
                    for offset in range(1, 8):
                        future_day = day + timedelta(days=offset)
                        future = available_slots(future_day, [item.id for item in selected], barber.id, now=current)
                        if future:
                            upcoming = [f"{future_day:%d/%m} às {item['starts_at'][11:16]}" for item in future[:3]]
                            break
                    options = ", ".join(upcoming) or "nenhum nos próximos 7 dias"
                    return (f"Às {requested_time:%H:%M} em {_date_label(day)} com {barber.name} está ocupado/indisponível: {reason}. "
                            f"Não há outro horário livre com {barber.name} nesse dia. Próximos com ele: {options}.")
                return (f"Às {requested_time:%H:%M} em {_date_label(day)} com {barber.name} está ocupado: {reason}. "
                        f"Horários livres mais próximos com {barber.name}: {options}. Qual serve?")
            reasons = "; ".join(
                f"{item['barber_name']}: {REASON_LABELS.get(item['reason'], 'indisponível')}" for item in checks
            )
            options = ", ".join(_slot_label(item) for item in near) or "nenhum horário livre nesse dia"
            return (f"{header}: às {requested_time:%H:%M} não está livre ({reasons}). "
                    f"Horários próximos: {options}. Qual serve?")
        if not slots:
            who = f" com {barber.name}" if barber else ""
            return f"{header}: não há horários livres{who} nesse dia. Quer tentar outro dia?"
        seen, options = set(), []
        for slot in slots:
            label = _slot_label(slot)
            if slot["starts_at"][11:16] not in seen:
                seen.add(slot["starts_at"][11:16])
                options.append(label)
            if len(options) >= 8:
                break
        ask_barber = "" if preference_known else f" {_barber_question(eligible)}"
        return (f"{header}. Horários livres: {', '.join(options)}.{ask_barber} "
                "Me fala o horário que eu deixo pronto para confirmar.")

    if selected and any(word in text for word in ("quanto", "preco", "custa", "valor", "duracao", "demora")):
        total, duration = _totals(selected)
        detail = " + ".join(f"{item.name} {_money(item.price_cents)}" for item in selected)
        return f"{detail}. Total: {_money(total)}, duração de {duration} minutos. Quer ver horários?"

    if any(word in text for word in ("servico", "preco", "quanto", "custa", "valor", "cardapio", "menu")):
        if not services:
            return "Ainda não há serviços ativos cadastrados."
        lines = [f"• {item.name}: {_money(item.price_cents)} ({item.duration_minutes} min)" for item in services[:17]]
        return "Serviços e preços atuais:\n" + "\n".join(lines) + "\nPosso combinar, ex.: “corte + sobrancelha dia 23 às 9:40”."

    if any(word in text for word in ("barbeiro", "profissional", "quem atende")):
        if not barbers:
            return "Ainda não há profissionais ativos cadastrados."
        return "Profissionais: " + ", ".join(item.name for item in barbers) + ". Quer horário com algum deles?"

    if any(word in text for word in ("meus agendamentos", "meu agendamento", "minha reserva")):
        if request is None or not request.user.is_authenticated:
            return "Entre na conta que eu listo seus próximos agendamentos por aqui."
        appointments = _future_appointments(request)
        if not appointments:
            return "Você não tem agendamento futuro confirmado."
        return "Seus próximos agendamentos:\n" + "\n".join(f"• {_appointment_label(item)}" for item in appointments[:5])

    if any(word in text for word in ("whatsapp", "telefone", "contato", "falar")):
        for item in barbers:
            if barber_whatsapp_url(item, "Olá! Vim pelo site da Dom Gordons."):
                return f"Você pode falar com {item.name} pelo botão de WhatsApp na confirmação do agendamento."
        return "O WhatsApp ainda não foi configurado no cadastro. Posso ajudar a agendar por aqui."

    if any(word in text for word in ("endereco", "onde fica", "localizacao", "funciona", "abre", "fecha", "expediente")):
        address = getattr(settings, "BUSINESS_ADDRESS", "") or "endereço ainda não configurado"
        rows = WorkingHours.objects.filter(barber__active=True, is_open=True).order_by("weekday", "opens_at")
        seen, hours = set(), []
        for row in rows:
            key = (row.weekday, row.opens_at, row.closes_at)
            if key not in seen:
                seen.add(key)
                hours.append(f"{WEEKDAYS[row.weekday]} {row.opens_at:%H:%M}–{row.closes_at:%H:%M}")
        suffix = " Horários cadastrados: " + "; ".join(hours) + "." if hours else ""
        return f"A Dom Gordons fica em {address}.{suffix}"

    if any(word in text for word in ("oi", "ola", "bom dia", "boa tarde", "boa noite")):
        return ("Olá! Posso ver preços, horários reais e agendar por aqui. "
                f"{_barber_question(barbers) if len(barbers) > 1 else ''} "
                "Qual serviço, dia e horário você quer? Ex.: “corte + sobrancelha dia 23 às 9:40”.")

    return ("Posso ajudar de verdade por aqui: preços, profissionais, horários livres, agendar, cancelar e remarcar. "
            f"{_barber_question(barbers) if len(barbers) > 1 else ''} "
            "Me fala serviço + dia + horário, ex.: “corte + sobrancelha dia 23 às 9:40”.")


def _is_actionable(message, request=None):
    text = _norm(message)
    state = _state(request)
    if state.get("pending_action") and (_is_yes(message) or _is_no(message)):
        return True
    keywords = (
        "marcar", "agendar", "reservar", "horario", "disponivel", "livre", "vaga",
        "cancelar", "desmarcar", "remarcar", "preco", "quanto", "custa", "servico",
        "barbeiro", "profissional", "endereco", "whatsapp", "meu agendamento",
        "quero", "prefiro", "apenas", "qualquer", "tanto faz", "oi", "ola",
    )
    if any(word in text for word in keywords):
        return True
    if parse_date_pt(message) or parse_time_pt(message) or _wants_any_barber(message):
        return True
    # Troca de barbeiro/serviço no meio da conversa continua no Django.
    barbers = Barber.objects.filter(active=True)
    services = Service.objects.filter(active=True)
    if _mentioned_barber(message, list(barbers)) or mentioned_services(message, list(services)):
        return True
    return bool(state.get("service_ids") or state.get("date") or state.get("time"))


def _extract_reply(payload):
    if isinstance(payload, str):
        return payload.strip()
    if isinstance(payload, list):
        for item in payload:
            reply = _extract_reply(item)
            if reply:
                return reply
    if isinstance(payload, dict):
        for key in ("reply", "response", "answer", "message", "text", "output"):
            value = payload.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        for key in ("data", "result"):
            reply = _extract_reply(payload.get(key))
            if reply:
                return reply
    return ""


def _n8n_reply(request, message, conversation_id):
    url = getattr(settings, "N8N_AGENT_WEBHOOK_URL", "") or ""
    secret = getattr(settings, "AGENT_WEBHOOK_SECRET", "") or ""
    if not url or not secret:
        return ""
    current = _local_now()
    body = json.dumps({
        "conversation_id": conversation_id,
        "customer_id": request.user.id if request.user.is_authenticated else None,
        "channel": "site",
        "message": message,
        # Contexto temporal obrigatório: evita o modelo chutar mês/ano.
        "current_datetime": current.isoformat(),
        "current_date": current.date().isoformat(),
        "timezone": "America/Sao_Paulo",
        "date_interpretation": (
            "Interprete 'dia N' como o próximo dia N a partir de current_date: "
            "neste mês se ainda não passou, senão no mês seguinte. "
            "Nunca invente outro mês. Confirme disponibilidade/preço só pelas ferramentas Django."
        ),
        "chat_state": _state(request),
    }).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Content-Type": "application/json",
        "x-agent-secret": secret,
    })
    timeout = getattr(settings, "AGENT_CHAT_TIMEOUT_SECONDS", 12) or 12
    with urllib.request.urlopen(req, timeout=timeout) as response:
        raw = response.read(64_000).decode("utf-8", "replace")
    try:
        return _extract_reply(json.loads(raw))
    except json.JSONDecodeError:
        return raw.strip()[:2000]


@require_POST
def chat_message(request):
    message = (request.POST.get("message") or "").strip()
    if not message:
        return JsonResponse({"ok": False, "error": "Escreva uma pergunta."}, status=400)
    if len(message) > 600:
        return JsonResponse({"ok": False, "error": "Pergunta muito longa."}, status=400)

    limit = getattr(settings, "AGENT_CHAT_RATE_LIMIT_PER_MINUTE", 20) or 0
    if limit:
        ip = request.META.get("REMOTE_ADDR", "unknown")
        key = f"site-chat:{ip}:{timezone.now():%Y%m%d%H%M}"
        try:
            count = cache.incr(key)
        except ValueError:
            cache.set(key, 1, timeout=70)
            count = 1
        if count > limit:
            return JsonResponse(
                {"ok": False, "error": "Muitas mensagens em pouco tempo. Aguarde um instante."},
                status=429,
            )

    conversation_id = request.session.get("chat_conversation_id")
    if not conversation_id:
        conversation_id = str(uuid.uuid4())
        request.session["chat_conversation_id"] = conversation_id

    # Ações e dados reais ficam no Django; n8n só complementa dúvidas gerais.
    if _is_actionable(message, request):
        return JsonResponse({"ok": True, "reply": local_reply(message, request=request), "source": "local"})

    source = "local"
    try:
        reply = _n8n_reply(request, message, conversation_id)
        if reply:
            source = "n8n"
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        reply = ""
    if not reply:
        reply = local_reply(message, request=request)
        source = "local" if source == "local" else "local-fallback"
    return JsonResponse({"ok": True, "reply": reply, "source": source})
