from decimal import ROUND_HALF_UP, Decimal


def to_cents(value: Decimal) -> int:
    """Converte reais (Decimal) em centavos inteiros, sem erro de ponto flutuante."""
    return int((value * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def format_brl(cents: int | None) -> str | None:
    """12345 -> 'R$ 123,45'  |  123456789 -> 'R$ 1.234.567,89'."""
    if cents is None:
        return None
    sign = "-" if cents < 0 else ""
    reais, centavos = divmod(abs(cents), 100)
    return f"{sign}R$ {reais:,}".replace(",", ".") + f",{centavos:02d}"


def split_cents(total_cents: int, parts: int) -> list[int]:
    """Divide um total em parcelas cuja soma é exatamente o total.

    Os centavos que sobram vão para as primeiras parcelas (como os bancos fazem).
    """
    base, remainder = divmod(total_cents, parts)
    return [base + (1 if i < remainder else 0) for i in range(parts)]
