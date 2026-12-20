import json
from datetime import time, timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.catalog.models import Barber, BarberService, Service, WorkingHours
from apps.scheduling.models import Appointment

from .models import AgentHandoff

User = get_user_model()
TOKEN = "test-agent-token"
AUTH = {"HTTP_AUTHORIZATION": f"Bearer {TOKEN}"}


@override_settings(AGENT_INTERNAL_TOKEN=TOKEN, AGENT_API_RATE_LIMIT_PER_MINUTE=0)
class AgentApiTests(TestCase):
    def setUp(self):
        self.customer = User.objects.create_user(username="cliente", password="senha-teste-123")
        self.other = User.objects.create_user(username="outro", password="senha-teste-123")
        self.service = Service.objects.create(
            name="Corte", price_cents=5000, duration_minutes=40, category="Cabelo", active=True
        )
        self.barber = Barber.objects.create(name="Gustavo", active=True)
        BarberService.objects.create(barber=self.barber, service=self.service)
        # Expediente todos os dias para o teste não depender do dia da semana.
        for weekday in range(7):
            WorkingHours.objects.create(
                barber=self.barber, weekday=weekday, opens_at=time(9), closes_at=time(19),
                break_start=time(12), break_end=time(13), is_open=True,
            )
        self.day = timezone.localdate() + timedelta(days=2)

    def post(self, url, payload, **extra):
        return self.client.post(url, data=json.dumps(payload), content_type="application/json", **extra)

    def first_slot(self):
        response = self.post(
            "/api/agente/v1/available-slots/",
            {"service_id": self.service.id, "barber_id": self.barber.id, "date": self.day.isoformat()},
            **AUTH,
        )
        self.assertEqual(response.status_code, 200, response.content)
        slots = response.json()["data"]["slots"]
        self.assertTrue(slots)
        return slots[0]

    def test_sem_token_ou_token_errado_recusa(self):
        self.assertEqual(self.client.get("/api/agente/v1/services/").status_code, 401)
        response = self.client.get(
            "/api/agente/v1/services/", HTTP_AUTHORIZATION="Bearer errado"
        )
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["error"]["code"], "unauthorized")

    @override_settings(AGENT_INTERNAL_TOKEN="")
    def test_sem_configuracao_retorna_503(self):
        response = self.client.get("/api/agente/v1/services/", **AUTH)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["error"]["code"], "agent_not_configured")

    def test_catalogo_barbeiros_e_info(self):
        services = self.client.get("/api/agente/v1/services/", **AUTH).json()["data"]["services"]
        self.assertEqual(services[0]["name"], "Corte")
        self.assertEqual(services[0]["price"], "R$ 50,00")
        barbers = self.client.get("/api/agente/v1/barbers/", **AUTH).json()["data"]["barbers"]
        self.assertEqual(barbers[0]["service_ids"], [self.service.id])
        info = self.client.get("/api/agente/v1/business-info/", **AUTH).json()["data"]
        self.assertEqual(info["name"], "Dom Gordons")
        self.assertFalse(info["info_confirmed"])
        self.assertTrue(info["opening_hours"])

    def test_fluxo_agendar_listar_remarcar_cancelar(self):
        slot = self.first_slot()
        payload = {
            "conversation_id": "conv-1", "customer_id": str(self.customer.id),
            "service_id": self.service.id, "barber_id": self.barber.id,
            "starts_at": slot["starts_at"], "idempotency_key": "conv-1-corte",
            "confirmed": True,
        }
        created = self.post("/api/agente/v1/bookings/", payload, **AUTH)
        self.assertEqual(created.status_code, 201, created.content)
        appointment = created.json()["data"]["appointment"]
        self.assertEqual(appointment["total_cents"], 5000)

        replay = self.post("/api/agente/v1/bookings/", payload, **AUTH)
        self.assertEqual(replay.status_code, 200)
        self.assertTrue(replay.json()["data"]["idempotent_replay"])
        self.assertEqual(Appointment.objects.count(), 1)

        mine = self.client.get(
            f"/api/agente/v1/my-appointments/?customer_id={self.customer.id}", **AUTH
        ).json()["data"]["appointments"]
        self.assertEqual([item["id"] for item in mine], [appointment["id"]])
        others = self.client.get(
            f"/api/agente/v1/my-appointments/?customer_id={self.other.id}", **AUTH
        ).json()["data"]["appointments"]
        self.assertEqual(others, [])

        # Outro cliente não cancela agendamento alheio.
        denied = self.post(
            "/api/agente/v1/bookings/cancel/",
            {"customer_id": self.other.id, "appointment_id": appointment["id"], "confirmed": True},
            **AUTH,
        )
        self.assertEqual(denied.status_code, 404)

        slots = self.post(
            "/api/agente/v1/available-slots/",
            {"service_id": self.service.id, "barber_id": self.barber.id,
             "date": (self.day + timedelta(days=1)).isoformat()},
            **AUTH,
        ).json()["data"]["slots"]
        moved = self.post(
            "/api/agente/v1/bookings/reschedule/",
            {"customer_id": self.customer.id, "appointment_id": appointment["id"],
             "starts_at": slots[0]["starts_at"], "confirmed": True},
            **AUTH,
        )
        self.assertEqual(moved.status_code, 200, moved.content)
        self.assertEqual(moved.json()["data"]["appointment"]["starts_at"], slots[0]["starts_at"])

        cancelled = self.post(
            "/api/agente/v1/bookings/cancel/",
            {"customer_id": self.customer.id, "appointment_id": appointment["id"], "confirmed": True},
            **AUTH,
        )
        self.assertEqual(cancelled.status_code, 200)
        self.assertEqual(cancelled.json()["data"]["appointment"]["status"], "cancelled")

    def test_horario_ocupado_e_sem_confirmacao(self):
        slot = self.first_slot()
        base = {
            "customer_id": self.customer.id, "service_id": self.service.id,
            "barber_id": self.barber.id, "starts_at": slot["starts_at"],
        }
        refused = self.post("/api/agente/v1/bookings/", {**base, "confirmed": False}, **AUTH)
        self.assertEqual(refused.status_code, 409)
        self.assertEqual(self.post("/api/agente/v1/bookings/", base, **AUTH).status_code, 201)
        conflict = self.post(
            "/api/agente/v1/bookings/", {**base, "customer_id": self.other.id}, **AUTH
        )
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(conflict.json()["error"]["code"], "slot_unavailable")

    def test_handoff_registra_para_equipe(self):
        response = self.post(
            "/api/agente/v1/handoff/",
            {"conversation_id": "conv-9", "customer_id": self.customer.id,
             "reason": "pediu_humano", "summary": "Cliente quer falar com a equipe.",
             "priority": "alta"},
            **AUTH,
        )
        self.assertEqual(response.status_code, 201, response.content)
        handoff = AgentHandoff.objects.get()
        self.assertEqual(handoff.priority, "alta")
        self.assertEqual(handoff.customer, self.customer)

    def test_json_invalido_e_cliente_inexistente(self):
        bad = self.client.post(
            "/api/agente/v1/bookings/", data="{quebrado", content_type="application/json", **AUTH
        )
        self.assertEqual(bad.status_code, 400)
        missing = self.client.get("/api/agente/v1/my-appointments/?customer_id=999999", **AUTH)
        self.assertEqual(missing.status_code, 404)
