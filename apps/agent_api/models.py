from django.conf import settings
from django.db import models


class AgentHandoff(models.Model):
    """Pedido de atendimento humano criado pelo agente n8n."""

    class Priority(models.TextChoices):
        LOW = "baixa", "Baixa"
        NORMAL = "normal", "Normal"
        HIGH = "alta", "Alta"

    class Status(models.TextChoices):
        OPEN = "open", "Aberto"
        IN_PROGRESS = "in_progress", "Em atendimento"
        RESOLVED = "resolved", "Resolvido"

    conversation_id = models.CharField(max_length=120, blank=True, db_index=True)
    customer = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="agent_handoffs",
    )
    reason = models.CharField(max_length=120)
    summary = models.TextField(max_length=2000)
    priority = models.CharField(max_length=10, choices=Priority.choices, default=Priority.NORMAL)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.OPEN, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "handoff do agente"
        verbose_name_plural = "handoffs do agente"

    def __str__(self):
        return f"Handoff {self.pk} — {self.reason}"


class AgentIdempotencyKey(models.Model):
    """Impede que retry do n8n crie o mesmo agendamento duas vezes."""

    key = models.CharField(max_length=200, unique=True)
    customer = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="agent_idempotency_keys"
    )
    appointment = models.ForeignKey(
        "scheduling.Appointment", on_delete=models.CASCADE, related_name="agent_idempotency_keys"
    )
    request_fingerprint = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
