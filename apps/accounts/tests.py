from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.catalog.models import Barber, Service
from apps.scheduling.models import Appointment
from datetime import timedelta
from django.utils import timezone


class AccountFlowTests(TestCase):
    def test_cadastro_cria_usuario_e_login(self):
        response = self.client.post("/cadastro/", {
            "first_name": "Cliente", "email": "cliente@example.com", "username": "cliente",
            "password": "senha-segura-123", "password_confirmation": "senha-segura-123",
        })
        self.assertRedirects(response, "/conta/")
        self.assertTrue(get_user_model().objects.filter(username="cliente").exists())

    def test_conta_exige_autenticacao(self):
        response = self.client.get("/conta/")
        self.assertRedirects(response, "/entrar/?next=/conta/")

    def test_cliente_visualiza_apenas_proprios_agendamentos(self):
        first = get_user_model().objects.create_user(username="first", password="password123")
        second = get_user_model().objects.create_user(username="second", password="password123")
        barber = Barber.objects.create(name="Gustavo")
        appointment = Appointment.objects.create(customer=first, barber=barber,
            starts_at=timezone.now() + timedelta(days=2), ends_at=timezone.now() + timedelta(days=2, minutes=40), total_cents=5000)
        self.client.login(username="second", password="password123")
        response = self.client.get("/conta/")
        self.assertEqual(response.context["appointments"].count(), 0)


    def test_conta_separa_proximos_e_historico(self):
        user = get_user_model().objects.create_user(username="agenda", password="senha-segura")
        barber = Barber.objects.create(name="Claudinho")
        future = timezone.now() + timedelta(days=2)
        past = timezone.now() - timedelta(days=2)
        Appointment.objects.create(customer=user, barber=barber, starts_at=future,
            ends_at=future + timedelta(minutes=40), total_cents=5000)
        Appointment.objects.create(customer=user, barber=barber, starts_at=past,
            ends_at=past + timedelta(minutes=40), total_cents=5000,
            status=Appointment.Status.COMPLETED)
        self.client.login(username="agenda", password="senha-segura")
        response = self.client.get("/conta/")
        self.assertEqual(response.context["upcoming_appointments"].count(), 1)
        self.assertEqual(response.context["history_appointments"].count(), 1)
        self.assertContains(response, "Próximos agendamentos")
        self.assertContains(response, "Histórico")


class ProfileAndPasswordTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="perfil", email="perfil@example.com", password="senha-antiga-123", first_name="Cliente"
        )
        self.other = get_user_model().objects.create_user(
            username="outro-perfil", email="outro@example.com", password="senha-outro-123"
        )

    def test_perfil_atualiza_apenas_usuario_autenticado(self):
        self.client.login(username="perfil", password="senha-antiga-123")
        response = self.client.post("/conta/", {
            "action": "profile", "display_name": "Cliente Demo", "phone": "(11) 98765-4321",
        })
        self.assertRedirects(response, "/conta/")
        self.user.refresh_from_db()
        self.assertEqual(self.user.customer_profile.display_name, "Cliente Demo")
        self.assertEqual(self.user.customer_profile.phone, "(11) 98765-4321")
        self.assertFalse(hasattr(self.other, "customer_profile"))

    def test_perfil_rejeita_telefone_invalido_e_aceita_vazio(self):
        self.client.login(username="perfil", password="senha-antiga-123")
        response = self.client.post("/conta/", {
            "action": "profile", "display_name": "Cliente", "phone": "123",
        })
        self.assertContains(response, "telefone brasileiro com DDD")
        response = self.client.post("/conta/", {
            "action": "profile", "display_name": "Cliente", "phone": "",
        })
        self.assertRedirects(response, "/conta/")

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_recuperacao_de_senha_envia_link_e_redefine(self):
        response = self.client.post(reverse("accounts:password_reset"), {"email": "perfil@example.com"})
        self.assertRedirects(response, reverse("accounts:password_reset_done"))
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("/redefinir-senha/", mail.outbox[0].body)

    def test_alteracao_de_senha_exige_login_e_atualiza(self):
        self.assertRedirects(
            self.client.get(reverse("accounts:password_change")),
            "/entrar/?next=/conta/alterar-senha/",
        )
        self.client.login(username="perfil", password="senha-antiga-123")
        response = self.client.post(reverse("accounts:password_change"), {
            "old_password": "senha-antiga-123",
            "new_password1": "senha-nova-forte-456",
            "new_password2": "senha-nova-forte-456",
        })
        self.assertRedirects(response, reverse("accounts:password_change_done"))
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("senha-nova-forte-456"))
