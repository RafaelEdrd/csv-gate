"""Conversores estritos de texto para valor tipado.

Regra geral: nada é corrigido em silêncio. Se o texto não está exatamente no
formato declarado, o conversor levanta ``ValueError`` com um motivo curto. O
motivo nunca repete o valor recebido, para que relatórios não vazem dados.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from functools import lru_cache

# Limite de tamanho para qualquer número ou data: evita custo e ruído com lixo longo.
MAX_TOKEN_LENGTH = 40

# [0-9] e não \d: \d aceitaria dígitos de outros alfabetos (por exemplo, árabe-índicos).
_INTEGER_RE = re.compile(r"-?[0-9]+")
_DATE_DIRECTIVES = ("%d", "%m", "%Y")


def parse_integer(text: str, *, allow_leading_zeros: bool = False) -> int:
    """Inteiro com sinal opcional. Rejeita zeros à esquerda, que denunciam um identificador."""
    if len(text) > MAX_TOKEN_LENGTH:
        raise ValueError("número longo demais")
    if not _INTEGER_RE.fullmatch(text):
        raise ValueError("não é um inteiro")
    digits = text.removeprefix("-")
    if digits == "0" and text.startswith("-"):
        raise ValueError("menos zero não é aceito")
    if not allow_leading_zeros and len(digits) > 1 and digits.startswith("0"):
        raise ValueError("zeros à esquerda: use o tipo string para identificadores")
    return int(text)


@lru_cache(maxsize=32)
def _decimal_pattern(decimal_separator: str, thousands_separator: str | None) -> re.Pattern[str]:
    decimal = re.escape(decimal_separator)
    if thousands_separator:
        thousands = re.escape(thousands_separator)
        # Grupos de exatamente três dígitos: "1.234,56" vale, "12.34,5" e "1.23" não.
        integer = rf"(?:[0-9]{{1,3}}(?:{thousands}[0-9]{{3}})+|[0-9]+)"
    else:
        integer = r"[0-9]+"
    return re.compile(rf"-?{integer}(?:{decimal}[0-9]+)?")


def parse_decimal(
    text: str,
    *,
    decimal_separator: str = ",",
    thousands_separator: str | None = ".",
) -> Decimal:
    """Decimal exato (``Decimal``, nunca ``float``) nos separadores declarados.

    Não aceita símbolo de moeda, espaços, notação científica, NaN nem Infinity.
    """
    if len(text) > MAX_TOKEN_LENGTH:
        raise ValueError("número longo demais")
    if not _decimal_pattern(decimal_separator, thousands_separator).fullmatch(text):
        raise ValueError("não é um decimal no formato declarado")
    normalized = text
    if thousands_separator:
        normalized = normalized.replace(thousands_separator, "")
    normalized = normalized.replace(decimal_separator, ".")
    try:
        return Decimal(normalized)
    except InvalidOperation as error:  # pragma: no cover - o padrão já garante a forma
        raise ValueError("não é um decimal no formato declarado") from error


def decimal_places(value: Decimal) -> int:
    """Quantidade de casas decimais significativas na escrita do valor."""
    exponent = value.as_tuple().exponent
    return max(0, -exponent) if isinstance(exponent, int) else 0


def parse_date(text: str, fmt: str) -> date:
    """Data no formato exato. Rejeita datas impossíveis e escritas sem zero à esquerda."""
    if len(text) > MAX_TOKEN_LENGTH:
        raise ValueError("data longa demais")
    try:
        parsed = datetime.strptime(text, fmt)
    except ValueError as error:
        raise ValueError("data inválida ou fora do formato") from error
    # strptime aceita "1/2/2026" para %d/%m/%Y; a ida e volta exige a escrita exata.
    # Não usa strftime: ele não preenche o ano com zeros em todas as plataformas.
    exact = (
        fmt.replace("%d", f"{parsed.day:02d}")
        .replace("%m", f"{parsed.month:02d}")
        .replace("%Y", f"{parsed.year:04d}")
    )
    if exact != text:
        raise ValueError("data fora do formato exato")
    return parsed.date()


def parse_iso_date(text: str) -> date:
    """Data ISO (AAAA-MM-DD), usada nos limites do contrato."""
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", text):
        raise ValueError("use AAAA-MM-DD")
    try:
        return date.fromisoformat(text)
    except ValueError as error:
        raise ValueError("data inválida") from error


def check_date_format(fmt: str) -> None:
    """Valida o formato de data do contrato: cada diretiva uma vez, só separadores simples."""
    for directive in _DATE_DIRECTIVES:
        if fmt.count(directive) != 1:
            raise ValueError(f"o formato deve conter {directive} exatamente uma vez")
    remainder = fmt
    for directive in _DATE_DIRECTIVES:
        remainder = remainder.replace(directive, "")
    if "%" in remainder or any(char.isalnum() for char in remainder):
        raise ValueError("o formato aceita apenas %d, %m, %Y e separadores simples")
