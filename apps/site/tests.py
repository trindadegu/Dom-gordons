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
            response = self.client.post("/chat/mensagem/", {"message": "Oi"})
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
