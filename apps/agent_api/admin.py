from django.contrib import admin

from .models import AgentHandoff


@admin.register(AgentHandoff)
class AgentHandoffAdmin(admin.ModelAdmin):
    list_display = ("id", "created_at", "priority", "status", "reason", "customer", "conversation_id")
    list_filter = ("status", "priority", "created_at")
    search_fields = ("reason", "summary", "conversation_id", "customer__username", "customer__email")
    readonly_fields = ("created_at", "updated_at")
