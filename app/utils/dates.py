import calendar
from datetime import date, datetime
from zoneinfo import ZoneInfo

from app.core.config import settings
from app.services.errors import InvalidMonthError


def today_local() -> date:
    """Data de hoje no fuso configurado (America/Sao_Paulo por padrão)."""
    return datetime.now(ZoneInfo(settings.default_timezone)).date()


def parse_month(value: str) -> date:
    """'2026-11' -> date(2026, 11, 1). Levanta InvalidMonthError (HTTP 422) se for inválido."""
    try:
        parsed = datetime.strptime(value.strip(), "%Y-%m")
    except ValueError as exc:
        raise InvalidMonthError("Use o formato AAAA-MM, por exemplo 2026-11.") from exc
    return date(parsed.year, parsed.month, 1)


def month_bounds(first_day: date) -> tuple[date, date]:
    """Retorna (primeiro dia do mês, primeiro dia do mês seguinte)."""
    return first_day, add_months(first_day, 1).replace(day=1)


def add_months(value: date, months: int) -> date:
    """Soma meses mantendo o dia (31/01 + 1 mês = 28/02 ou 29/02)."""
    index = value.year * 12 + (value.month - 1) + months
    year, month = divmod(index, 12)
    month += 1
    day = min(value.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def month_label(value: date) -> str:
    return value.strftime("%Y-%m")
