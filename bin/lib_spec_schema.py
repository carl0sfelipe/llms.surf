#!/usr/bin/env python3
"""lib_spec_schema.py — typed spec blueprint schema (Milestone 1).

A blueprint is the structured form of a dispatch spec. It is read from JSON,
from a small YAML subset (stdlib only: no PyYAML dependency), or wrapped from a
legacy `.md` spec so existing dispatches keep working unchanged.

Schema: core/schemas/spec-blueprint.schema.json
"""
from __future__ import annotations

import json
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

TASK_CLASSES = ("MECANICO_TRANSFORM", "T0", "COPY", "ARCH", "SCAFFOLD", "PLANNING", "DECOMPOSITION", "CODE", "BUGFIX")
DIFFICULTIES = ("easy", "normal", "hard", "frontier")
LIBRARY_SOURCES = ("community", "local", "relay")
DEFAULT_TASK_CLASS = "MECANICO_TRANSFORM"
ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{0,127}$")


class SpecError(ValueError):
    """Raised when a blueprint violates the schema. Never silently defaulted."""


@dataclass(frozen=True)
class BackendContract:
    files: tuple[str, ...] = ()
    interface: str = ""
    focus: str = ""


@dataclass(frozen=True)
class Oracle:
    command: str = ""
    kind: str = "shell"
    hidden_dir: str = ""


@dataclass(frozen=True)
class HardwareBudget:
    vram_gb: float = 24.0
    ram_gb: float = 24.0
    allow_remote: bool = True


@dataclass(frozen=True)
class SpecBlueprint:
    id: str
    task_class: str
    backend_contract: BackendContract = field(default_factory=BackendContract)
    constraints: tuple[str, ...] = ()
    oracle: Oracle = field(default_factory=Oracle)
    hardware_budget: HardwareBudget = field(default_factory=HardwareBudget)
    library_source: str = "local"
    game: dict[str, Any] = field(default_factory=dict)
    legacy_markdown: bool = False
    source_path: str = ""
    difficulty: str = ""  # empty = taken from the task class (core/routing-policy.json)
    class_declared: bool = True  # False when a legacy .md names no class and the default was filled in

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# ---------------------------------------------------------------- validation

def _require_str(data: dict[str, Any], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise SpecError(f"field '{key}' must be a non-empty string")
    return value.strip()


def _str_tuple(value: Any, key: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise SpecError(f"field '{key}' must be a list of strings")
    return tuple(value)


def _section(data: dict[str, Any], key: str) -> dict[str, Any]:
    value = data.get(key, {})
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise SpecError(f"field '{key}' must be an object")
    return value


def _number(value: Any, key: str, default: float) -> float:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise SpecError(f"field '{key}' must be a positive number")
    return float(value)


def _focus(value: Any) -> str:
    if value in (None, ""):
        return ""
    if not isinstance(value, str):
        raise SpecError("field 'backend_contract.focus' must be a regex string")
    try:
        re.compile(value)
    except re.error as exc:
        raise SpecError(f"field 'backend_contract.focus' is not a valid regex: {exc}") from exc
    return value


def validate_blueprint(data: dict[str, Any], source_path: str = "") -> SpecBlueprint:
    if not isinstance(data, dict):
        raise SpecError("blueprint must be an object")
    spec_id = _require_str(data, "id")
    if not ID_PATTERN.match(spec_id):
        raise SpecError(f"field 'id' has invalid format: {spec_id!r}")
    task_class = _require_str(data, "task_class")
    if task_class not in TASK_CLASSES:
        raise SpecError(f"field 'task_class' must be one of {TASK_CLASSES}")
    source = data.get("library_source", "local")
    if source not in LIBRARY_SOURCES:
        raise SpecError(f"field 'library_source' must be one of {LIBRARY_SOURCES}")
    difficulty = data.get("difficulty") or ""
    if difficulty and difficulty not in DIFFICULTIES:
        raise SpecError(f"field 'difficulty' must be one of {DIFFICULTIES}")
    contract = _section(data, "backend_contract")
    oracle = _section(data, "oracle")
    budget = _section(data, "hardware_budget")
    allow_remote = budget.get("allow_remote", True)
    if not isinstance(allow_remote, bool):
        raise SpecError("field 'hardware_budget.allow_remote' must be a boolean")
    return SpecBlueprint(
        id=spec_id,
        task_class=task_class,
        backend_contract=BackendContract(
            files=_str_tuple(contract.get("files"), "backend_contract.files"),
            interface=str(contract.get("interface", "")),
            focus=_focus(contract.get("focus")),
        ),
        constraints=_str_tuple(data.get("constraints"), "constraints"),
        oracle=Oracle(command=str(oracle.get("command", "")), kind=str(oracle.get("kind", "shell")),
                      hidden_dir=str(oracle.get("hidden_dir", "") or "")),
        hardware_budget=HardwareBudget(
            vram_gb=_number(budget.get("vram_gb"), "hardware_budget.vram_gb", 24.0),
            ram_gb=_number(budget.get("ram_gb"), "hardware_budget.ram_gb", 24.0),
            allow_remote=allow_remote,
        ),
        library_source=source,
        game=_section(data, "game"),
        legacy_markdown=bool(data.get("legacy_markdown", False)),
        source_path=source_path,
        difficulty=difficulty,
        class_declared=bool(data.get("class_declared", True)),
    )


# ---------------------------------------------------------------- YAML subset

def _scalar(text: str) -> Any:
    text = text.strip()
    if text == "":
        return None
    if text[0] in "\"'" and text[-1] == text[0]:
        return text[1:-1]
    if text in ("true", "false"):
        return text == "true"
    if text in ("null", "~"):
        return None
    if text.startswith("[") or text.startswith("{"):
        return json.loads(text)
    try:
        return int(text)
    except ValueError:
        pass
    try:
        return float(text)
    except ValueError:
        return text


def _without_comment(line: str) -> str:
    """Drop a trailing ` # comment`, but not a # inside a quoted value."""
    quote = ""
    for i, ch in enumerate(line):
        if quote:
            if ch == quote and not (quote == '"' and line[i - 1] == "\\"):
                quote = ""
        elif ch in "\"'" and (i == 0 or line[i - 1] in " \t[,{:"):
            quote = ch
        elif ch == "#" and i and line[i - 1] in " \t":
            return line[:i]
    return line


def parse_yaml_subset(text: str) -> dict[str, Any]:
    """Parse two-level YAML: scalars, nested maps, and `- item` lists. No anchors."""
    root: dict[str, Any] = {}
    parent_key: str | None = None
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = _without_comment(raw).rstrip()
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        indented = line.startswith((" ", "\t"))
        stripped = line.strip()
        if not indented:
            key, sep, rest = stripped.partition(":")
            if not sep:
                raise SpecError(f"yaml line {lineno}: expected 'key: value'")
            parent_key = key.strip()
            root[parent_key] = _scalar(rest)
            continue
        if parent_key is None:
            raise SpecError(f"yaml line {lineno}: indented line without parent")
        if stripped.startswith("- "):
            if root[parent_key] is None:
                root[parent_key] = []
            if not isinstance(root[parent_key], list):
                raise SpecError(f"yaml line {lineno}: list item under a map")
            root[parent_key].append(_scalar(stripped[2:]))
            continue
        key, sep, rest = stripped.partition(":")
        if not sep:
            raise SpecError(f"yaml line {lineno}: expected 'key: value'")
        if root[parent_key] is None:
            root[parent_key] = {}
        if not isinstance(root[parent_key], dict):
            raise SpecError(f"yaml line {lineno}: map entry under a list")
        root[parent_key][key.strip()] = _scalar(rest)
    return root


# ---------------------------------------------------------------- legacy .md

FRONT_MATTER = re.compile(r"\A---\n(.*?)\n---\n", re.DOTALL)
# english-ok-begin: legacy specs carry Portuguese headings that must still be parsed
ORACLE_HEADING = re.compile(r"^#+\s*(oracle|or[aá]culo)\b.*$", re.IGNORECASE | re.MULTILINE)
CLASS_LINE = re.compile(r"^\s*(?:task_class|classe|class)\s*[:=]\s*([A-Z0-9_]+)", re.IGNORECASE | re.MULTILINE)
# english-ok-end
NEXT_SECTION = re.compile(r"^##+\s", re.MULTILINE)
ORACLE_COMMAND = re.compile(r"^[-*]\s*(?:comando|command):[ \t]*(\S.*)$", re.IGNORECASE | re.MULTILINE)  # english-ok: spec heading
FENCE = re.compile(r"```[a-z]*\n(.*?)```", re.DOTALL)


def _slug(name: str) -> str:
    slug = re.sub(r"[^a-z0-9._-]+", "-", name.lower()).strip("-.")
    return slug[:128] or "spec"


def _md_oracle(text: str) -> str:
    match = ORACLE_HEADING.search(text)
    if not match:
        return ""
    # only this section, and the line the gates read comes before any code block
    end = NEXT_SECTION.search(text, match.end())
    section = text[match.end():end.start() if end else len(text)]
    line = ORACLE_COMMAND.search(section)
    if line:
        return line.group(1).strip().strip("`").strip()
    fence = FENCE.search(section)
    return fence.group(1).strip() if fence else ""


def wrap_markdown(path: Path) -> SpecBlueprint:
    text = path.read_text(encoding="utf-8")
    front = FRONT_MATTER.match(text)
    data: dict[str, Any] = parse_yaml_subset(front.group(1)) if front else {}
    data.setdefault("id", _slug(path.stem))
    if "task_class" not in data:
        class_match = CLASS_LINE.search(text)
        found = class_match.group(1).upper() if class_match else ""
        data["task_class"] = found if found in TASK_CLASSES else DEFAULT_TASK_CLASS
        data["class_declared"] = found in TASK_CLASSES
    if "oracle" not in data:
        data["oracle"] = {"command": _md_oracle(text), "kind": "shell"}
    data["legacy_markdown"] = True
    return validate_blueprint(data, source_path=path.name)


def load_spec(path: str | Path) -> SpecBlueprint:
    spec_path = Path(path)
    if not spec_path.is_file():
        raise SpecError(f"spec not found: {spec_path.name}")
    suffix = spec_path.suffix.lower()
    if suffix == ".md":
        return wrap_markdown(spec_path)
    text = spec_path.read_text(encoding="utf-8")
    if suffix == ".json":
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise SpecError(f"invalid JSON: {exc}") from exc
        return validate_blueprint(data, source_path=spec_path.name)
    if suffix in (".yaml", ".yml"):
        return validate_blueprint(parse_yaml_subset(text), source_path=spec_path.name)
    raise SpecError(f"unsupported spec extension: {suffix}")


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[1] in ("-h", "--help"):
        print("Usage: lib_spec_schema.py <spec.(json|yaml|yml|md)>", file=sys.stderr)
        return 3
    try:
        blueprint = load_spec(argv[1])
    except SpecError as exc:
        print(json.dumps({"event": "spec_invalid", "error": str(exc)}), file=sys.stderr)
        return 1
    print(json.dumps(blueprint.to_dict(), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
