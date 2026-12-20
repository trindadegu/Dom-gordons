from django.urls import path

from . import views

app_name = "dashboard"
urlpatterns = [
    path("", views.panel, name="panel"),
    path("agendamento/<int:appointment_id>/acao/", views.appointment_action, name="appointment_action"),
    path("bloqueio/", views.create_block, name="create_block"),
    path("bloqueio/<int:block_id>/remover/", views.delete_block, name="delete_block"),
    path("handoff/<int:handoff_id>/", views.handoff_action, name="handoff_action"),
]
