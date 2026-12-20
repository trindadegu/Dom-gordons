from datetime import datetime, time, timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.utils import timezone

from apps.catalog.models import Barber, Service
from apps.scheduling.models import Appointment, AppointmentService
from apps.scheduling.services import SAO_PAULO


class BarberPanelTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.customer = get_user_model().objects.create_user(username="cliente", password="senha-segura")
        cls.staff = get_user_model().objects.create_user(
            username="equipe", password="senha-segura", is_staff=True
        )
        cls.barber_user = get_user_model().objects.create_user(username="gustavo", password="senha-segura")
        cls.group_user = get_user_model().objects.create_user(username="grupo", password="senha-segura")
        cls.group_user.groups.add(Group.objects.create(name="Barbeiros"))
        cls.service = Service.objects.create(name="Corte", price_cents=5000, duration_minutes=40)
        cls.barber = Barber.objects.create(name="Gustavo", user=cls.barber_user)
        cls.other_barber = Barber.objects.create(name="Claudinho")
        cls.today = timezone.localdate()
        start = datetime.combine(cls.today, time(23, 59), tzinfo=SAO_PAULO)
        # Se já passou das 23:59 locais no ambiente, usa amanhã e filtra por essa data.
        if start <= timezone.now():
            cls.today += timedelta(days=1)
            start = datetime.combine(cls.today, time(10), tzinfo=SAO_PAULO)
        cls.appointment = Appointment.objects.create(
            customer=cls.customer, barber=cls.barber, starts_at=start,
            ends_at=start + timedelta(minutes=40), total_cents=5000,
        )
        AppointmentService.objects.create(
            appointment=cls.appointment, service=cls.service, service_name="Corte",
            price_cents=5000, duration_minutes=40,
        )

    def panel_url(self):
        return f"/painel/?data={self.today.isoformat()}"

    def test_cliente_comum_recebe_acesso_negado(self):
        self.client.login(username="cliente", password="senha-segura")
        self.assertEqual(self.client.get("/painel/").status_code, 403)

    def test_staff_ve_agenda_e_totais(self):
        self.client.login(username="equipe", password="senha-segura")
        response = self.client.get(self.panel_url())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "cliente")
        self.assertContains(response, "R$ 50,00")
        self.assertEqual(response.context["total_appointments"], 1)

    def test_barbeiro_vinculado_ve_apenas_propria_agenda(self):
        Appointment.objects.create(
            customer=self.customer, barber=self.other_barber,
            starts_at=self.appointment.starts_at, ends_at=self.appointment.ends_at,
            total_cents=5000,
        )
        self.client.login(username="gustavo", password="senha-segura")
        response = self.client.get(self.panel_url() + f"&barbeiro={self.other_barber.id}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["selected_barber_id"], self.barber.id)
        self.assertEqual(response.context["total_appointments"], 1)

    def test_grupo_barbeiros_acessa_painel(self):
        self.client.login(username="grupo", password="senha-segura")
        self.assertEqual(self.client.get("/painel/").status_code, 200)


class BarberPanelActionsTests(BarberPanelTests):
    def _login_staff(self):
        self.client.login(username="equipe", password="senha-segura")

    def test_concluir_cancelar_e_whatsapp_cliente(self):
        from apps.accounts.models import CustomerProfile
        CustomerProfile.objects.create(user=self.customer, phone="(11) 98765-4321")
        self._login_staff()
        response = self.client.get(self.panel_url())
        self.assertContains(response, "wa.me/5511987654321")
        self.assertContains(response, "Bloquear horário")
        self.client.post(f"/painel/agendamento/{self.appointment.id}/acao/",
                         {"action": "complete"})
        self.appointment.refresh_from_db()
        self.assertEqual(self.appointment.status, Appointment.Status.COMPLETED)

    def test_bloqueio_conflito_criar_e_liberar(self):
        from apps.catalog.models import BarberTimeOff
        self._login_staff()
        local = timezone.localtime(self.appointment.starts_at, SAO_PAULO).replace(hour=16, minute=0)
        self.appointment.starts_at = local
        self.appointment.ends_at = local + timedelta(minutes=40)
        self.appointment.save(update_fields=["starts_at", "ends_at"])
        conflict = self.client.post("/painel/bloqueio/", {
            "barbeiro": self.barber.id, "data": local.date().isoformat(),
            "inicio": local.strftime("%H:%M"),
            "fim": (local + timedelta(minutes=30)).strftime("%H:%M"), "motivo": "médico",
        }, follow=True)
        self.assertContains(conflict, "Já existe agendamento confirmado")
        self.assertEqual(BarberTimeOff.objects.count(), 0)
        self.client.post("/painel/bloqueio/", {
            "barbeiro": self.barber.id, "data": local.date().isoformat(),
            "inicio": "17:00", "fim": "18:00", "motivo": "médico",
        })
        block = BarberTimeOff.objects.get()
        self.client.post(f"/painel/bloqueio/{block.id}/remover/")
        self.assertEqual(BarberTimeOff.objects.count(), 0)

    def test_remarcar_valida_disponibilidade_e_handoff(self):
        from datetime import time as dtime
        from apps.agent_api.models import AgentHandoff
        from apps.catalog.models import WorkingHours
        for weekday in range(7):
            WorkingHours.objects.create(
                barber=self.barber, weekday=weekday, opens_at=dtime(9),
                closes_at=dtime(19), is_open=True,
            )
        handoff = AgentHandoff.objects.create(reason="ajuda", summary="cliente chamou")
        self._login_staff()
        tomorrow = timezone.localdate() + timedelta(days=1)
        self.client.post(f"/painel/agendamento/{self.appointment.id}/acao/", {
            "action": "reschedule", "novo_inicio": f"{tomorrow.isoformat()}T10:00",
        })
        self.appointment.refresh_from_db()
        self.assertEqual(timezone.localtime(self.appointment.starts_at, SAO_PAULO).hour, 10)
        self.client.post(f"/painel/handoff/{handoff.id}/", {"status": "resolved"})
        handoff.refresh_from_db()
        self.assertEqual(handoff.status, AgentHandoff.Status.RESOLVED)

    def test_comando_usuario_generico_so_com_env(self):
        import os
        from unittest.mock import patch
        from django.contrib.auth import get_user_model
        from django.core.management import call_command
        from django.core.management.base import CommandError
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(CommandError):
                call_command("create_generic_barber")
        with patch.dict(os.environ, {"BARBER_GENERIC_PASSWORD": "senha-de-teste-8"}):
            call_command("create_generic_barber")
        user = get_user_model().objects.get(username="barbeiro@gmail.com")
        self.assertTrue(user.check_password("senha-de-teste-8"))
        self.assertTrue(user.groups.filter(name="Barbeiros").exists())
        self.assertFalse(user.is_staff)
        self.client.login(username="barbeiro@gmail.com", password="senha-de-teste-8")
        self.assertEqual(self.client.get("/painel/").status_code, 200)
