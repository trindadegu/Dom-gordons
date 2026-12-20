from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("catalog", "0003_barber_user")]
    operations = [
        migrations.AddField(
            model_name="barber",
            name="whatsapp",
            field=models.CharField(
                blank=True,
                help_text="WhatsApp do barbeiro com DDI e DDD. Vazio usa BUSINESS_WHATSAPP.",
                max_length=32,
            ),
        ),
    ]
