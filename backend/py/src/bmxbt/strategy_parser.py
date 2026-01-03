from __future__ import annotations

import hashlib
import re
from typing import Any, Dict, List, Optional, Tuple

_PARAM_RE = re.compile(
    r"^\s*(?:#|//)\s*@param\s+"
    r"(?P<name>[A-Za-z_][\w]*)"
    r"(?:\s*(?::|\s)\s*(?P<type>[A-Za-z_][\w]*))?"
    r"\s*(?P<rest>.*)$"
)

_TYPE_ALIASES = {
    "int": "int",
    "integer": "int",
    "float": "float",
    "number": "float",
    "double": "float",
    "bool": "bool",
    "boolean": "bool",
    "str": "str",
    "string": "str",
}

MAX_SWEEP_VALUES = 10000


def build_strategy_id(language: str, source: str) -> str:
    payload = f"{language}:{source}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def parse_strategy_params(language: str, source: str) -> List[Dict[str, Any]]:
    params, _ = parse_strategy_params_with_warnings(language, source)
    return params


def parse_strategy_params_with_warnings(
    language: str, source: str
) -> Tuple[List[Dict[str, Any]], List[str]]:
    return _parse_param_spec_lines(source)


def _parse_param_spec_lines(source: str) -> Tuple[List[Dict[str, Any]], List[str]]:
    params: List[Dict[str, Any]] = []
    warnings: List[str] = []
    seen = set()
    for line_no, line in enumerate(source.splitlines(), start=1):
        match = _PARAM_RE.match(line)
        if not match:
            continue
        name = match.group("name")
        type_hint = match.group("type")
        rest = match.group("rest") or ""

        fields, field_warnings = _parse_field_tokens(rest, line_no)
        warnings.extend(field_warnings)

        if name in seen:
            warnings.append(f"Line {line_no}: duplicate param '{name}' overwritten")
        seen.add(name)

        default_raw = fields.get("default")
        sweep_raw = fields.get("sweep")

        default_value = _parse_scalar(default_raw) if default_raw is not None else None
        sweep_values = _parse_sweep_values(sweep_raw, line_no, name, warnings)

        normalized_type = _normalize_type(type_hint)
        if type_hint and not normalized_type:
            warnings.append(f"Line {line_no}: unknown type '{type_hint}' for '{name}'")
        type_name = normalized_type or _infer_type(default_value, sweep_values)

        default_value = _coerce_value(
            default_value, type_name, line_no, name, "default", warnings
        )
        sweep_values = _coerce_list(
            sweep_values, type_name, line_no, name, warnings
        )

        params.append(
            {
                "name": name,
                "type": type_name,
                "default": default_value,
                "sweep": sweep_values,
            }
        )
    return params, warnings


def _parse_field_tokens(rest: str, line_no: int) -> Tuple[Dict[str, str], List[str]]:
    fields: Dict[str, str] = {}
    warnings: List[str] = []
    idx = 0
    while idx < len(rest):
        while idx < len(rest) and rest[idx].isspace():
            idx += 1
        if idx >= len(rest):
            break

        key_start = idx
        while idx < len(rest) and (rest[idx].isalnum() or rest[idx] == "_"):
            idx += 1
        key = rest[key_start:idx]
        if not key:
            break

        while idx < len(rest) and rest[idx].isspace():
            idx += 1
        if idx >= len(rest) or rest[idx] != "=":
            warnings.append(f"Line {line_no}: invalid token near '{key}'")
            break
        idx += 1
        while idx < len(rest) and rest[idx].isspace():
            idx += 1
        if idx >= len(rest):
            warnings.append(f"Line {line_no}: missing value for '{key}'")
            break

        value, idx = _parse_value_token(rest, idx, line_no, key, warnings)
        fields[key] = value
    return fields, warnings


def _parse_value_token(
    rest: str, idx: int, line_no: int, key: str, warnings: List[str]
) -> Tuple[str, int]:
    if idx >= len(rest):
        return "", idx
    if rest[idx] in {"'", '"'}:
        quote = rest[idx]
        idx += 1
        start = idx
        while idx < len(rest) and rest[idx] != quote:
            idx += 1
        if idx >= len(rest):
            warnings.append(f"Line {line_no}: unterminated string for '{key}'")
            return rest[start:], idx
        value = rest[start:idx]
        idx += 1
        return f"{quote}{value}{quote}", idx

    start = idx
    paren_depth = 0
    while idx < len(rest):
        char = rest[idx]
        if char == "(":
            paren_depth += 1
        elif char == ")" and paren_depth > 0:
            paren_depth -= 1
        if char.isspace() and paren_depth == 0:
            break
        idx += 1
    return rest[start:idx], idx


def _parse_sweep_values(
    raw: Optional[str],
    line_no: int,
    name: str,
    warnings: List[str],
) -> List[Any]:
    if not raw:
        return []
    trimmed = raw.strip()
    if trimmed.startswith("range(") and trimmed.endswith(")"):
        inner = trimmed[len("range(") : -1]
        values = _expand_range(inner, line_no, name, warnings)
        return values
    if trimmed.startswith("linspace(") and trimmed.endswith(")"):
        inner = trimmed[len("linspace(") : -1]
        values = _expand_linspace(inner, line_no, name, warnings)
        return values

    if trimmed.startswith("[") and trimmed.endswith("]"):
        trimmed = trimmed[1:-1]
    if trimmed.startswith("(") and trimmed.endswith(")"):
        trimmed = trimmed[1:-1]

    values: List[Any] = []
    for item in trimmed.split(","):
        item = item.strip()
        if not item:
            continue
        values.append(_parse_scalar(item))
    return values


def _expand_range(
    inner: str, line_no: int, name: str, warnings: List[str]
) -> List[Any]:
    args = [item.strip() for item in inner.split(",") if item.strip()]
    if len(args) not in {2, 3}:
        warnings.append(f"Line {line_no}: range() for '{name}' expects 2 or 3 args")
        return []
    parsed = [_parse_scalar(arg) for arg in args]
    start = parsed[0]
    stop = parsed[1]
    step = parsed[2] if len(parsed) == 3 else 1
    if not _is_number(start) or not _is_number(stop) or not _is_number(step):
        warnings.append(f"Line {line_no}: range() values for '{name}' must be numeric")
        return []
    if float(step) == 0:
        warnings.append(f"Line {line_no}: range() step for '{name}' cannot be 0")
        return []
    values: List[float] = []
    current = float(start)
    stop_value = float(stop)
    step_value = float(step)
    guard = 0
    if step_value > 0:
        while current < stop_value:
            values.append(current)
            current += step_value
            guard += 1
            if guard >= MAX_SWEEP_VALUES:
                warnings.append(f"Line {line_no}: range() for '{name}' truncated")
                break
    else:
        while current > stop_value:
            values.append(current)
            current += step_value
            guard += 1
            if guard >= MAX_SWEEP_VALUES:
                warnings.append(f"Line {line_no}: range() for '{name}' truncated")
                break
    return values


def _expand_linspace(
    inner: str, line_no: int, name: str, warnings: List[str]
) -> List[Any]:
    args = [item.strip() for item in inner.split(",") if item.strip()]
    if len(args) != 3:
        warnings.append(f"Line {line_no}: linspace() for '{name}' expects 3 args")
        return []
    parsed = [_parse_scalar(arg) for arg in args]
    start, stop, count = parsed
    if not _is_number(start) or not _is_number(stop) or not _is_number(count):
        warnings.append(f"Line {line_no}: linspace() values for '{name}' must be numeric")
        return []
    count_int = int(float(count))
    if count_int <= 0:
        warnings.append(f"Line {line_no}: linspace() count for '{name}' must be > 0")
        return []
    if count_int > MAX_SWEEP_VALUES:
        warnings.append(f"Line {line_no}: linspace() for '{name}' truncated")
        count_int = MAX_SWEEP_VALUES
    if count_int == 1:
        return [float(start)]
    start_value = float(start)
    stop_value = float(stop)
    step = (stop_value - start_value) / (count_int - 1)
    return [start_value + step * idx for idx in range(count_int)]


def _parse_scalar(raw: Optional[str]) -> Any:
    if raw is None:
        return None
    value = str(raw).strip()
    lowered = value.lower()
    if lowered in {"true", "false"}:
        return lowered == "true"
    if lowered in {"none", "null"}:
        return None
    if (value.startswith('"') and value.endswith('"')) or (
        value.startswith("'") and value.endswith("'")
    ):
        return value[1:-1]
    try:
        return int(value)
    except ValueError:
        pass
    try:
        return float(value)
    except ValueError:
        pass
    return value


def _normalize_type(type_hint: Optional[str]) -> Optional[str]:
    if not type_hint:
        return None
    return _TYPE_ALIASES.get(type_hint.lower())


def _infer_type(default: Any, sweep_values: List[Any]) -> str:
    if isinstance(default, bool):
        return "bool"
    if isinstance(default, int) and not isinstance(default, bool):
        return "int"
    if isinstance(default, float):
        return "float"
    if isinstance(default, str):
        return "str"
    for value in sweep_values:
        if isinstance(value, bool):
            return "bool"
        if isinstance(value, int) and not isinstance(value, bool):
            return "int"
        if isinstance(value, float):
            return "float"
        if isinstance(value, str):
            return "str"
    return "float"


def _coerce_value(
    value: Any,
    type_name: str,
    line_no: int,
    name: str,
    field: str,
    warnings: List[str],
) -> Any:
    if value is None:
        return None
    if type_name == "bool":
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if value in {0, 1}:
                return bool(value)
        if isinstance(value, str):
            lowered = value.lower()
            if lowered in {"true", "1", "yes"}:
                return True
            if lowered in {"false", "0", "no"}:
                return False
        warnings.append(
            f"Line {line_no}: invalid bool for '{name}' {field}"
        )
        return None
    if type_name == "int":
        if isinstance(value, bool):
            warnings.append(
                f"Line {line_no}: invalid int for '{name}' {field}"
            )
            return None
        if isinstance(value, int):
            return value
        if isinstance(value, float) and value.is_integer():
            return int(value)
        if isinstance(value, str):
            try:
                return int(value)
            except ValueError:
                pass
        warnings.append(
            f"Line {line_no}: invalid int for '{name}' {field}"
        )
        return None
    if type_name == "float":
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
        if isinstance(value, str):
            try:
                return float(value)
            except ValueError:
                pass
        warnings.append(
            f"Line {line_no}: invalid float for '{name}' {field}"
        )
        return None
    if type_name == "str":
        if isinstance(value, str):
            return value
        return str(value)
    return value


def _coerce_list(
    values: List[Any],
    type_name: str,
    line_no: int,
    name: str,
    warnings: List[str],
) -> List[Any]:
    coerced: List[Any] = []
    for value in values:
        coerced_value = _coerce_value(
            value, type_name, line_no, name, "sweep", warnings
        )
        if coerced_value is not None:
            coerced.append(coerced_value)
    return coerced


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)
