"""Manejo de fechas y horas.

Las fechas se guardan en la base de datos en UTC, pero el negocio piensa en su
hora local: el "día" de un reporte o de un cierre de caja empieza y termina a
medianoche local, no a medianoche UTC. Este módulo hace esa conversión.

La zona horaria se define con la variable de entorno ``TIMEZONE``
(por defecto ``America/Mexico_City``).
"""

import os
from datetime import datetime, time, timedelta, timezone
from functools import lru_cache
from zoneinfo import ZoneInfo

DEFAULT_TIMEZONE = "America/Mexico_City"


@lru_cache(maxsize=1)
def get_timezone():
    return ZoneInfo(os.environ.get("TIMEZONE", DEFAULT_TIMEZONE))


def to_local(value):
    """Convierte una fecha guardada en UTC (con o sin zona) a la hora local."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(get_timezone())


def today_local():
    return datetime.now(get_timezone()).date()


def day_bounds_utc(first_day, last_day=None):
    """Devuelve (inicio, fin) en UTC, sin zona, para consultar la base de datos.

    Cubre desde las 00:00 locales de ``first_day`` hasta las 00:00 locales del
    día siguiente a ``last_day``. El fin es exclusivo: usa ``< fin``.
    """
    last_day = last_day or first_day
    tz = get_timezone()

    def to_utc_naive(moment):
        return moment.astimezone(timezone.utc).replace(tzinfo=None)

    start = datetime.combine(first_day, time.min, tzinfo=tz)
    end = datetime.combine(last_day + timedelta(days=1), time.min, tzinfo=tz)
    return to_utc_naive(start), to_utc_naive(end)

