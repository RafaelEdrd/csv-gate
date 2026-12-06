import json

import pytest

from csv_gate.cli import main

CONTRATO = {
    "contract_version": 1,
    "name": "pedidos",
    "dataset": {"delimiter": ";"},
    "columns": [
        {"name": "id", "type": "integer", "unique": True},
        {"name": "valor", "type": "decimal"},
    ],
}


@pytest.fixture
def arquivos(tmp_path):
    (tmp_path / "c.json").write_text(json.dumps(CONTRATO), encoding="utf-8")
    (tmp_path / "ok.csv").write_text("id;valor\n1;1,50\n2;2,00\n", encoding="utf-8")
    (tmp_path / "ruim.csv").write_text("id;valor\n1;1,50\n1;abc\n", encoding="utf-8")
    return tmp_path


def run(capsys, *args):
    code = main([str(a) for a in args])
    out = capsys.readouterr()
    return code, out.out, out.err


def test_valido_sai_com_0(arquivos, capsys):
    code, out, _ = run(capsys, "validate", arquivos / "ok.csv", "--contract", arquivos / "c.json")
    assert code == 0 and out.startswith("VÁLIDO")


def test_invalido_sai_com_1_e_lista(arquivos, capsys):
    code, out, _ = run(capsys, "validate", arquivos / "ruim.csv", "--contract", arquivos / "c.json")
    assert code == 1 and "linha 3 [valor]: type" in out and "unique" in out


def test_json_e_deterministico_e_sem_caminho_absoluto(arquivos, capsys):
    args = ("validate", arquivos / "ruim.csv", "--contract", arquivos / "c.json", "--format", "json")
    _, a, _ = run(capsys, *args)
    _, b, _ = run(capsys, *args)
    assert a == b
    dados = json.loads(a)
    assert dados["input"]["file"] == "ruim.csv" and str(arquivos) not in a
    assert "value" not in a


def test_show_values_e_opt_in(arquivos, capsys):
    _, out, _ = run(capsys, "validate", arquivos / "ruim.csv", "--contract", arquivos / "c.json", "--show-values")
    assert "'abc'" in out


def test_report_nao_sobrescreve_sem_flag(arquivos, capsys):
    rel = arquivos / "r.json"
    base = ("validate", arquivos / "ok.csv", "--contract", arquivos / "c.json", "--report", rel)
    assert run(capsys, *base)[0] == 0 and rel.exists()
    code, _, err = run(capsys, *base)
    assert code == 2 and "--overwrite" in err
    assert run(capsys, *base, "--overwrite")[0] == 0


def test_contrato_invalido_sai_com_2(arquivos, capsys):
    (arquivos / "x.json").write_text('{"contract_version": 9}', encoding="utf-8")
    code, _, err = run(capsys, "validate", arquivos / "ok.csv", "--contract", arquivos / "x.json")
    assert code == 2 and "contract_version" in err


def test_csv_inexistente_sai_com_2(arquivos, capsys):
    code, _, err = run(capsys, "validate", arquivos / "nao.csv", "--contract", arquivos / "c.json")
    assert code == 2 and "erro:" in err


def test_check_contract(arquivos, capsys):
    code, out, _ = run(capsys, "check-contract", arquivos / "c.json")
    assert code == 0 and "pedidos" in out


def test_max_violations_invalido(arquivos, capsys):
    code, _, _ = run(capsys, "validate", arquivos / "ok.csv", "--contract", arquivos / "c.json", "--max-violations", 0)
    assert code == 2
