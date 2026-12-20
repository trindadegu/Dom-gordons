"""Cria/atualiza o usuário genérico da equipe (painel do barbeiro).

A senha NUNCA fica no código/repo: vem da variável de ambiente
BARBER_GENERIC_PASSWORD no ambiente onde o comando roda. Exemplo:

    BARBER_GENERIC_PASSWORD='...' python manage.py create_generic_barber

Login no site: usuário/e-mail barbeiro@gmail.com + essa senha.
Rodar de novo atualiza a senha para o valor atual da variável.
"""

import os

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management.base import BaseCommand, CommandError

from apps.dashboard.permissions import BARBER_GROUP


class Command(BaseCommand):
    help = "Cria/atualiza barbeiro@gmail.com (grupo Barbeiros) com senha de BARBER_GENERIC_PASSWORD."

    def add_arguments(self, parser):
        parser.add_argument("--email", default="barbeiro@gmail.com")

    def handle(self, *args, **options):
        password = os.environ.get("BARBER_GENERIC_PASSWORD", "")
        if not password:
            raise CommandError(
                "Defina BARBER_GENERIC_PASSWORD no ambiente (nunca no código) e rode de novo."
            )
        if len(password) < 8:
            raise CommandError("BARBER_GENERIC_PASSWORD precisa ter pelo menos 8 caracteres.")
        email = options["email"].strip().lower()
        user_model = get_user_model()
        user, created = user_model.objects.get_or_create(
            username=email, defaults={"email": email, "first_name": "Barbeiro"}
        )
        user.email = email
        user.is_active = True
        user.is_staff = False
        user.is_superuser = False
        user.set_password(password)
        user.save()
        group, _ = Group.objects.get_or_create(name=BARBER_GROUP)
        user.groups.add(group)
        action = "criado" if created else "atualizado"
        self.stdout.write(self.style.SUCCESS(
            f"Usuário genérico {action}: {email} (grupo {BARBER_GROUP}). "
            "Acesse /entrar/ e depois /painel/."
        ))
