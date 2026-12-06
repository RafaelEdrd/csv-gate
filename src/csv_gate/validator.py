"""Validação de CSV em streaming contra um contrato.

Lê o arquivo uma vez, linha a linha, sem carregá-lo inteiro na memória (exceto
os conjuntos de unicidade, que são limitados por ``max_rows``). Nada é corrigido
em silêncio: o que não bate com o contrato vira uma violação.
"""

from __future__ import annotations

import csv
import hashlib
import io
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

    data = file.read_bytes() if file.stat().st_size <= ds.max_bytes else b""
    result.input_bytes = file.stat().st_size
    if result.input_bytes > ds.max_bytes:
        # Não lemos o conteúdo inteiro: só o hash em blocos, e paramos a validação.
        digest = hashlib.sha256()
        with file.open("rb") as handle:
            for block in iter(lambda: handle.read(1 << 20), b""):
                digest.update(block)
        result.input_sha256 = digest.hexdigest()
        out.add("max_bytes", None, None, f"arquivo acima do limite de {ds.max_bytes} bytes")
        return result
    result.input_sha256 = hashlib.sha256(data).hexdigest()

    if data.startswith(b"\xef\xbb\xbf") and ds.encoding != "utf-8-sig":
        out.add("bom", 1, None, "o arquivo começa com BOM UTF-8, mas o contrato não declara utf-8-sig")
    try:
        text = data.decode(ds.encoding)
    except UnicodeDecodeError as error:
        out.add("encoding", None, None, f"bytes inválidos para {ds.encoding} na posição {error.start}")
        return result
    if "\x00" in text:
        out.add("encoding", None, None, "o arquivo contém bytes nulos")
        return result

    reader = csv.reader(io.StringIO(text, newline=""), delimiter=ds.delimiter, strict=True)
    csv.field_size_limit(MAX_FIELD_BYTES)
    columns = {c.name: c for c in contract.columns}

    try:
        header = next(reader)
    except StopIteration:
        out.add("empty", None, None, "arquivo vazio, sem cabeçalho")
        return result
    except csv.Error as error:
        out.add("csv_syntax", 1, None, str(error))
        return result

    positions = _check_header(header, contract, out)
    if positions is None:
        return result

    seen_single: dict[str, set[str]] = {c.name: set() for c in contract.columns if c.unique}
    seen_group: dict[tuple[str, ...], set[tuple[str, ...]]] = {g: set() for g in contract.unique_together}
    width = len(header)

    while True:
        try:
            row = next(reader)
        except StopIteration:
            break
        except csv.Error as error:
            out.add("csv_syntax", reader.line_num, None, str(error))
            return result
        line = reader.line_num
        if not row:
            out.add("blank_line", line, None, "linha em branco")
            continue
        result.rows_checked += 1
        if result.rows_checked > ds.max_rows:
            out.add("max_rows", line, None, f"mais de {ds.max_rows} linhas de dados")
            return result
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
    return result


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
