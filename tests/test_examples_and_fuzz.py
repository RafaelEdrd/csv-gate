import random
from pathlib import Path

from csv_gate.cli import main
from csv_gate.contract import load_contract
from csv_gate.validator import validate_file

EX = Path(__file__).resolve().parent.parent / "examples"
CONTRATO = EX / "pedidos.contract.json"


def test_exemplo_valido_e_invalido_batem_com_o_readme(capsys):
    assert main(["validate", str(EX / "pedidos_valido.csv"), "--contract", str(CONTRATO)]) == 0
    assert main(["validate", str(EX / "pedidos_invalido.csv"), "--contract", str(CONTRATO)]) == 1
    saida = capsys.readouterr().out
    assert "8 violação(ões)" in saida


def test_fuzz_bytes_aleatorios_nunca_levantam_excecao(tmp_path):
    contrato = load_contract(CONTRATO)
    rng = random.Random(20261206)
    base = (EX / "pedidos_invalido.csv").read_bytes()
    alvo = tmp_path / "f.csv"
    for i in range(400):
        if i % 2:
            dados = bytes(rng.randrange(256) for _ in range(rng.randrange(0, 300)))
        else:
            dados = bytearray(base)
            for _ in range(rng.randrange(1, 8)):
                dados[rng.randrange(len(dados))] = rng.randrange(256)
            dados = bytes(dados)
        alvo.write_bytes(dados)
        resultado = validate_file(alvo, contrato)
        assert resultado.violation_count >= len(resultado.violations)
