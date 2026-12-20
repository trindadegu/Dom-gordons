from datetime import date, datetime, time
from unittest import TestCase
from zoneinfo import ZoneInfo

from apps.scheduling.services import SAO_PAULO, WorkingWindow, overlaps, slot_is_available


class SchedulingServiceTests(TestCase):
    def setUp(self):
        self.day = date(2026, 12, 7)
        self.window = WorkingWindow(time(9), time(19), time(12), time(13))

    def test_intervalos_contiguos_nao_sobrepoem(self):
        a = datetime(2026, 12, 7, 10, tzinfo=SAO_PAULO)
        b = datetime(2026, 12, 7, 11, tzinfo=SAO_PAULO)
        self.assertFalse(overlaps(a, b, b, datetime(2026, 12, 7, 12, tzinfo=SAO_PAULO)))

    def test_rejeita_horario_que_atinge_pausa(self):
        self.assertFalse(slot_is_available(self.day, time(11, 40), 40, self.window, []))

    def test_aceita_horario_dentro_do_expediente(self):
        self.assertTrue(slot_is_available(self.day, time(13), 40, self.window, []))

    def test_rejeita_conflito_existente(self):
        booked = [(datetime(2026, 12, 7, 13, 20, tzinfo=SAO_PAULO), datetime(2026, 12, 7, 14, tzinfo=SAO_PAULO))]
        self.assertFalse(slot_is_available(self.day, time(13), 40, self.window, booked))
