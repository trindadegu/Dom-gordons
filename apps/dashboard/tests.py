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
