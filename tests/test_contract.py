import json
from datetime import date
from decimal import Decimal

import pytest

from csv_gate.contract import ContractError, load_contract, parse_contract


def base(**over):
    raw = {
        "contract_version": 1,
        "name": "pedidos",
        "columns": [{"name": "id", "type": "integer"}],
    }
    raw.update(over)
    return raw


def problems(raw):
    with pytest.raises(ContractError) as info:
        parse_contract(raw)
    return info.value.problems


def test_contrato_minimo_usa_padroes():
    c = parse_contract(base())
    assert c.dataset.encoding == "utf-8"
    assert c.dataset.delimiter == ","
    assert c.columns[0].required and not c.columns[0].nullable


def test_contrato_completo():
    c = parse_contract(
        base(
            dataset={"encoding": "cp1252", "delimiter": ";", "min_rows": 1, "max_rows": 10},
            columns=[
                {"name": "id", "type": "integer", "unique": True, "min": 1},
                {"name": "valor", "type": "decimal", "min": "0.01", "max_decimal_places": 2},
                {"name": "data", "type": "date", "format": "%d/%m/%Y", "min": "2020-01-01"},
                {"name": "status", "type": "enum", "values": ["a", "b"]},
                {"name": "cod", "type": "string", "pattern": "[A-Z]{3}", "max_length": 3},
            ],
            unique_together=[["id", "cod"]],
        )
    )
    assert c.dataset.delimiter == ";"
    assert c.columns[1].minimum == Decimal("0.01")
    assert c.columns[2].minimum == date(2020, 1, 1)
    assert c.columns[3].values == frozenset({"a", "b"})
    assert c.unique_together == (("id", "cod"),)


@pytest.mark.parametrize(
    "raw, trecho",
    [
        ([], "objeto JSON"),
        (base(contract_version=2), "contract_version"),
        (base(contract_version=True), "contract_version"),
        (base(name="Maiúscula"), "name"),
        (base(extra=1), "chave desconhecida 'extra'"),
        (base(columns=[]), "columns"),
        (base(dataset={"encoding": "ebcdic"}), "dataset.encoding"),
        (base(dataset={"delimiter": "ab"}), "dataset.delimiter"),
        (base(dataset={"delimiter": '"'}), "dataset.delimiter"),
        (base(dataset={"min_rows": 5, "max_rows": 2}), "min_rows"),
        (base(dataset={"max_rows": True}), "max_rows"),
        (base(columns=[{"name": "a", "type": "xml"}]), "type"),
        (base(columns=[{"name": " a", "type": "integer"}]), "name"),
        (base(columns=[{"name": "a", "type": "integer", "pattern": "x"}]), "não se aplica"),
        (base(columns=[{"name": "a", "type": "integer", "foo": 1}]), "chave desconhecida"),
        (base(columns=[{"name": "a", "type": "integer", "min": 5, "max": 1}]), "min não pode"),
        (base(columns=[{"name": "a", "type": "integer", "min": "1"}]), "inteiro"),
        (base(columns=[{"name": "a", "type": "string", "pattern": "("}]), "expressão regular"),
        (base(columns=[{"name": "a", "type": "string", "min_length": 3, "max_length": 1}]), "min_length"),
        (base(columns=[{"name": "a", "type": "date"}]), "format"),
        (base(columns=[{"name": "a", "type": "date", "format": "%d-%m"}]), "format"),
        (base(columns=[{"name": "a", "type": "date", "format": "%d/%m/%Y", "min": "31/12/2020"}]), "min"),
        (base(columns=[{"name": "a", "type": "decimal", "min": "1,5"}]), "decimal com ponto"),
        (base(columns=[{"name": "a", "type": "decimal", "decimal_separator": ";"}]), "decimal_separator"),
        (base(columns=[{"name": "a", "type": "decimal", "thousands_separator": ","}]), "não podem ser iguais"),
        (base(columns=[{"name": "a", "type": "enum", "values": []}]), "values"),
        (base(columns=[{"name": "a", "type": "enum", "values": ["x", "x"]}]), "values"),
        (base(columns=[{"name": "a", "type": "enum", "values": [" x"]}]), "values"),
        (base(columns=[{"name": "a", "type": "integer"}, {"name": "a", "type": "integer"}]), "repetido"),
        (base(unique_together=[["id"]]), "pelo menos duas"),
        (base(unique_together=[["id", "zzz"]]), "inexistente"),
        (base(unique_together=[["id", "id"]]), "repita"),
    ],
)
def test_contratos_invalidos(raw, trecho):
    assert any(trecho in p for p in problems(raw))


def test_lista_todos_os_problemas_de_uma_vez():
    lista = problems(
        base(
            name="X",
            columns=[{"name": "a", "type": "integer", "min": "x"}, {"name": "b", "type": "?"}],
        )
    )
    assert len(lista) >= 3


def test_padrao_de_separadores_acompanha_o_decimal():
    c = parse_contract(base(columns=[{"name": "v", "type": "decimal", "decimal_separator": "."}]))
    assert c.columns[0].thousands_separator == ","


def test_load_calcula_sha_e_rejeita_chave_repetida(tmp_path):
    ok = tmp_path / "c.json"
    ok.write_text(json.dumps(base()), encoding="utf-8")
    assert len(load_contract(ok).sha256) == 64
    dup = tmp_path / "d.json"
    dup.write_text('{"contract_version":1,"contract_version":1}', encoding="utf-8")
    with pytest.raises(ContractError, match="repetida"):
        load_contract(dup)


def test_load_erros_de_arquivo(tmp_path):
    with pytest.raises(ContractError):
        load_contract(tmp_path / "nao_existe.json")
    ruim = tmp_path / "r.json"
    ruim.write_bytes(b"\xff\xfe{")
    with pytest.raises(ContractError, match="JSON inválido"):
        load_contract(ruim)
    grande = tmp_path / "g.json"
    grande.write_bytes(b" " * (1024 * 1024 + 1))
    with pytest.raises(ContractError, match="limite"):
        load_contract(grande)


@pytest.mark.parametrize("padrao", ["(a+)+$", "(a*)*", "(a|b+)+c", "([a-z]+\\.?)+", "(x+){2,}"])
def test_rejeita_repeticao_ilimitada_aninhada(padrao):
    raw = base(columns=[{"name": "s", "type": "string", "pattern": padrao}])
    assert any("ReDoS" in p for p in problems(raw))


@pytest.mark.parametrize(
    "padrao", ["CLI-[0-9]{4}", "[A-Z]+(-[0-9]+)?", "(ab)+", "([a-z]{1,5}\\.)+", "[0-9]+,[0-9]{2}"]
)
def test_aceita_padroes_comuns(padrao):
    parse_contract(base(columns=[{"name": "s", "type": "string", "pattern": padrao}]))
