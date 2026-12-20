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
from apps.scheduling.services import available_slots, has_minimum_lead, lead_time_label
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

    match = re.search(r"\bdia\s+(\d{1,2})\b", text)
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
        slots = available_slots(start.date(), [item.id for item in services], barber_id, now=timezone.now())
        slot = next((item for item in slots if item["starts_at_dt"] == start), None)
        if not slot:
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
        service_ids = [item.service_id for item in appointment.services.all() if item.service_id]
        slots = available_slots(start.date(), service_ids, appointment.barber_id, exclude_appointment_id=appointment.id)
        slot = next((item for item in slots if item["starts_at_dt"] == start), None)
        if not slot:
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

    selected = mentioned_services(message, services)
    if selected:
        state["service_ids"] = [item.id for item in selected]
    elif state.get("service_ids"):
        selected = [services_by_id[item] for item in state["service_ids"] if item in services_by_id]

    barber = _mentioned_barber(message, barbers)
    if barber:
        state["barber_id"] = barber.id
    elif state.get("barber_id"):
        barber = next((item for item in barbers if item.id == state["barber_id"]), None)

    requested_time = parse_time_pt(message)
    if requested_time:
        state["time"] = requested_time.strftime("%H:%M")
    elif state.get("time"):
        requested_time = time.fromisoformat(state["time"])

    day = parse_date_pt(message, now=current, requested_time=requested_time)
    if day:
        state["date"] = day.isoformat()
    elif state.get("date"):
        day = date.fromisoformat(state["date"])
    _save_state(request, state)

    wants_book = any(word in text for word in (
        "marcar", "marca", "agendar", "agenda", "reservar", "reserva", "quero um horario",
    ))
    wants_availability = any(word in text for word in (
        "horario", "horarios", "livre", "livres", "disponivel", "disponiveis", "vaga", "tem horario",
    )) or (bool(day and requested_time) and not wants_book)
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
        if day:
            candidates = [item for item in appointments if timezone.localdate(item.starts_at, SAO_PAULO) == day] or appointments
        if len(candidates) > 1 and not day:
            lines = "\n".join(f"• {_appointment_label(item)}" for item in candidates[:5])
            return f"Qual você quer {'cancelar' if wants_cancel else 'remarcar'}?\n{lines}\nMe fala o dia dele."
        appointment = candidates[0]
        if wants_cancel:
            state.update({"pending_action": "cancel", "appointment_id": appointment.id})
            _save_state(request, state)
            return f"Confirma cancelar {_appointment_label(appointment)}? Responde “sim” que eu cancelo."
        if not day or not requested_time:
            state.update({"pending_action": "reschedule", "appointment_id": appointment.id})
            _save_state(request, state)
            return f"Para remarcar {_appointment_label(appointment)}, me fala o novo dia e horário. Ex.: “dia 23 às 9:40”."
        service_ids = [item.service_id for item in appointment.services.all() if item.service_id]
        slots = available_slots(day, service_ids, appointment.barber_id, exclude_appointment_id=appointment.id)
        exact = [slot for slot in slots if slot["starts_at_dt"].time().replace(second=0) == requested_time]
        if not exact:
            near = _nearest_slots(slots, requested_time)
            options = ", ".join(_slot_label(slot) for slot in near) or "nenhum horário livre nesse dia"
            return f"Às {requested_time:%H:%M} em {_date_label(day)} não está livre para remarcar. Mais próximos: {options}."
        state.update({
            "pending_action": "reschedule", "appointment_id": appointment.id,
            "starts_at": exact[0]["starts_at_dt"].isoformat(),
        })
        _save_state(request, state)
        return (f"Confirma remarcar {_appointment_label(appointment)} para {_date_label(day)} "
                f"às {requested_time:%H:%M}? Responde “sim”.")

    if wants_book or wants_availability:
        if not selected:
            when = f" em {_date_label(day)}" if day else ""
            hour = f" às {requested_time:%H:%M}" if requested_time else ""
            return f"Consigo conferir{when}{hour}. Qual serviço você quer? Ex.: corte, barba, corte + sobrancelha."
        if not day:
            total, duration = _totals(selected)
            return (f"{_services_label(selected)}: {_money(total)}, {duration} min. "
                    "Para qual dia? Pode falar “hoje”, “amanhã”, “quarta” ou “dia 23”.")
        slots = available_slots(day, [item.id for item in selected], barber.id if barber else None, now=current)
        total, duration = _totals(selected)
        header = f"{_services_label(selected)} em {_date_label(day)} — {_money(total)}, {duration} min"
        if requested_time:
            exact = [slot for slot in slots if slot["starts_at_dt"].time().replace(second=0) == requested_time]
            if exact:
                slot = exact[0]
                if wants_book:
                    state.update({
                        "pending_action": "book", "service_ids": [item.id for item in selected],
                        "barber_id": slot["barber_id"], "starts_at": slot["starts_at_dt"].isoformat(),
                        "date": day.isoformat(), "time": requested_time.strftime("%H:%M"),
                    })
                    _save_state(request, state)
                    return (f"Tem sim: {header}, às {requested_time:%H:%M} com {slot['barber_name']}. "
                            "Confirma que eu marco? Responde “sim”.")
                return f"Tem sim: {header}, às {requested_time:%H:%M} com {slot['barber_name']}. Quer que eu marque?"
            near = _nearest_slots(slots, requested_time)
            if not near:
                return f"{header}: não há horários livres nesse dia. Quer tentar outro dia?"
            options = ", ".join(_slot_label(slot) for slot in near)
            return f"{header}: às {requested_time:%H:%M} não está livre. Horários próximos: {options}. Qual serve?"
        if not slots:
            return f"{header}: não há horários livres nesse dia. Quer tentar outro dia?"
        # Agrupa por horário para não repetir o mesmo horário com dois barbeiros.
        seen, options = set(), []
        for slot in slots:
            label = _slot_label(slot)
            if slot["starts_at"][11:16] not in seen:
                seen.add(slot["starts_at"][11:16])
                options.append(label)
            if len(options) >= 8:
                break
        return f"{header}. Horários livres: {', '.join(options)}. Me fala o horário que eu deixo pronto para confirmar."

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
        return ("Olá! Posso ver preços, horários reais e deixar seu agendamento pronto. "
                "Ex.: “quero corte + sobrancelha dia 23 às 9:40”.")

    return ("Posso ajudar de verdade por aqui: preços, profissionais, horários livres, agendar, cancelar e remarcar. "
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
    )
    return any(word in text for word in keywords) or bool(parse_date_pt(message) and parse_time_pt(message))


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
