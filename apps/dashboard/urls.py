from django.urls import path

from .views import panel

app_name = "dashboard"
urlpatterns = [path("", panel, name="panel")]
