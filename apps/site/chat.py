"""Chat público do site.

Com N8N_AGENT_WEBHOOK_URL + AGENT_WEBHOOK_SECRET, o Django chama o n8n
servidor-a-servidor. Sem essa configuração (ou se o n8n falhar), responde
com fallback local usando somente dados atuais do banco. O navegador nunca
recebe segredo nem chama o n8n diretamente.
"""

import json
import re
import unicodedata
import urllib.error
import urllib.request
import uuid
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.catalog.models import Barber, Service, WorkingHours
from apps.scheduling.services import available_slots
from apps.scheduling.whatsapp import barber_whatsapp_url

WEEKDAYS = ["segunda-feira", "terça-feira", "quarta-feira", "quinta-feira",
            "sexta-feira", "sábado", "domingo"]


def _norm(text):
    text = unicodedata.normalize("NFKD", text.lower())
    return "".join(ch for ch in text if not unicodedata.combining(ch))


def _money(cents):
    return f"R$ {cents / 100:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _mentioned_service(message, services):
    normalized = _norm(message)
    # Nome completo primeiro; depois palavra significativa (ex.: "corte").
    for service in sorted(services, key=lambda item: -len(item.name)):
        if _norm(service.name) in normalized:
            return service
    for service in services:
        words = [w for w in re.findall(r"[a-z0-9]+", _norm(service.name)) if len(w) >= 4]
        if words and words[0] in normalized:
            return service
    return None


def local_reply(message):
    services = list(Service.objects.filter(active=True).order_by("category", "price_cents", "name"))
    barbers = list(Barber.objects.filter(active=True).order_by("name"))
    text = _norm(message)
    service = _mentioned_service(message, services)

    if any(word in text for word in ("horario", "horarios", "livre", "disponivel", "agenda", "vaga")):
        chosen = service or (services[0] if services else None)
        if not chosen:
            return "Ainda não há serviços ativos cadastrados para consultar horários."
        day = timezone.localdate() + timedelta(days=1 if "amanha" in text else 0)
        slots = available_slots(day, [chosen.id])[:6]
        when = "amanhã" if "amanha" in text else "hoje"
        if not slots:
            return (f"Não encontrei horários livres para {chosen.name} {when} "
                    f"({day:%d/%m}). Você pode escolher outra data em Agendar.")
        options = ", ".join(
            f"{slot['starts_at'][11:16]} com {slot['barber_name']}" for slot in slots
        )
        return f"Horários livres para {chosen.name} {when} ({day:%d/%m}): {options}. Toque em Agendar para reservar."

    if service and any(word in text for word in ("quanto", "preco", "custa", "valor", "duracao", "demora")):
        return (f"{service.name} custa {_money(service.price_cents)} e dura "
                f"{service.duration_minutes} minutos.")

    if any(word in text for word in ("servico", "preco", "quanto", "custa", "valor", "cardapio", "menu")):
        if not services:
            return "Ainda não há serviços ativos cadastrados."
        lines = [f"• {item.name}: {_money(item.price_cents)} ({item.duration_minutes} min)"
                 for item in services[:12]]
        return "Serviços e preços atuais:\n" + "\n".join(lines)

    if any(word in text for word in ("barbeiro", "profissional", "quem atende")):
        if not barbers:
            return "Ainda não há profissionais ativos cadastrados."
        return "Profissionais: " + ", ".join(barber.name for barber in barbers) + "."

    if any(word in text for word in ("whatsapp", "telefone", "contato", "falar")):
        for barber in barbers:
            if barber_whatsapp_url(barber, "Olá! Vim pelo site da Dom Gordons."):
                return f"Você pode falar com {barber.name} pelo botão de WhatsApp na confirmação do agendamento."
        return "O WhatsApp ainda não foi configurado no cadastro. Use o agendamento pelo site."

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

    if any(word in text for word in ("agendar", "marcar", "reserva", "confirmar")):
        return ("Para agendar: toque em Agendar, escolha serviço, profissional e data, "
                "depois um horário livre e confirme. Na tela final aparece o WhatsApp do barbeiro, se configurado.")

    if any(word in text for word in ("oi", "ola", "bom dia", "boa tarde", "boa noite")):
        return "Olá! Posso ajudar com serviços, preços, profissionais e horários livres. O que você quer saber?"

    return ("Consigo ajudar com serviços, preços, profissionais, endereço e horários livres. "
            "Exemplo: “quanto custa o corte?” ou “tem horário amanhã para barba?”")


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
    body = json.dumps({
        "conversation_id": conversation_id,
        "customer_id": request.user.id if request.user.is_authenticated else None,
        "channel": "site",
        "message": message,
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

    source = "local"
    try:
        reply = _n8n_reply(request, message, conversation_id)
        if reply:
            source = "n8n"
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        reply = ""
    if not reply:
        reply = local_reply(message)
        source = "local" if source == "local" else "local-fallback"
    return JsonResponse({"ok": True, "reply": reply, "source": source})
