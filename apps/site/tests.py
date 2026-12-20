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
