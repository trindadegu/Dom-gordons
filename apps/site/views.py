from itertools import groupby

from django.shortcuts import render

from apps.catalog.models import Barber, Service


ADDRESS = "R. Caiçara do Rio do Vento, 322 - Parque Cisper"


def home(request):
    services = list(
        Service.objects.filter(active=True).order_by("category", "price_cents", "name")
    )
    service_groups = [
        {"category": category or "Serviços", "services": list(items)}
        for category, items in groupby(services, key=lambda item: item.category or "Serviços")
    ]
    barbers = (
        Barber.objects.filter(active=True)
        .prefetch_related("services")
        .order_by("name")
    )
    return render(request, "site/home.html", {
        "address": ADDRESS,
        "services": services,
        "service_groups": service_groups,
        "barbers": barbers,
    })
