from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", include("apps.accounts.urls")),
    path("", include("apps.site.urls")),
    path("agendar/", include("apps.scheduling.urls")),
    path("painel/", include("apps.dashboard.urls")),
    path("api/agente/v1/", include("apps.agent_api.urls")),
]
