"""Validação de CSV contra um contrato, com leitura incremental.

O arquivo é percorrido duas vezes: uma para tamanho e SHA-256, outra para validar
registro a registro, sem carregá-lo inteiro na memória. O que cresce com o arquivo
são só os conjuntos de unicidade (limitados por ``max_rows``). Nada é corrigido em
silêncio: o que não bate com o contrato vira uma violação.
"""

from __future__ import annotations

import csv
import hashlib
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from .contract import Column, Contract
from .parsing import decimal_places, parse_date, parse_decimal, parse_integer

DEFAULT_MAX_VIOLATIONS = 1000
MAX_FIELD_BYTES = 1024 * 1024
MAX_SAMPLE = 60


@dataclass(frozen=True)
class Violation:
    code: str
    line: int | None
    column: str | None
    message: str
    value: str | None = None


@dataclass
class Result:
    violations: list[Violation] = field(default_factory=list)
    violation_count: int = 0
    by_code: Counter = field(default_factory=Counter)
    rows_checked: int = 0
    truncated: bool = False
    input_sha256: str = ""
    input_bytes: int = 0

    @property
    def valid(self) -> bool:
        return self.violation_count == 0


class _Collector:
    def __init__(self, result: Result, limit: int, show_values: bool) -> None:
        self.result = result
        self.limit = limit
        self.show_values = show_values

    def add(self, code: str, line: int | None, column: str | None, message: str, value: str | None = None) -> None:
        r = self.result
        r.violation_count += 1
        r.by_code[code] += 1
        if len(r.violations) < self.limit:
            shown = value[:MAX_SAMPLE] if (self.show_values and value is not None) else None
            r.violations.append(Violation(code, line, column, message, shown))
        else:
            r.truncated = True


def _check_value(col: Column, text: str) -> tuple[str, str] | None:
    """Devolve (código, mensagem) se o valor viola a coluna, senão None."""
    try:
        if col.type == "string":
            if col.min_length is not None and len(text) < col.min_length:
                return "length", f"menos de {col.min_length} caracteres"
            if col.max_length is not None and len(text) > col.max_length:
                return "length", f"mais de {col.max_length} caracteres"
            if col.pattern is not None and not col.pattern.fullmatch(text):
                return "pattern", "não bate com o padrão do contrato"
        elif col.type == "integer":
            number = parse_integer(text, allow_leading_zeros=col.allow_leading_zeros)
            return _range(col, number)
        elif col.type == "decimal":
            number = parse_decimal(
                text,
                decimal_separator=col.decimal_separator,
                thousands_separator=col.thousands_separator,
            )
            if col.max_decimal_places is not None and decimal_places(number) > col.max_decimal_places:
                return "type", f"mais de {col.max_decimal_places} casas decimais"
            return _range(col, number)
        elif col.type == "date":
            when = parse_date(text, col.date_format or "")
            return _range(col, when)
        elif col.type == "enum":
            if col.values is not None and text not in col.values:
                return "enum", "valor fora da lista do contrato"
    except ValueError as error:
        return "type", str(error)
    return None


def _range(col: Column, value) -> tuple[str, str] | None:
    if col.minimum is not None and value < col.minimum:
        return "range", f"abaixo do mínimo {col.minimum}"
    if col.maximum is not None and value > col.maximum:
        return "range", f"acima do máximo {col.maximum}"
    return None


def validate_file(
    path: Path | str,
    contract: Contract,
    *,
    max_violations: int = DEFAULT_MAX_VIOLATIONS,
    show_values: bool = False,
) -> Result:
    """Valida um arquivo CSV. Erros de I/O sobem como ``OSError`` (erro técnico, não do dado)."""
    file = Path(path)
    result = Result()
    out = _Collector(result, max_violations, show_values)
    ds = contract.dataset

    # Primeira passada: só tamanho, SHA-256 e os 3 primeiros bytes, em blocos de 1 MiB.
    digest = hashlib.sha256()
    head = b""
    with file.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            if not head:
                head = block[:3]
            digest.update(block)
            result.input_bytes += len(block)
    result.input_sha256 = digest.hexdigest()
    if result.input_bytes > ds.max_bytes:
        out.add("max_bytes", None, None, f"arquivo acima do limite de {ds.max_bytes} bytes")
        return result
    if head.startswith(b"\xef\xbb\xbf") and ds.encoding != "utf-8-sig":
        # Uma só violação: o BOM deforma o 1º nome de coluna, e o resto seria cascata.
        out.add("bom", 1, None, "o arquivo começa com BOM UTF-8, mas o contrato não declara utf-8-sig")
        return result

    # Segunda passada: leitura incremental. O limite de campo do módulo csv é global;
    # restauramos o valor anterior para não alterar o processo de quem usa a biblioteca.
    previous_limit = csv.field_size_limit(MAX_FIELD_BYTES)
    try:
        with file.open("r", encoding=ds.encoding, newline="") as handle:
            _scan(handle, contract, result, out)
    except UnicodeDecodeError as error:
        out.add("encoding", None, None, f"bytes inválidos para {ds.encoding} na posição {error.start}")
    finally:
        csv.field_size_limit(previous_limit)
    return result


def _scan(handle, contract: Contract, result: Result, out: _Collector) -> None:
    ds = contract.dataset
    reader = csv.reader(handle, delimiter=ds.delimiter, strict=True)
    columns = {c.name: c for c in contract.columns}

    try:
        header = next(reader)
    except StopIteration:
        out.add("empty", None, None, "arquivo vazio, sem cabeçalho")
        return
    except csv.Error as error:
        out.add("csv_syntax", 1, None, str(error))
        return
    if any("\x00" in cell for cell in header):
        out.add("encoding", None, None, "o arquivo contém bytes nulos")
        return

    positions = _check_header(header, contract, out)
    if positions is None:
        return

    seen_single: dict[str, set[str]] = {c.name: set() for c in contract.columns if c.unique}
    seen_group: dict[tuple[str, ...], set[tuple[str, ...]]] = {g: set() for g in contract.unique_together}
    width = len(header)

    while True:
        line = reader.line_num + 1  # primeira linha física do registro (campos podem ter quebras)
        try:
            row = next(reader)
        except StopIteration:
            break
        except csv.Error as error:
            out.add("csv_syntax", line, None, str(error))
            return
        if any("\x00" in cell for cell in row):
            out.add("encoding", line, None, "o arquivo contém bytes nulos")
            return
        if not row:
            out.add("blank_line", line, None, "linha em branco")
            continue
        result.rows_checked += 1
        if result.rows_checked > ds.max_rows:
            out.add("max_rows", line, None, f"mais de {ds.max_rows} linhas de dados")
            return
        if len(row) != width:
            out.add("row_shape", line, None, f"{len(row)} campos, o cabeçalho tem {width}")
            continue
        values: dict[str, str] = {}
        for name, index in positions.items():
            col = columns[name]
            raw = row[index]
            text_value = raw if col.allow_surrounding_whitespace else raw.strip()
            if not col.allow_surrounding_whitespace and raw != text_value:
                out.add("whitespace", line, name, "espaços nas pontas do valor", raw)
                continue
            if text_value == "":
                if not col.nullable:
                    out.add("empty", line, name, "valor vazio em coluna que não aceita vazio")
                continue
            problem = _check_value(col, text_value)
            if problem is not None:
                out.add(problem[0], line, name, problem[1], raw)
                continue
            values[name] = text_value
        for name, seen in seen_single.items():
            if name in values:
                _unique(out, seen, values[name], line, name, f"valor repetido na coluna '{name}'")
        for group, seen_tuples in seen_group.items():
            if all(n in values for n in group):
                key = tuple(values[n] for n in group)
                if key in seen_tuples:
                    out.add("unique_together", line, None, f"combinação repetida: {', '.join(group)}")
                seen_tuples.add(key)

    if result.rows_checked < ds.min_rows:
        out.add("min_rows", None, None, f"{result.rows_checked} linhas de dados, o mínimo é {ds.min_rows}")


def _unique(out: _Collector, seen: set[str], value: str, line: int, name: str, message: str) -> None:
    if value in seen:
        out.add("unique", line, name, message, value)
    seen.add(value)


def _check_header(header: list[str], contract: Contract, out: _Collector) -> dict[str, int] | None:
    ok = True
    counts = Counter(header)
    for name, count in counts.items():
        if count > 1:
            out.add("header_duplicate", 1, name if name else None, f"coluna repetida no cabeçalho: '{name}'")
            ok = False
    if any(h == "" for h in header):
        out.add("header_empty", 1, None, "nome de coluna vazio no cabeçalho")
        ok = False
    declared = {c.name for c in contract.columns}
    positions: dict[str, int] = {}
    for index, name in enumerate(header):
        if name in declared:
            positions.setdefault(name, index)
        elif name and not contract.dataset.allow_extra_columns:
            out.add("header_unexpected", 1, name, f"coluna fora do contrato: '{name}'")
            ok = False
    for col in contract.columns:
        if col.name not in positions:
            if col.required:
                out.add("header_missing", 1, col.name, f"coluna obrigatória ausente: '{col.name}'")
                ok = False
    return positions if ok else None
