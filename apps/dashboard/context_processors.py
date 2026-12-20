from .permissions import can_access_barber_panel


def barber_panel_access(request):
    return {"can_access_barber_panel": can_access_barber_panel(request.user)}
