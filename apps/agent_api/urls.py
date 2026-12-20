from django.urls import path

from . import views

app_name = "agent_api"

# Rotas exatas chamadas pelas ferramentas HTTP do workflow n8n.
urlpatterns = [
    path("services/", views.services, name="services"),
    path("barbers/", views.barbers, name="barbers"),
    path("business-info/", views.business_info, name="business-info"),
    path("available-slots/", views.available_slots_view, name="available-slots"),
    path("bookings/", views.create_booking, name="create-booking"),
    path("my-appointments/", views.my_appointments, name="my-appointments"),
    path("bookings/cancel/", views.cancel_booking, name="cancel-booking"),
    path("bookings/reschedule/", views.reschedule_booking, name="reschedule-booking"),
    path("handoff/", views.human_handoff, name="handoff"),
]
