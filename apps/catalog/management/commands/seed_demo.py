from datetime import time

from django.core.management.base import BaseCommand

from apps.catalog.models import Barber, BarberService, Service, WorkingHours


SERVICES = [
    ("Corte", 5000, 40, "Cabelo"),
    ("Barba", 4000, 40, "Barba"),
    ("Corte & Barba", 8000, 40, "Combos"),
    ("Corte & Botox", 11000, 40, "Combos"),
    ("Corte & Progressiva", 12000, 40, "Combos"),
    ("Corte & Luzes", 17000, 40, "Combos"),
    ("Corte & Relaxamento", 8000, 40, "Combos"),
    ("Progressiva", 8000, 40, "Química"),
    ("Botox", 6000, 40, "Tratamentos"),
    ("Luzes", 12000, 40, "Química"),
    ("Corte & Sobrancelha", 6500, 40, "Combos"),
    ("Penteado", 2000, 10, "Finalização"),
    ("Corte, Barba & Botox", 14000, 40, "Combos"),
    ("Corte, Barba & Progressiva", 15000, 40, "Combos"),
    ("Relaxamento", 3000, 10, "Química"),
    ("Limpeza de Pele", 2000, 10, "Tratamentos"),
    ("Corte & Hidratação", 7000, 40, "Combos"),
]


class Command(BaseCommand):
    help = "Cria o catálogo e expediente demonstrativos da Dom Gordons sem duplicar registros."

    def handle(self, *args, **options):
        services = []
        for name, price_cents, duration_minutes, category in SERVICES:
            service, _ = Service.objects.update_or_create(name=name, defaults={
                "price_cents": price_cents, "duration_minutes": duration_minutes,
                "category": category, "active": True,
            })
            services.append(service)
        barbers = [Barber.objects.get_or_create(name=name, defaults={"active": True})[0] for name in ("Gustavo", "Claudinho")]
        for barber in barbers:
            for service in services:
                BarberService.objects.get_or_create(barber=barber, service=service)
            for weekday in range(6):
                WorkingHours.objects.update_or_create(barber=barber, weekday=weekday, defaults={
                    "opens_at": time(9), "closes_at": time(19),
                    "break_start": time(12), "break_end": time(13), "is_open": True,
                })
            WorkingHours.objects.update_or_create(barber=barber, weekday=6, defaults={
                "opens_at": time(9), "closes_at": time(19), "is_open": False,
            })
        self.stdout.write(self.style.SUCCESS(f"Catálogo carregado: {len(services)} serviços e {len(barbers)} profissionais."))
        self.stdout.write("O expediente de segunda a sábado, 09:00–19:00, é demonstrativo e deve ser confirmado antes de uso real.")
