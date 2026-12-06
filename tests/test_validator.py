import pytest

from csv_gate.contract import parse_contract
from csv_gate.validator import validate_file


def contract(**over):
    raw = {
        "contract_version": 1,
        "name": "pedidos",
        "dataset": {"delimiter": ";"},
        "columns": [
            {"name": "id", "type": "integer", "unique": True, "min": 1},
            {"name": "valor", "type": "decimal", "min": "0.01", "max_decimal_places": 2},
            {"name": "data", "type": "date", "format": "%d/%m/%Y"},
            {"name": "status", "type": "enum", "values": ["novo", "pago"]},
            {"name": "obs", "type": "string", "nullable": True, "max_length": 10},
        ],
    }
    raw.update(over)
    return parse_contract(raw)


def run(tmp_path, content, c=None, raw=False, **kw):
    f = tmp_path / "d.csv"
    f.write_bytes(content if raw else content.encode("utf-8"))
    return validate_file(f, c or contract(), **kw)


HEAD = "id;valor;data;status;obs\n"


def codes(r):
    return dict(r.by_code)


def test_arquivo_valido(tmp_path):
    r = run(tmp_path, HEAD + "1;10,50;05/12/2026;novo;\n2;1.234,00;06/12/2026;pago;ok\n")
    assert r.valid and r.rows_checked == 2 and len(r.input_sha256) == 64


def test_aceita_crlf_e_aspas_com_delimitador(tmp_path):
    r = run(tmp_path, HEAD.replace("\n", "\r\n") + '1;10,50;05/12/2026;novo;"a;b"\r\n')
    assert r.valid


@pytest.mark.parametrize(
    "linha, codigo",
    [
        ("0;10,50;05/12/2026;novo;", "range"),
        ("x;10,50;05/12/2026;novo;", "type"),
        ("1;10.50;05/12/2026;novo;", "type"),
        ("1;10,555;05/12/2026;novo;", "type"),
        ("1;0,00;05/12/2026;novo;", "range"),
        ("1;10,50;31/02/2026;novo;", "type"),
        ("1;10,50;2026-12-05;novo;", "type"),
        ("1;10,50;05/12/2026;NOVO;", "enum"),
        ("1;10,50;05/12/2026;novo;texto longo demais", "length"),
        ("1;10,50;05/12/2026;;", "empty"),
        (" 1;10,50;05/12/2026;novo;", "whitespace"),
        ("1;10,50;05/12/2026;novo", "row_shape"),
        ("1;10,50;05/12/2026;novo;;x", "row_shape"),
    ],
)
def test_violacoes_por_linha(tmp_path, linha, codigo):
    r = run(tmp_path, HEAD + linha + "\n")
    assert codes(r) == {codigo: 1}
    assert r.violations[0].line == 2


def test_unique_e_unique_together(tmp_path):
    c = contract(unique_together=[["data", "status"]])
    r = run(tmp_path, HEAD + "1;1,00;05/12/2026;novo;\n1;1,00;05/12/2026;novo;\n", c)
    assert codes(r) == {"unique": 1, "unique_together": 1}


def test_valor_invalido_nao_entra_na_unicidade_da_propria_coluna(tmp_path):
    r = run(tmp_path, HEAD + "x;1,00;05/12/2026;novo;\nx;1,00;05/12/2026;novo;\n")
    assert codes(r) == {"type": 2}


def test_unicidade_vale_por_coluna_mesmo_com_outra_coluna_invalida(tmp_path):
    r = run(tmp_path, HEAD + "1;x;05/12/2026;novo;\n1;1,00;05/12/2026;novo;\n")
    assert codes(r) == {"type": 1, "unique": 1}


def test_linha_em_branco_e_numero_de_linha_com_campo_multilinha(tmp_path):
    r = run(tmp_path, HEAD + '1;1,00;05/12/2026;novo;"a\nb"\n\n3;x;05/12/2026;novo;\n')
    assert r.violations[0].code == "blank_line" and r.violations[0].line == 4
    assert r.violations[1].line == 5


def test_cabecalho(tmp_path):
    assert codes(run(tmp_path, "id;valor;data;obs\n")) == {"header_missing": 1}
    assert codes(run(tmp_path, HEAD.strip() + ";extra\n")) == {"header_unexpected": 1}
    assert "header_duplicate" in codes(run(tmp_path, "id;id;valor;data;status;obs\n"))
    assert codes(run(tmp_path, "")) == {"empty": 1}


def test_colunas_extras_permitidas_e_opcional_ausente(tmp_path):
    c = contract(
        dataset={"delimiter": ";", "allow_extra_columns": True},
        columns=[{"name": "id", "type": "integer"}, {"name": "x", "type": "string", "required": False}],
    )
    assert run(tmp_path, "id;qualquer\n1;a\n", c).valid


def test_bom_encoding_e_nulos(tmp_path):
    # O BOM não é engolido: aparece como violação própria (e deforma o 1º nome de coluna).
    assert codes(run(tmp_path, b"\xef\xbb\xbf" + HEAD.encode(), raw=True))["bom"] == 1
    assert codes(run(tmp_path, b"id;valor\n\xff\n", raw=True)) == {"encoding": 1}
    assert codes(run(tmp_path, b"id;valor\n1\x00;2\n", raw=True)) == {"encoding": 1}


def test_utf8_sig_declarado_aceita_bom(tmp_path):
    c = contract(dataset={"delimiter": ";", "encoding": "utf-8-sig"})
    assert run(tmp_path, b"\xef\xbb\xbf" + (HEAD + "1;1,00;05/12/2026;novo;\n").encode(), c, raw=True).valid


def test_sintaxe_csv_invalida(tmp_path):
    r = run(tmp_path, HEAD + '1;1,00;05/12/2026;"novo"x;\n')
    assert codes(r) == {"csv_syntax": 1}


def test_limites_de_linhas_e_bytes(tmp_path):
    c = contract(dataset={"delimiter": ";", "min_rows": 2, "max_rows": 2, "max_bytes": 120})
    assert codes(run(tmp_path, HEAD + "1;1,00;05/12/2026;novo;\n", c)) == {"min_rows": 1}
    corpo = HEAD + "".join(f"{i};1,00;05/12/2026;novo;\n" for i in range(1, 4))
    assert "max_rows" in codes(run(tmp_path, corpo, c))
    r = run(tmp_path, HEAD + "x" * 200, c)
    assert codes(r) == {"max_bytes": 1} and r.input_sha256


def test_trunca_lista_mas_conta_tudo(tmp_path):
    corpo = HEAD + "".join("x;1,00;05/12/2026;novo;\n" for _ in range(50))
    r = run(tmp_path, corpo, max_violations=5)
    assert r.violation_count == 50 and len(r.violations) == 5 and r.truncated


def test_valores_so_aparecem_com_opt_in_e_sao_cortados(tmp_path):
    corpo = HEAD + "x" * 100 + ";1,00;05/12/2026;novo;\n"
    assert run(tmp_path, corpo).violations[0].value is None
    v = run(tmp_path, corpo, show_values=True).violations[0].value
    assert v is not None and len(v) == 60


def test_campo_gigante_vira_erro_de_sintaxe(tmp_path):
    r = run(tmp_path, HEAD + "1;" + "9" * (2 * 1024 * 1024) + ";05/12/2026;novo;\n")
    assert not r.valid


def test_arquivo_inexistente_e_erro_tecnico(tmp_path):
    with pytest.raises(OSError):
        validate_file(tmp_path / "nada.csv", contract())


def test_pattern_exige_correspondencia_completa(tmp_path):
    c = contract(
        columns=[{"name": "cod", "type": "string", "pattern": "[A-Z]{3}"}],
        dataset={"delimiter": ";"},
    )
    assert run(tmp_path, "cod\nABC\n", c).valid
    assert codes(run(tmp_path, "cod\nABCD\n", c)) == {"pattern": 1}
    assert codes(run(tmp_path, "cod\nxABC\n", c)) == {"pattern": 1}


def test_min_rows_aceita_exatamente_o_minimo(tmp_path):
    c = contract(dataset={"delimiter": ";", "min_rows": 2})
    um = HEAD + "1;1,00;05/12/2026;novo;\n"
    assert codes(run(tmp_path, um, c)) == {"min_rows": 1}
    assert run(tmp_path, um + "2;1,00;05/12/2026;novo;\n", c).valid


def test_espacos_nas_pontas_so_com_permissao_explicita(tmp_path):
    texto = {"name": "t", "type": "string", "pattern": " x "}
    sem = contract(columns=[texto], dataset={"delimiter": ";"})
    com = contract(columns=[{**texto, "allow_surrounding_whitespace": True}], dataset={"delimiter": ";"})
    assert codes(run(tmp_path, "t\n x \n", sem)) == {"whitespace": 1}
    assert run(tmp_path, "t\n x \n", com).valid
