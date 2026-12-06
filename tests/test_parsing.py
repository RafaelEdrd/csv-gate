from datetime import date
from decimal import Decimal

import pytest

from csv_gate.parsing import (
    check_date_format,
    decimal_places,
    parse_date,
    parse_decimal,
    parse_integer,
    parse_iso_date,
)

# ---------- inteiros ----------


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [("0", 0), ("7", 7), ("-12", -12), ("1234567", 1234567)],
)
def test_inteiro_valido(texto, esperado):
    assert parse_integer(texto) == esperado


@pytest.mark.parametrize(
    "texto",
    ["", " 1", "1 ", "1.0", "1,0", "+1", "--1", "1e3", "abc", "١٢٣", "0x10", "-0"],
)
def test_inteiro_invalido(texto):
    with pytest.raises(ValueError):
        parse_integer(texto)


def test_inteiro_rejeita_zero_a_esquerda_por_padrao():
    with pytest.raises(ValueError, match="string"):
        parse_integer("00123")
    assert parse_integer("00123", allow_leading_zeros=True) == 123


def test_inteiro_muito_longo_e_recusado_sem_converter():
    with pytest.raises(ValueError, match="longo"):
        parse_integer("9" * 5000)


# ---------- decimais no formato brasileiro ----------


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("0", Decimal("0")),
        ("1234", Decimal("1234")),
        ("1234,5", Decimal("1234.5")),
        ("1.234,56", Decimal("1234.56")),
        ("12.345.678,90", Decimal("12345678.90")),
        ("999,999", Decimal("999.999")),
        ("-1.234,56", Decimal("-1234.56")),
        ("0,01", Decimal("0.01")),
    ],
)
def test_decimal_brasileiro_valido(texto, esperado):
    assert parse_decimal(texto) == esperado


@pytest.mark.parametrize(
    "texto",
    [
        "",
        "1.234.56",  # ponto como decimal onde o contrato diz vírgula
        "1.23",  # grupo de milhar com dois dígitos
        "12.34,5",  # milhar fora de posição
        "1234.56",  # ponto decimal americano
        "1.234,",  # vírgula sem casas
        ",5",  # sem parte inteira
        "R$ 10,00",
        "10,00 ",
        " 10,00",
        "1e3",
        "NaN",
        "Infinity",
        "1,2,3",
        "--1,0",
        "１２３",  # algarismos de largura total
    ],
)
def test_decimal_brasileiro_invalido(texto):
    with pytest.raises(ValueError):
        parse_decimal(texto)


def test_decimal_ponto_com_tres_digitos_e_milhar_nao_decimal():
    # Ambiguidade inerente ao formato, resolvida pelo contrato: "1.234" é mil duzentos e trinta e quatro.
    assert parse_decimal("1.234") == Decimal("1234")


def test_decimal_formato_americano_quando_declarado():
    valor = parse_decimal("1,234.56", decimal_separator=".", thousands_separator=",")
    assert valor == Decimal("1234.56")


def test_decimal_sem_separador_de_milhar():
    assert parse_decimal("1234,56", thousands_separator=None) == Decimal("1234.56")
    with pytest.raises(ValueError):
        parse_decimal("1.234,56", thousands_separator=None)


def test_decimal_e_exato_nao_ponto_flutuante():
    assert parse_decimal("0,1") + parse_decimal("0,2") == Decimal("0.3")


def test_casas_decimais():
    assert decimal_places(parse_decimal("10")) == 0
    assert decimal_places(parse_decimal("10,50")) == 2
    assert decimal_places(parse_decimal("1.000,125")) == 3


# ---------- datas ----------


def test_data_valida():
    assert parse_date("31/12/2026", "%d/%m/%Y") == date(2026, 12, 31)
    assert parse_date("29/02/2028", "%d/%m/%Y") == date(2028, 2, 29)


@pytest.mark.parametrize(
    "texto",
    [
        "31/02/2026",  # dia inexistente
        "29/02/2027",  # não é bissexto
        "00/01/2026",
        "01/13/2026",  # dia/mês invertidos
        "1/2/2026",  # sem zero à esquerda: strptime aceitaria
        "01/02/26",  # ano de dois dígitos
        "2026-02-01",  # formato diferente
        "01/02/2026 ",
        "",
        "ab/cd/efgh",
    ],
)
def test_data_invalida(texto):
    with pytest.raises(ValueError):
        parse_date(texto, "%d/%m/%Y")


def test_data_iso_nos_limites_do_contrato():
    assert parse_iso_date("2026-01-31") == date(2026, 1, 31)
    for ruim in ["2026-1-31", "31/01/2026", "20260131", "2026-02-30"]:
        with pytest.raises(ValueError):
            parse_iso_date(ruim)


@pytest.mark.parametrize("formato", ["%d/%m/%Y", "%Y-%m-%d", "%d.%m.%Y", "%d-%m-%Y"])
def test_formatos_de_data_aceitos_no_contrato(formato):
    check_date_format(formato)


@pytest.mark.parametrize(
    "formato",
    ["%d/%m/%y", "%d/%m", "%d/%d/%Y", "%d/%B/%Y", "dia %d/%m/%Y", "%d/%m/%Y %H", "%d/%m/%Y%%"],
)
def test_formatos_de_data_recusados_no_contrato(formato):
    with pytest.raises(ValueError):
        check_date_format(formato)


def test_data_com_ano_de_menos_de_quatro_digitos_e_aceita_com_zeros():
    from datetime import date

    from csv_gate.parsing import parse_date

    assert parse_date("05/12/0026", "%d/%m/%Y") == date(26, 12, 5)
    with __import__("pytest").raises(ValueError):
        parse_date("05/12/26", "%d/%m/%Y")
