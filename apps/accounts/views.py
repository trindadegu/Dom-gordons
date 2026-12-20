from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView, LogoutView
from django.shortcuts import redirect, render
from django.utils import timezone

from apps.scheduling.models import Appointment
from .forms import CustomerProfileForm, SignUpForm
from .models import CustomerProfile


class AccountLoginView(LoginView):
    template_name = "accounts/login.html"
    redirect_authenticated_user = True


class AccountLogoutView(LogoutView):
    next_page = "/"


def signup(request):
    if request.user.is_authenticated:
        return redirect("accounts:account")
    form = SignUpForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        CustomerProfile.objects.get_or_create(user=user, defaults={"display_name": user.first_name})
        login(request, user)
        messages.success(request, "Cadastro concluído. Agora você pode confirmar seu horário.")
        return redirect("accounts:account")
    return render(request, "accounts/signup.html", {"form": form})


@login_required
def account(request):
    profile, _ = CustomerProfile.objects.get_or_create(
        user=request.user, defaults={"display_name": request.user.first_name}
    )
    profile_form = CustomerProfileForm(request.POST or None, instance=profile)
    if request.method == "POST" and request.POST.get("action") == "profile":
        if profile_form.is_valid():
            profile_form.save()
            messages.success(request, "Perfil atualizado.")
            return redirect("accounts:account")
        messages.error(request, "Confira os dados do perfil.")
    now = timezone.now()
    appointments = (
        Appointment.objects.filter(customer=request.user)
        .select_related("barber")
        .prefetch_related("services")
    )
    upcoming = appointments.filter(
        status=Appointment.Status.CONFIRMED, starts_at__gt=now
    ).order_by("starts_at")
    history = appointments.exclude(
        status=Appointment.Status.CONFIRMED, starts_at__gt=now
    ).order_by("-starts_at")
    return render(request, "accounts/account.html", {
        # Mantido para compatibilidade com testes/consumidores existentes.
        "appointments": appointments.order_by("-starts_at"),
        "upcoming_appointments": upcoming,
        "history_appointments": history,
        "now": now,
        "profile": profile,
        "profile_form": profile_form,
    })
