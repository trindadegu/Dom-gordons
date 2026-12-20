from django.urls import path

from .views import booking_start, cancel_appointment, reschedule_appointment

app_name = "scheduling"
urlpatterns = [
    path("", booking_start, name="start"),
    path("cancelar/<int:appointment_id>/", cancel_appointment, name="cancel"),
    path("remarcar/<int:appointment_id>/", reschedule_appointment, name="reschedule"),
]
