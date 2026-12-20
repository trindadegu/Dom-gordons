from datetime import date, datetime, time, timedelta
from unittest import TestCase

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase as DjangoTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.catalog.models import Barber, Service
from .models import Appointment, AppointmentService
from .services import SAO_PAULO, WorkingWindow, available_slots, has_minimum_lead, overlaps, slot_is_available


def next_workday(days_ahead=2):
    """Próxima data futura em dia de expediente demonstrativo (segunda a sábado)."""
    day = timezone.localdate() + timedelta(days=days_ahead)
    while day.weekday() == 6:  # domingo
        day += timedelta(days=1)
    return day


class SchedulingServiceTests(TestCase):
    def setUp(self):
        self.day = date(2026, 12, 7)
        self.window = WorkingWindow(time(9), time(19), time(12), time(13))

    def test_intervalos_contiguos_nao_sobrepoem(self):
        a = datetime(2026, 12, 7, 10, tzinfo=SAO_PAULO)
        b = datetime(2026, 12, 7, 11, tzinfo=SAO_PAULO)
        self.assertFalse(overlaps(a, b, b, datetime(2026, 12, 7, 12, tzinfo=SAO_PAULO)))

    def test_rejeita_horario_que_atinge_pausa(self):
        self.assertFalse(slot_is_available(self.day, time(11, 40), 40, self.window, []))

    def test_aceita_horario_dentro_do_expediente(self):
        self.assertTrue(slot_is_available(self.day, time(13), 40, self.window, []))

    def test_rejeita_conflito_existente(self):
        booked = [(datetime(2026, 12, 7, 13, 20, tzinfo=SAO_PAULO), datetime(2026, 12, 7, 14, tzinfo=SAO_PAULO))]
        self.assertFalse(slot_is_available(self.day, time(13), 40, self.window, booked))


class BookingFlowTests(DjangoTestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", verbosity=0)
        cls.user = get_user_model().objects.create_user(username="cliente", password="senha-segura")
        cls.service = Service.objects.get(name="Corte")
        cls.barber = Barber.objects.get(name="Gustavo")
        cls.day = next_workday()

    def preview(self, starts_at="09:00"):
        return self.client.post("/agendar/", {
            "service_ids": [self.service.id], "barber_id": self.barber.id,
            "date": self.day.isoformat(), "starts_at": starts_at, "action": "preview",
        })

    def test_home_carrega_servicos_e_barbeiros_do_banco(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Corte")
        self.assertContains(response, "R$ 50,00")
        self.assertContains(response, "Gustavo")
        self.assertContains(response, "Claudinho")
        self.assertContains(response, "Expediente demonstrativo")

    def test_catalogo_e_horarios_vem_do_banco(self):
        now = datetime.combine(self.day - timedelta(days=1), time(12), tzinfo=SAO_PAULO)
        slots = available_slots(self.day, [self.service.id], self.barber.id, now=now)
        self.assertGreater(len(slots), 0)
        self.assertEqual(slots[0]["barber_name"], "Gustavo")
        self.assertEqual(slots[0]["total_cents"], 5000)

    def test_preview_exibe_confirmacao_com_dados_preenchidos(self):
        response = self.preview()
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "scheduling/confirm.html")
        self.assertContains(response, "Gustavo")
        self.assertContains(response, "Corte")
        self.assertContains(response, "R$ 50,00")

    def test_confirmacao_exige_login(self):
        self.preview()
        response = self.client.post("/agendar/", {"action": "confirm"})
        self.assertContains(response, "Entre na sua conta")
        self.assertEqual(Appointment.objects.count(), 0)

    def test_confirmacao_cria_snapshot_e_impede_reserva_duplicada(self):
        self.client.login(username="cliente", password="senha-segura")
        self.preview()
        response = self.client.post("/agendar/", {"action": "confirm"})
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "scheduling/confirmed.html")
        appointment = Appointment.objects.get()
        self.assertEqual(appointment.total_cents, 5000)
        self.assertEqual(AppointmentService.objects.get().service_name, "Corte")
        second = self.preview()
        self.assertContains(second, "não está mais disponível")


class CancelRescheduleTests(DjangoTestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", verbosity=0)
        cls.owner = get_user_model().objects.create_user(username="dono", password="senha-segura")
        cls.other = get_user_model().objects.create_user(username="outro", password="senha-segura")
        cls.service = Service.objects.get(name="Corte")
        cls.barber = Barber.objects.get(name="Gustavo")
        cls.day = next_workday()

    def make_appointment(self, customer=None, start_time=time(9), day=None, status=Appointment.Status.CONFIRMED):
        day = day or self.day
        start = datetime.combine(day, start_time, tzinfo=SAO_PAULO)
        appointment = Appointment.objects.create(
            customer=customer or self.owner, barber=self.barber,
            starts_at=start, ends_at=start + timedelta(minutes=40),
            total_cents=self.service.price_cents, status=status,
        )
        AppointmentService.objects.create(
            appointment=appointment, service=self.service, service_name=self.service.name,
            price_cents=self.service.price_cents, duration_minutes=self.service.duration_minutes,
        )
        return appointment

    def test_cancelamento_libera_horario(self):
        appointment = self.make_appointment()
        self.client.login(username="dono", password="senha-segura")
        response = self.client.post(reverse("scheduling:cancel", args=[appointment.id]))
        self.assertRedirects(response, "/conta/")
        appointment.refresh_from_db()
        self.assertEqual(appointment.status, Appointment.Status.CANCELLED)
        slots = available_slots(self.day, [self.service.id], self.barber.id)
        self.assertTrue(any(slot["starts_at_dt"].time() == time(9) for slot in slots))

    def test_nao_cancela_agendamento_de_outro_usuario(self):
        appointment = self.make_appointment()
        self.client.login(username="outro", password="senha-segura")
        response = self.client.post(reverse("scheduling:cancel", args=[appointment.id]))
        self.assertEqual(response.status_code, 404)
        appointment.refresh_from_db()
        self.assertEqual(appointment.status, Appointment.Status.CONFIRMED)

    def test_nao_cancela_agendamento_passado(self):
        past = timezone.now() - timedelta(days=1)
        appointment = Appointment.objects.create(
            customer=self.owner, barber=self.barber, starts_at=past,
            ends_at=past + timedelta(minutes=40), total_cents=5000,
        )
        self.client.login(username="dono", password="senha-segura")
        self.client.post(reverse("scheduling:cancel", args=[appointment.id]))
        appointment.refresh_from_db()
        self.assertEqual(appointment.status, Appointment.Status.CONFIRMED)

    def test_remarcacao_para_slot_disponivel(self):
        appointment = self.make_appointment()
        self.client.login(username="dono", password="senha-segura")
        new_start = datetime.combine(self.day, time(10), tzinfo=SAO_PAULO)
        response = self.client.post(
            reverse("scheduling:reschedule", args=[appointment.id]),
            {"date": self.day.isoformat(), "starts_at": new_start.isoformat()},
        )
        self.assertRedirects(response, "/conta/")
        appointment.refresh_from_db()
        self.assertEqual(appointment.starts_at, new_start)
        self.assertEqual(appointment.ends_at, new_start + timedelta(minutes=40))

    def test_remarcacao_respeita_conflito_e_isolamento(self):
        appointment = self.make_appointment()
        self.make_appointment(customer=self.other, start_time=time(10))
        self.client.login(username="dono", password="senha-segura")
        conflict_start = datetime.combine(self.day, time(10), tzinfo=SAO_PAULO)
        response = self.client.post(
            reverse("scheduling:reschedule", args=[appointment.id]),
            {"date": self.day.isoformat(), "starts_at": conflict_start.isoformat()},
        )
        self.assertContains(response, "não está mais disponível")
        appointment.refresh_from_db()
        self.assertEqual(timezone.localtime(appointment.starts_at).time(), time(9))

        self.client.logout()
        self.client.login(username="outro", password="senha-segura")
        response = self.client.get(reverse("scheduling:reschedule", args=[appointment.id]))
        self.assertEqual(response.status_code, 404)


class LeadTimeTests(DjangoTestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", verbosity=0)
        cls.user = get_user_model().objects.create_user(username="lead", password="senha-segura")
        cls.service = Service.objects.get(name="Corte")
        cls.barber = Barber.objects.get(name="Gustavo")
        cls.day = next_workday()

    def make(self, starts_at):
        appointment = Appointment.objects.create(
            customer=self.user, barber=self.barber, starts_at=starts_at,
            ends_at=starts_at + timedelta(minutes=40), total_cents=5000,
        )
        AppointmentService.objects.create(
            appointment=appointment, service=self.service, service_name=self.service.name,
            price_cents=5000, duration_minutes=40,
        )
        return appointment

    def test_limite_exato_de_antecedencia_e_permitido(self):
        now = datetime(2026, 12, 21, 9, tzinfo=SAO_PAULO)
        self.assertTrue(has_minimum_lead(now + timedelta(hours=2), 120, now=now))
        self.assertFalse(has_minimum_lead(now + timedelta(hours=2) - timedelta(seconds=1), 120, now=now))

    @override_settings(BOOKING_MIN_LEAD_MINUTES=120)
    def test_slots_respeitam_antecedencia_de_agendamento(self):
        now = datetime.combine(self.day, time(7), tzinfo=SAO_PAULO)
        slots = available_slots(self.day, [self.service.id], self.barber.id, now=now)
        self.assertTrue(slots)
        self.assertEqual(slots[0]["starts_at_dt"].time(), time(9))

    @override_settings(CANCEL_MIN_LEAD_MINUTES=60 * 24 * 30)
    def test_cancelamento_bloqueado_dentro_da_antecedencia(self):
        appointment = self.make(datetime.combine(self.day, time(9), tzinfo=SAO_PAULO))
        self.client.login(username="lead", password="senha-segura")
        self.client.post(reverse("scheduling:cancel", args=[appointment.id]), follow=True)
        appointment.refresh_from_db()
        self.assertEqual(appointment.status, Appointment.Status.CONFIRMED)

    @override_settings(RESCHEDULE_MIN_LEAD_MINUTES=60 * 24 * 30)
    def test_remarcacao_bloqueada_dentro_da_antecedencia(self):
        appointment = self.make(datetime.combine(self.day, time(9), tzinfo=SAO_PAULO))
        self.client.login(username="lead", password="senha-segura")
        response = self.client.get(reverse("scheduling:reschedule", args=[appointment.id]))
        self.assertRedirects(response, "/conta/")
