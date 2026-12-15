from datetime import date, datetime

from timeutils import day_bounds_utc, to_local


def test_la_noche_local_se_guarda_como_dia_siguiente_en_utc():
    # 20:30 del 14 de diciembre en Ciudad de México (UTC-6) son las 02:30 UTC del 15
    guardado_en_utc = datetime(2026, 12, 15, 2, 30)

    local = to_local(guardado_en_utc)

    assert local.strftime("%d/%m/%Y %H:%M") == "14/12/2026 20:30"


def test_un_dia_local_empieza_a_las_6_am_utc():
    inicio, fin = day_bounds_utc(date(2026, 12, 14))

    assert inicio == datetime(2026, 12, 14, 6, 0)
    assert fin == datetime(2026, 12, 15, 6, 0)


def test_rango_de_varios_dias():
    inicio, fin = day_bounds_utc(date(2026, 12, 10), date(2026, 12, 14))

    assert inicio == datetime(2026, 12, 10, 6, 0)
    assert fin == datetime(2026, 12, 15, 6, 0)
