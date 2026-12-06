"""Interface de linha de comando.

Códigos de saída: 0 dados válidos, 1 dados inválidos, 2 erro técnico
(contrato inválido, arquivo ilegível, saída já existente).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .contract import ContractError, load_contract
from .report import build_report, dumps
from .validator import DEFAULT_MAX_VIOLATIONS, validate_file

EXIT_OK, EXIT_INVALID, EXIT_ERROR = 0, 1, 2


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="csv-gate", description="Valida CSV contra um contrato JSON.")
    p.add_argument("--version", action="version", version=f"csv-gate {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    v = sub.add_parser("validate", help="valida um CSV")
    v.add_argument("data", type=Path)
    v.add_argument("--contract", type=Path, required=True)
    v.add_argument("--report", type=Path, help="grava o relatório JSON neste arquivo")
    v.add_argument("--overwrite", action="store_true", help="permite sobrescrever --report")
    v.add_argument("--show-values", action="store_true", help="inclui valores (cortados) nas violações")
    v.add_argument("--max-violations", type=int, default=DEFAULT_MAX_VIOLATIONS)
    v.add_argument("--format", choices=("text", "json"), default="text")

    c = sub.add_parser("check-contract", help="valida só o contrato")
    c.add_argument("contract", type=Path)
    return p


def _fail(message: str) -> int:
    print(f"erro: {message}", file=sys.stderr)
    return EXIT_ERROR


def _text(report: dict) -> str:
    lines = []
    status = "VÁLIDO" if report["valid"] else "INVÁLIDO"
    lines.append(f"{status}: {report['input']['file']} ({report['rows_checked']} linhas de dados)")
    if not report["valid"]:
        lines.append(f"{report['violation_count']} violação(ões): " + ", ".join(
            f"{code}={n}" for code, n in report["violations_by_code"].items()
        ))
        for item in report["violations"]:
            where = f"linha {item['line']}" if "line" in item else "arquivo"
            col = f" [{item['column']}]" if "column" in item else ""
            val = f" (valor: {item['value']!r})" if "value" in item else ""
            lines.append(f"  {where}{col}: {item['code']}: {item['message']}{val}")
        if report["violations_truncated"]:
            lines.append("  ... lista truncada; a contagem acima é exata")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    args = _parser().parse_args(argv)

    try:
        contract = load_contract(args.contract)
    except ContractError as error:
        for problem in error.problems:
            print(f"contrato: {problem}", file=sys.stderr)
        return EXIT_ERROR

    if args.command == "check-contract":
        print(f"contrato válido: {contract.name} ({len(contract.columns)} colunas)")
        return EXIT_OK

    if args.max_violations < 1:
        return _fail("--max-violations deve ser pelo menos 1")
    if args.report and args.report.exists() and not args.overwrite:
        return _fail(f"{args.report.name} já existe; use --overwrite para sobrescrever")

    try:
        result = validate_file(
            args.data, contract, max_violations=args.max_violations, show_values=args.show_values
        )
    except OSError as error:
        return _fail(f"não foi possível ler o CSV: {error.strerror or error}")

    report = build_report(result, contract, args.data)
    if args.report:
        try:
            args.report.write_text(dumps(report), encoding="utf-8")
        except OSError as error:
            return _fail(f"não foi possível gravar o relatório: {error.strerror or error}")
    print(dumps(report) if args.format == "json" else _text(report), end="" if args.format == "json" else "\n")
    return EXIT_OK if result.valid else EXIT_INVALID


if __name__ == "__main__":
    sys.exit(main())
