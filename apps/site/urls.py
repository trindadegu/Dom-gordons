from django.urls import path

from .chat import chat_message
from .views import home

app_name = "site"
urlpatterns = [
    path("", home, name="home"),
    path("chat/mensagem/", chat_message, name="chat_message"),
]
