BARBER_GROUP = "Barbeiros"


def can_access_barber_panel(user):
    if not user.is_authenticated:
        return False
    return bool(
        user.is_staff
        or user.is_superuser
        or hasattr(user, "barber_profile")
        or user.groups.filter(name=BARBER_GROUP).exists()
    )
