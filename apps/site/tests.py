import json
from unittest.mock import patch

from django.test import TestCase, override_settings

from apps.catalog.models import Barber, BarberService, Service
from apps.scheduling.whatsapp import barber_whatsapp_url, whatsapp_digits


class ChatTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.service = Service.objects.create(
            name="Corte", price_cents=4500, duration_minutes=40, category="Cabelo"
        )
        cls.barber = Barber.objects.create(name="Gustavo", whatsapp="11999998888")
        BarberService.objects.create(barber=cls.barber, service=cls.service)

    @override_settings(N8N_AGENT_WEBHOOK_URL="", AGENT_WEBHOOK_SECRET="")
    def test_local_fallback_without_n8n(self):
        response = self.client.post("/chat/mensagem/", {"message": "Quanto custa o corte?"})
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["source"], "local")
        self.assertIn("R$ 45,00", payload["reply"])

    @override_settings(
        N8N_AGENT_WEBHOOK_URL="https://n8n.example/webhook/dom-gordons",
        AGENT_WEBHOOK_SECRET="segredo-teste",
    )
    def test_n8n_server_to_server_with_secret(self):
        captured = {}

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self, _limit):
                return json.dumps({"reply": "Resposta do n8n"}).encode()

        def fake_urlopen(request, timeout):
            captured["url"] = request.full_url
            captured["secret"] = request.headers.get("X-agent-secret")
            captured["body"] = json.loads(request.data.decode())
            captured["timeout"] = timeout
            return FakeResponse()

        with patch("apps.site.chat.urllib.request.urlopen", fake_urlopen):
            response = self.client.post("/chat/mensagem/", {"message": "Qual a história da barbearia?"})
        self.assertEqual(response.json(), {"ok": True, "reply": "Resposta do n8n", "source": "n8n"})
        self.assertEqual(captured["secret"], "segredo-teste")
        self.assertEqual(captured["body"]["channel"], "site")

    def test_home_has_chat_widget(self):
        response = self.client.get("/")
        self.assertContains(response, "chat-toggle")
        self.assertContains(response, "Assistente Dom Gordons")

    def test_whatsapp_number_normalization_and_no_invented_number(self):
        self.assertEqual(whatsapp_digits("(11) 99999-8888"), "5511999998888")
        self.assertIn("https://wa.me/5511999998888", barber_whatsapp_url(self.barber, "Olá"))
        empty = Barber(name="Sem número")
        with override_settings(BUSINESS_WHATSAPP=""):
            self.assertEqual(barber_whatsapp_url(empty, "Olá"), "")


class SmartChatDecemberTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from datetime import time as dtime
        from apps.catalog.models import WorkingHours
        cls.combo = Service.objects.create(
            name="Corte & Sobrancelha", price_cents=6500, duration_minutes=40, category="Combos"
        )
        cls.corte = Service.objects.create(
            name="Corte", price_cents=5000, duration_minutes=40, category="Cabelo"
        )
        cls.barber = Barber.objects.create(name="Gustavo")
        for service in (cls.combo, cls.corte):
            BarberService.objects.create(barber=cls.barber, service=service)
        for weekday in range(7):
            WorkingHours.objects.create(
                barber=cls.barber, weekday=weekday, opens_at=dtime(9), closes_at=dtime(19),
                break_start=dtime(12), break_end=dtime(13), is_open=True,
            )

    def test_parser_dia_23_em_dezembro_nao_vira_outubro(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        from apps.site.chat import parse_date_pt, parse_time_pt
        now = datetime(2026, 12, 20, 15, 6, tzinfo=ZoneInfo("America/Sao_Paulo"))
        self.assertEqual(parse_date_pt("dia 23", now=now).isoformat(), "2026-12-23")
        self.assertEqual(parse_date_pt("23/12", now=now).isoformat(), "2026-12-23")
        self.assertEqual(parse_date_pt("quarta", now=now).isoformat(), "2026-12-23")
        self.assertEqual(parse_time_pt("às 9:40").strftime("%H:%M"), "09:40")

    @override_settings(N8N_AGENT_WEBHOOK_URL="", AGENT_WEBHOOK_SECRET="")
    def test_conversa_citada_corte_sobrancelha_dia_23_0940(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        fixed = datetime(2026, 12, 20, 15, 6, tzinfo=ZoneInfo("America/Sao_Paulo"))
        with patch("apps.site.chat._local_now", lambda now=None: fixed):
            first = self.client.post(
                "/chat/mensagem/",
                {"message": "eu gostaria de marca um corte mais sobrancelha no dia 23 as 9:40"},
            ).json()
            second = self.client.post(
                "/chat/mensagem/", {"message": "tem horario as 9:40 dia 23?"}
            ).json()
        self.assertIn("23/12/2026", first["reply"])
        self.assertIn("09:40", first["reply"])
        self.assertIn("Corte & Sobrancelha", first["reply"])
        self.assertIn("R$ 65,00", first["reply"])
        self.assertNotIn("outubro", first["reply"].lower())
        self.assertIn("Tem sim", second["reply"])
        self.assertIn("23/12/2026", second["reply"])

    @override_settings(N8N_AGENT_WEBHOOK_URL="", AGENT_WEBHOOK_SECRET="")
    def test_confirmacao_anonima_pede_login_sem_inventar_cadastro(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        fixed = datetime(2026, 12, 20, 15, 6, tzinfo=ZoneInfo("America/Sao_Paulo"))
        with patch("apps.site.chat._local_now", lambda now=None: fixed):
            self.client.post(
                "/chat/mensagem/",
                {"message": "quero marcar corte + sobrancelha dia 23 às 9:40"},
            )
            reply = self.client.post("/chat/mensagem/", {"message": "sim"}).json()["reply"]
        self.assertIn("entre ou crie sua conta", reply)
        self.assertIn("23/12/2026", reply)


class ChatContextoEBarbeiroTests(TestCase):
    """Conversa real: contexto, 'dai 22', só Gustavo e horário ocupado no banco."""

    @classmethod
    def setUpTestData(cls):
        from datetime import datetime, time as dtime, timedelta
        from zoneinfo import ZoneInfo
        from django.contrib.auth import get_user_model
        from apps.catalog.models import WorkingHours
        from apps.scheduling.models import Appointment, AppointmentService
        sp = ZoneInfo("America/Sao_Paulo")
        cls.combo = Service.objects.create(name="Corte & Sobrancelha", price_cents=6500, duration_minutes=40)
        cls.corte = Service.objects.create(name="Corte", price_cents=5000, duration_minutes=40)
        cls.gustavo = Barber.objects.create(name="Gustavo")
        cls.claudinho = Barber.objects.create(name="Claudinho")
        for barber in (cls.gustavo, cls.claudinho):
            for service in (cls.combo, cls.corte):
                BarberService.objects.create(barber=barber, service=service)
            for weekday in range(7):
                WorkingHours.objects.create(
                    barber=barber, weekday=weekday, opens_at=dtime(9), closes_at=dtime(19),
                    break_start=dtime(12), break_end=dtime(13), is_open=True,
                )
        customer = get_user_model().objects.create_user(username="gu", password="senha-segura")
        # Agendamentos já existentes do Gustavo, como os da conta dele.
        for day, hour, minute, minutes, total in [
            (22, 9, 40, 40, 5000), (23, 9, 40, 80, 9000), (23, 11, 0, 40, 6500),
        ]:
            start = datetime(2026, 12, day, hour, minute, tzinfo=sp)
            appt = Appointment.objects.create(
                customer=customer, barber=cls.gustavo, starts_at=start,
                ends_at=start + timedelta(minutes=minutes), total_cents=total,
            )
            AppointmentService.objects.create(
                appointment=appt, service=cls.corte, service_name="Corte",
                price_cents=total, duration_minutes=minutes,
            )

    def _chat(self, message):
        return self.client.post("/chat/mensagem/", {"message": message}).json()["reply"]

    @override_settings(N8N_AGENT_WEBHOOK_URL="https://n8n.example/hook", AGENT_WEBHOOK_SECRET="x")
    def test_conversa_dia22_so_gustavo_ocupado_sem_outubro(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        fixed = datetime(2026, 12, 20, 15, 15, tzinfo=ZoneInfo("America/Sao_Paulo"))
        with patch("apps.site.chat._local_now", lambda now=None: fixed), \
                patch("apps.site.chat.urllib.request.urlopen", side_effect=AssertionError("não deve ir ao n8n")):
            greeting = self._chat("Olá")
            self.assertIn("qualquer um", greeting)
            first = self._chat("corte + sobrancelha dia 23 às 9:40")
            self.assertIn("23/12/2026", first)
            self.assertIn("Claudinho", first)  # Gustavo ocupado 23/12 09:40
            second = self._chat("tem horario disponivel no dai 22 as 9:40?")
            self.assertIn("22/12/2026", second)
            self.assertNotIn("outubro", second.lower())
            third = self._chat("eu quero com o gustavo apenas ,mas eu quero dia 22")
            self.assertIn("ocupado", third.lower())
            self.assertIn("Gustavo", third)
            self.assertIn("22/12/2026", third)
            self.assertIn("10:20", third)  # próximo livre com Gustavo
            self.assertNotIn("outubro", third.lower())
            fourth = self._chat("10:20")
            self.assertIn("Tem sim", fourth)
            self.assertIn("Gustavo", fourth)
            self.assertIn("22/12/2026", fourth)

    @override_settings(N8N_AGENT_WEBHOOK_URL="", AGENT_WEBHOOK_SECRET="")
    def test_qualquer_um_mantem_contexto(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        fixed = datetime(2026, 12, 20, 15, 15, tzinfo=ZoneInfo("America/Sao_Paulo"))
        with patch("apps.site.chat._local_now", lambda now=None: fixed):
            self._chat("quero marcar corte dia 22 às 10:20")
            reply = self._chat("qualquer um dos dois")
        self.assertIn("Tem sim", reply)
        self.assertIn("22/12/2026", reply)
