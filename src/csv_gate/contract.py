"""Contrato de dados: carregamento e validação estrita.

Um contrato inválido nunca é aceito em silêncio: chaves desconhecidas, tipos
errados, limites incoerentes e expressões regulares quebradas viram erros, e
todos os problemas são listados de uma vez.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from .parsing import check_date_format, parse_iso_date

MAX_CONTRACT_BYTES = 1024 * 1024
MAX_COLUMNS = 500
MAX_ENUM_VALUES = 1000
MAX_PATTERN_LENGTH = 200

ENCODINGS = ("utf-8", "utf-8-sig", "latin-1", "cp1252")
COLUMN_TYPES = ("string", "integer", "decimal", "date", "enum")

_COMMON_KEYS = {
    "name", "type", "required", "nullable", "unique", "allow_surrounding_whitespace",
}
_TYPE_KEYS = {
    "string": {"pattern", "min_length", "max_length"},
    "integer": {"min", "max", "allow_leading_zeros"},
    "decimal": {
        "min", "max", "decimal_separator", "thousands_separator", "max_decimal_places",
    },
    "date": {"format", "min", "max"},
    "enum": {"values"},
}
_DATASET_KEYS = {
    "encoding", "delimiter", "min_rows", "max_rows", "max_bytes", "allow_extra_columns",
}
_TOP_KEYS = {"contract_version", "name", "dataset", "columns", "unique_together"}
_NAME_RE = re.compile(r"[a-z0-9][a-z0-9_.-]{0,63}")
_DECIMAL_BOUND_RE = re.compile(r"-?[0-9]+(?:\.[0-9]+)?")


try:  # o parser de regex da biblioteca padrão mudou de nome na 3.11
    import re._parser as _sre_parse  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    import sre_parse as _sre_parse  # type: ignore[no-redef]

_UNBOUNDED = _sre_parse.MAXREPEAT
_REPEATS = {_sre_parse.MAX_REPEAT, _sre_parse.MIN_REPEAT}


def _has_unbounded_repeat(node) -> bool:
    for op, av in node:
        if op in _REPEATS and av[1] == _UNBOUNDED:
            return True
        for part in _children(av):
            if _has_unbounded_repeat(part):
                return True
    return False


def _children(av):
    items = av if isinstance(av, (tuple, list)) else (av,)
    for item in items:
        if isinstance(item, _sre_parse.SubPattern):
            yield item
        elif isinstance(item, (tuple, list)):
            yield from _children(item)


def _nested_repeat(node) -> bool:
    """Repetição que pode se repetir (+, *, {n,}) contendo outra repetição ilimitada."""
    for op, av in node:
        if op in _REPEATS and av[1] > 1 and _has_unbounded_repeat(av[2]):
            return True
        if any(_nested_repeat(part) for part in _children(av)):
            return True
    return False


def has_nested_unbounded_repeat(pattern: str) -> bool:
    """Heurística contra ReDoS: ``(a+)+``, ``(a*)*``, ``(\\d+\\.?)+``. Não pega todos os casos."""
    return _nested_repeat(_sre_parse.parse(pattern))


class ContractError(Exception):
    """Contrato inválido. ``problems`` lista cada falha com o caminho do campo."""

    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


@dataclass(frozen=True)
class Dataset:
    encoding: str = "utf-8"
    delimiter: str = ","
    min_rows: int = 0
    max_rows: int = 1_000_000
    max_bytes: int = 50 * 1024 * 1024
    allow_extra_columns: bool = False


@dataclass(frozen=True)
class Column:
    name: str
    type: str
    required: bool = True
    nullable: bool = False
    unique: bool = False
    allow_surrounding_whitespace: bool = False
    pattern: re.Pattern[str] | None = None
    min_length: int | None = None
    max_length: int | None = None
    minimum: int | Decimal | date | None = None
    maximum: int | Decimal | date | None = None
    allow_leading_zeros: bool = False
    decimal_separator: str = ","
    thousands_separator: str | None = "."
    max_decimal_places: int | None = None
    date_format: str | None = None
    values: frozenset[str] | None = None


@dataclass(frozen=True)
class Contract:
    name: str
    version: int
    dataset: Dataset
    columns: tuple[Column, ...]
    unique_together: tuple[tuple[str, ...], ...]
    sha256: str


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


class _Checker:
    def __init__(self) -> None:
        self.problems: list[str] = []

    def add(self, path: str, message: str) -> None:
        self.problems.append(f"{path}: {message}")

    def unknown_keys(self, path: str, obj: dict, allowed: set[str]) -> None:
        for key in sorted(set(obj) - allowed):
            self.add(path, f"chave desconhecida '{key}'")

    def boolean(self, path: str, obj: dict, key: str, default: bool) -> bool:
        value = obj.get(key, default)
        if not isinstance(value, bool):
            self.add(f"{path}.{key}", "deve ser verdadeiro ou falso")
            return default
        return value

    def integer(
        self, path: str, obj: dict, key: str, default: int | None, low: int, high: int | None = None
    ) -> int | None:
        if key not in obj:
            return default
        value = obj[key]
        if not _is_int(value) or value < low or (high is not None and value > high):
            limit = f" entre {low} e {high}" if high is not None else f" maior ou igual a {low}"
            self.add(f"{path}.{key}", f"deve ser um inteiro{limit}")
            return default
        return value


def _parse_dataset(check: _Checker, raw: Any) -> Dataset:
    if raw is None:
        return Dataset()
    if not isinstance(raw, dict):
        check.add("dataset", "deve ser um objeto")
        return Dataset()
    check.unknown_keys("dataset", raw, _DATASET_KEYS)
    defaults = Dataset()
    encoding = raw.get("encoding", defaults.encoding)
    if encoding not in ENCODINGS:
        check.add("dataset.encoding", f"use um de: {', '.join(ENCODINGS)}")
        encoding = defaults.encoding
    delimiter = raw.get("delimiter", defaults.delimiter)
    if not isinstance(delimiter, str) or len(delimiter) != 1 or delimiter in '"\r\n':
        check.add("dataset.delimiter", "deve ser um único caractere, diferente de aspas e quebra de linha")
        delimiter = defaults.delimiter
    min_rows = check.integer("dataset", raw, "min_rows", defaults.min_rows, 0)
    max_rows = check.integer("dataset", raw, "max_rows", defaults.max_rows, 1, 10_000_000)
    max_bytes = check.integer("dataset", raw, "max_bytes", defaults.max_bytes, 1, 2**30)
    if min_rows is not None and max_rows is not None and min_rows > max_rows:
        check.add("dataset", "min_rows não pode ser maior que max_rows")
    return Dataset(
        encoding=encoding,
        delimiter=delimiter,
        min_rows=min_rows if min_rows is not None else defaults.min_rows,
        max_rows=max_rows if max_rows is not None else defaults.max_rows,
        max_bytes=max_bytes if max_bytes is not None else defaults.max_bytes,
        allow_extra_columns=check.boolean("dataset", raw, "allow_extra_columns", False),
    )


def _bound(check: _Checker, path: str, kind: str, value: Any) -> int | Decimal | date | None:
    """Converte um limite min/max do contrato conforme o tipo da coluna."""
    if kind == "integer":
        if _is_int(value):
            return value
        check.add(path, "deve ser um inteiro")
    elif kind == "decimal":
        if _is_int(value):
            return Decimal(value)
        if isinstance(value, str) and _DECIMAL_BOUND_RE.fullmatch(value):
            return Decimal(value)
        check.add(path, "use um inteiro ou um texto decimal com ponto, ex.: \"0.01\"")
    elif kind == "date":
        if isinstance(value, str):
            try:
                return parse_iso_date(value)
            except ValueError as error:
                check.add(path, str(error))
        else:
            check.add(path, "use um texto AAAA-MM-DD")
    return None


def _parse_column(check: _Checker, raw: Any, index: int) -> Column | None:
    path = f"columns[{index}]"
    if not isinstance(raw, dict):
        check.add(path, "deve ser um objeto")
        return None
    name = raw.get("name")
    if not isinstance(name, str) or not name or name != name.strip() or len(name) > 100:
        check.add(f"{path}.name", "deve ser um texto não vazio, sem espaços nas pontas")
        name = f"#{index}"
    else:
        path = f"columns[{index}] ({name})"
    kind = raw.get("type")
    if kind not in COLUMN_TYPES:
        check.add(f"{path}.type", f"use um de: {', '.join(COLUMN_TYPES)}")
        return None
    allowed = _COMMON_KEYS | _TYPE_KEYS[kind]
    for key in sorted(set(raw) - allowed):
        known_elsewhere = any(key in keys for keys in _TYPE_KEYS.values()) or key in _COMMON_KEYS
        reason = f"não se aplica ao tipo '{kind}'" if known_elsewhere else "chave desconhecida"
        check.add(path, f"'{key}' {reason}")

    options: dict[str, Any] = {
        "required": check.boolean(path, raw, "required", True),
        "nullable": check.boolean(path, raw, "nullable", False),
        "unique": check.boolean(path, raw, "unique", False),
        "allow_surrounding_whitespace": check.boolean(path, raw, "allow_surrounding_whitespace", False),
    }

    if kind == "string":
        if "pattern" in raw:
            text = raw["pattern"]
            if not isinstance(text, str) or not text or len(text) > MAX_PATTERN_LENGTH:
                check.add(f"{path}.pattern", f"deve ser um texto de 1 a {MAX_PATTERN_LENGTH} caracteres")
            else:
                try:
                    options["pattern"] = re.compile(text)
                except re.error as error:
                    check.add(f"{path}.pattern", f"expressão regular inválida ({error})")
                else:
                    if has_nested_unbounded_repeat(text):
                        check.add(
                            f"{path}.pattern",
                            "repetição ilimitada dentro de outra repetição (risco de ReDoS); "
                            "simplifique ou use limites, ex.: {1,20}",
                        )
        low = check.integer(path, raw, "min_length", None, 0)
        high = check.integer(path, raw, "max_length", None, 0)
        if low is not None and high is not None and low > high:
            check.add(path, "min_length não pode ser maior que max_length")
        options.update(min_length=low, max_length=high)

    elif kind in ("integer", "decimal", "date"):
        lows = _bound(check, f"{path}.min", kind, raw["min"]) if "min" in raw else None
        highs = _bound(check, f"{path}.max", kind, raw["max"]) if "max" in raw else None
        if lows is not None and highs is not None and lows > highs:
            check.add(path, "min não pode ser maior que max")
        options.update(minimum=lows, maximum=highs)
        if kind == "integer":
            options["allow_leading_zeros"] = check.boolean(path, raw, "allow_leading_zeros", False)
        if kind == "decimal":
            _parse_decimal_options(check, path, raw, options)
        if kind == "date":
            fmt = raw.get("format")
            if not isinstance(fmt, str):
                check.add(f"{path}.format", "é obrigatório para o tipo date, ex.: \"%d/%m/%Y\"")
            else:
                try:
                    check_date_format(fmt)
                    options["date_format"] = fmt
                except ValueError as error:
                    check.add(f"{path}.format", str(error))

    elif kind == "enum":
        values = raw.get("values")
        ok = isinstance(values, list) and 0 < len(values) <= MAX_ENUM_VALUES
        ok = ok and all(isinstance(v, str) and v and v == v.strip() for v in values)
        ok = ok and len(set(values)) == len(values)
        if not ok:
            check.add(
                f"{path}.values",
                f"deve ser uma lista de 1 a {MAX_ENUM_VALUES} textos distintos, "
                "não vazios e sem espaços nas pontas",
            )
        else:
            options["values"] = frozenset(values)

    return Column(name=name, type=kind, **options)


def _parse_decimal_options(check: _Checker, path: str, raw: dict, options: dict[str, Any]) -> None:
    decimal_sep = raw.get("decimal_separator", ",")
    if decimal_sep not in (",", "."):
        check.add(f"{path}.decimal_separator", "use \",\" ou \".\"")
        decimal_sep = ","
    default_thousands = "," if decimal_sep == "." else "."
    thousands = raw.get("thousands_separator", default_thousands)
    if thousands is not None and thousands not in (".", ",", "'"):
        check.add(f"{path}.thousands_separator", "use \".\", \",\", \"'\" ou null")
        thousands = default_thousands
    if thousands == decimal_sep:
        check.add(path, "decimal_separator e thousands_separator não podem ser iguais")
    places = check.integer(path, raw, "max_decimal_places", None, 0, 20)
    options.update(
        decimal_separator=decimal_sep, thousands_separator=thousands, max_decimal_places=places
    )


def parse_contract(raw: Any, *, sha256: str = "") -> Contract:
    """Valida um contrato já decodificado de JSON. Levanta ``ContractError`` com todos os problemas."""
    check = _Checker()
    if not isinstance(raw, dict):
        raise ContractError(["o contrato deve ser um objeto JSON"])
    check.unknown_keys("contrato", raw, _TOP_KEYS)

    version = raw.get("contract_version")
    if not _is_int(version) or version != 1:
        check.add("contract_version", "deve ser o inteiro 1")
    name = raw.get("name")
    if not isinstance(name, str) or not _NAME_RE.fullmatch(name):
        check.add("name", "use minúsculas, dígitos, '.', '_' ou '-' (até 64 caracteres)")
        name = ""

    dataset = _parse_dataset(check, raw.get("dataset"))

    columns: list[Column] = []
    raw_columns = raw.get("columns")
    if not isinstance(raw_columns, list) or not 0 < len(raw_columns) <= MAX_COLUMNS:
        check.add("columns", f"deve ser uma lista de 1 a {MAX_COLUMNS} colunas")
    else:
        for index, item in enumerate(raw_columns):
            column = _parse_column(check, item, index)
            if column is not None:
                columns.append(column)
        names = [c.name for c in columns]
        for duplicate in sorted({n for n in names if names.count(n) > 1}):
            check.add("columns", f"nome de coluna repetido '{duplicate}'")

    groups: list[tuple[str, ...]] = []
    raw_groups = raw.get("unique_together", [])
    if not isinstance(raw_groups, list):
        check.add("unique_together", "deve ser uma lista de listas de nomes de coluna")
    else:
        known = {c.name for c in columns}
        for index, group in enumerate(raw_groups):
            path = f"unique_together[{index}]"
            if not isinstance(group, list) or len(group) < 2 or not all(isinstance(n, str) for n in group):
                check.add(path, "deve listar pelo menos duas colunas")
            elif len(set(group)) != len(group):
                check.add(path, "não repita colunas no mesmo grupo")
            elif any(n not in known for n in group):
                missing = ", ".join(n for n in group if n not in known)
                check.add(path, f"coluna inexistente: {missing}")
            else:
                groups.append(tuple(group))

    if check.problems:
        raise ContractError(check.problems)
    return Contract(
        name=name,
        version=1,
        dataset=dataset,
        columns=tuple(columns),
        unique_together=tuple(groups),
        sha256=sha256,
    )


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"chave JSON repetida: '{key}'")
        result[key] = value
    return result


def load_contract(path: Path | str) -> Contract:
    """Lê e valida um contrato. Inclui o SHA-256 do arquivo para rastreabilidade."""
    file = Path(path)
    try:
        size = file.stat().st_size
    except OSError as error:
        raise ContractError([f"não foi possível ler o contrato: {error.strerror or error}"]) from error
    if size > MAX_CONTRACT_BYTES:
        raise ContractError([f"contrato acima do limite de {MAX_CONTRACT_BYTES} bytes"])
    data = file.read_bytes()
    try:
        raw = json.loads(data.decode("utf-8-sig"), object_pairs_hook=_reject_duplicate_keys)
    except (UnicodeDecodeError, ValueError) as error:
        raise ContractError([f"JSON inválido: {error}"]) from error
    return parse_contract(raw, sha256=hashlib.sha256(data).hexdigest())
