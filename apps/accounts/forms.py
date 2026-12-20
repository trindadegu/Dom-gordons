import re

from django import forms
from django.contrib.auth import get_user_model

User = get_user_model()


class SignUpForm(forms.ModelForm):
    password = forms.CharField(widget=forms.PasswordInput, min_length=8, label="Senha")
    password_confirmation = forms.CharField(widget=forms.PasswordInput, label="Confirme a senha")

    class Meta:
        model = User
        fields = ["first_name", "email", "username"]
        labels = {"first_name": "Nome", "email": "E-mail", "username": "Usuário"}

    def clean(self):
        data = super().clean()
        if data.get("password") != data.get("password_confirmation"):
            raise forms.ValidationError("As senhas precisam ser iguais.")
        return data

    def save(self, commit=True):
        user = super().save(commit=False)
        user.set_password(self.cleaned_data["password"])
        if commit:
            user.save()
        return user


from .models import CustomerProfile


class CustomerProfileForm(forms.ModelForm):
    class Meta:
        model = CustomerProfile
        fields = ["display_name", "phone"]
        labels = {"display_name": "Nome de exibição", "phone": "Telefone (opcional)"}
        help_texts = {"phone": "Ex.: (11) 98765-4321. Usado apenas para contato sobre agendamentos."}
        widgets = {
            "display_name": forms.TextInput(attrs={"autocomplete": "name", "placeholder": "Como você quer ser chamado"}),
            "phone": forms.TextInput(attrs={"autocomplete": "tel", "inputmode": "tel", "placeholder": "(11) 98765-4321"}),
        }

    def clean_display_name(self):
        return " ".join(self.cleaned_data.get("display_name", "").split())

    def clean_phone(self):
        phone = self.cleaned_data.get("phone", "").strip()
        if not phone:
            return ""
        digits = re.sub(r"\D", "", phone)
        if digits.startswith("55") and len(digits) in {12, 13}:
            digits = digits[2:]
        if len(digits) not in {10, 11}:
            raise forms.ValidationError("Informe um telefone brasileiro com DDD, ou deixe o campo vazio.")
        ddd, number = digits[:2], digits[2:]
        if not (11 <= int(ddd) <= 99):
            raise forms.ValidationError("Confira o DDD do telefone.")
        if len(number) == 9 and not number.startswith("9"):
            raise forms.ValidationError("Celular com 9 dígitos deve começar com 9.")
        return phone
