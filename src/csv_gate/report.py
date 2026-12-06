"""Relatório determinístico: mesma entrada e mesmo contrato geram o mesmo JSON.

Sem data/hora, sem caminhos absolutos (só o nome do arquivo), com SHA-256 da
entrada e do contrato para rastreabilidade.
"""

from __future__ import annotations

import json
from pathlib import Path

from . import __version__
from .contract import Contract
from .validator import Result

REPORT_VERSION = 1


def build_report(result: Result, contract: Contract, data_path: Path | str) -> dict:
    return {
        "report_version": REPORT_VERSION,
        "tool_version": __version__,
        "valid": result.valid,
        "contract": {"name": contract.name, "sha256": contract.sha256},
        "input": {
            "file": Path(data_path).name,
            "bytes": result.input_bytes,
            "sha256": result.input_sha256,
        },
        "rows_checked": result.rows_checked,
        "violation_count": result.violation_count,
        "violations_by_code": dict(sorted(result.by_code.items())),
        "violations_truncated": result.truncated,
        "violations": [
            {k: v for k, v in vars(item).items() if v is not None} for item in result.violations
        ],
    }


def dumps(report: dict) -> str:
    return json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
