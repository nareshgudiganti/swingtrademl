"""#767: the /api/v1 OpenAPI contract may grow, but must not break what clients already use.

tests/snapshots/openapi_v1.json is the promised contract. The live app must not remove or change
anything in it. If a break is deliberate, regenerate on purpose:
    cd backend && PYTHONPATH=src python scripts/update_openapi_snapshot.py
and say why in the PR. See also docs/ai notes on API compatibility (target architecture section 14).
"""

from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parents[1] / "scripts" / "update_openapi_snapshot.py"
_spec = importlib.util.spec_from_file_location("update_openapi_snapshot", _PATH)
tool = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tool)

HOW_TO_UPDATE = (
    "If this change is deliberate, regenerate the snapshot and commit it with the PR, explaining the break:\n"
    "    cd backend && PYTHONPATH=src python scripts/update_openapi_snapshot.py\n"
    "Generate it with the versions in backend/constraints.txt (CI uses them).\n"
    "Note: renaming a route handler function renames FastAPI's generated Body_* request schema, which shows "
    "up here as a removed schema."
)


@pytest.fixture(scope="module")
def committed() -> dict:
    return json.loads(tool.SNAPSHOT.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def live() -> dict:
    return tool.normalize(tool.build_live_spec())


def _first_operation(snap, *, need_request=False):
    for path, ops in snap["paths"].items():
        for method, op in ops.items():
            if need_request and not op["request"]:
                continue
            return path, method, op
    raise AssertionError("snapshot has no operations")


def _schema_with(snap, pred):
    for name, s in snap["schemas"].items():
        if pred(s):
            return name, s
    raise AssertionError("no schema matched in snapshot")


def test_live_api_does_not_break_the_snapshot(committed, live):
    breaks = tool.breaking_changes(committed, live)
    assert not breaks, "Breaking API changes:\n  " + "\n  ".join(breaks) + "\n" + HOW_TO_UPDATE
    assert tool.dump(committed) == tool.dump(live), (
        "API changed but snapshot not regenerated: run scripts/update_openapi_snapshot.py\n" + HOW_TO_UPDATE
    )


def test_snapshot_generation_is_deterministic(live):
    assert tool.dump(live) == tool.dump(tool.normalize(tool.build_live_spec()))


def test_snapshot_covers_the_v1_api(committed):
    assert len(committed["paths"]) > 100
    assert all(p.startswith(tool.PREFIX) for p in committed["paths"])


def test_identical_spec_has_no_breaks(committed):
    assert tool.breaking_changes(committed, copy.deepcopy(committed)) == []


def test_removed_path_is_caught(committed):
    new = copy.deepcopy(committed)
    path, _, _ = _first_operation(new)
    del new["paths"][path]
    assert f"route removed: {path}" in tool.breaking_changes(committed, new)


def test_removed_method_is_caught(committed):
    new = copy.deepcopy(committed)
    path, method, _ = _first_operation(new)
    del new["paths"][path][method]
    assert any("method removed" in b for b in tool.breaking_changes(committed, new))


def test_removed_response_field_is_caught(committed):
    name, s = _schema_with(committed, lambda s: s.get("properties"))
    field = next(iter(s["properties"]))
    new = copy.deepcopy(committed)
    del new["schemas"][name]["properties"][field]
    assert any(f"field '{field}' removed" in b for b in tool.breaking_changes(committed, new))


def test_changed_field_type_is_caught(committed):
    name, s = _schema_with(committed, lambda s: any("type" in p for p in s.get("properties", {}).values()))
    field = next(f for f, p in s["properties"].items() if "type" in p)
    new = copy.deepcopy(committed)
    new["schemas"][name]["properties"][field]["type"] = "planted-other-type"
    assert any("type changed" in b and field in b for b in tool.breaking_changes(committed, new))


def test_removed_enum_value_is_caught(committed):
    name, _ = _schema_with(
        committed,
        lambda s: (
            any(len(p.get("enum", [])) > 1 for p in s.get("properties", {}).values())
            or len(s.get("enum", [])) > 1
        ),
    )
    new = copy.deepcopy(committed)
    target = new["schemas"][name]
    holder = (
        target
        if len(target.get("enum", [])) > 1
        else next(p for p in target["properties"].values() if len(p.get("enum", [])) > 1)
    )
    holder["enum"] = holder["enum"][1:]
    assert any("enum value(s) removed" in b for b in tool.breaking_changes(committed, new))


def _request_schema_name(snap, *, with_optional=False):
    for ops in snap["paths"].values():
        for op in ops.values():
            for s in (op["request"] or {"content": {}})["content"].values():
                ref = s.get("$ref")
                sch = snap["schemas"].get(ref, {})
                has_optional = set(sch.get("properties", {})) - set(sch.get("required", []))
                if ref and sch.get("properties") and (has_optional or not with_optional):
                    return ref
    raise AssertionError("no request body schema")


def test_new_required_request_field_is_caught(committed):
    name = _request_schema_name(committed)
    new = copy.deepcopy(committed)
    new["schemas"][name]["properties"]["planted_new_field"] = {"type": "string"}
    new["schemas"][name]["required"] = sorted(
        [*new["schemas"][name].get("required", []), "planted_new_field"]
    )
    assert any("new required field 'planted_new_field'" in b for b in tool.breaking_changes(committed, new))


def test_optional_request_field_made_required_is_caught(committed):
    name = _request_schema_name(committed, with_optional=True)
    sch = committed["schemas"][name]
    field = sorted(set(sch["properties"]) - set(sch.get("required", [])))[0]
    new = copy.deepcopy(committed)
    new["schemas"][name]["required"] = sorted([*sch.get("required", []), field])
    assert any(f"field '{field}' became required" in b for b in tool.breaking_changes(committed, new))


def test_additive_changes_pass(committed):
    new = copy.deepcopy(committed)
    # a new route, a new optional request field, a new response field and an extra enum value are all fine
    new["paths"]["/api/v1/planted/new-route"] = {
        "get": {"parameters": {}, "request": None, "responses": {"200": {}}}
    }
    name = _request_schema_name(committed)
    new["schemas"][name]["properties"]["planted_optional"] = {"type": "string"}
    out_name, _ = _schema_with(
        committed, lambda s: any(len(p.get("enum", [])) > 1 for p in s.get("properties", {}).values())
    )
    next(p for p in new["schemas"][out_name]["properties"].values() if len(p.get("enum", [])) > 1)[
        "enum"
    ].append("PLANTED")
    new["schemas"]["PlantedNewSchema"] = {
        "type": "object",
        "properties": {"x": {"type": "string"}},
        "required": ["x"],
    }
    assert tool.breaking_changes(committed, new) == []


def _mini(request_prop: dict, response_prop: dict) -> dict:
    op = {
        "parameters": {},
        "request": {"required": True, "content": {"application/json": {"$ref": "Req"}}},
        "responses": {"200": {"application/json": {"$ref": "Res"}}},
    }
    return {
        "paths": {"/api/v1/x": {"post": op}},
        "schemas": {
            "Req": {"type": "object", "properties": {"f": request_prop}},
            "Res": {"type": "object", "properties": {"f": response_prop}, "required": ["f"]},
        },
    }


STR = {"type": "string"}
STR_OR_NULL = {"anyOf": [{"type": "string"}, {"type": "null"}]}


def test_direction_aware_safe_changes_pass():
    """A request field becoming optional-nullable, and a response field becoming always a string, are safe."""
    old = _mini(STR, STR_OR_NULL)
    new = _mini(STR_OR_NULL, STR)
    assert tool.breaking_changes(old, new) == []


def test_direction_aware_unsafe_opposites_fail():
    """A request field that stops accepting null, and a response field that may now be null, break clients."""
    old = _mini(STR_OR_NULL, STR)
    new = _mini(STR, STR_OR_NULL)
    breaks = tool.breaking_changes(old, new)
    assert any("schema Res.f" in b and "type changed" in b for b in breaks)
    assert any("schema Req.f" in b and "type changed" in b for b in breaks)


def _optional(inner: dict) -> dict:
    return {"anyOf": [inner, {"type": "null"}]}


def test_changes_inside_optional_fields_are_caught():
    cases = {
        "datetime to date": (
            _optional({"type": "string", "format": "date-time"}),
            _optional({"type": "string", "format": "date"}),
        ),
        "list of int to list of str": (
            _optional({"type": "array", "items": {"type": "integer"}}),
            _optional({"type": "array", "items": {"type": "string"}}),
        ),
        "inline object loses a field": (
            _optional({"type": "object", "properties": {"a": {"type": "string"}, "b": {"type": "string"}}}),
            _optional({"type": "object", "properties": {"a": {"type": "string"}}}),
        ),
        "optional enum loses a value": (
            _optional({"type": "string", "enum": ["A", "B"]}),
            _optional({"type": "string", "enum": ["A"]}),
        ),
    }
    for label, (was, now) in cases.items():
        assert tool.breaking_changes(_mini(was, was), _mini(now, now)), label


def test_additive_changes_inside_optional_fields_still_pass():
    obj = _optional({"type": "object", "properties": {"a": {"type": "string"}}})
    bigger = _optional({"type": "object", "properties": {"a": {"type": "string"}, "b": {"type": "string"}}})
    enum_a = _optional({"type": "string", "enum": ["A"]})
    enum_ab = _optional({"type": "string", "enum": ["A", "B"]})
    assert tool.breaking_changes(_mini(obj, obj), _mini(bigger, bigger)) == []
    assert tool.breaking_changes(_mini(enum_a, enum_a), _mini(enum_ab, enum_ab)) == []


TYPED_MAP = {
    "type": "object",
    "additionalProperties": {"type": "array", "items": {"type": "object", "additionalProperties": True}},
}
UNTYPED_MAP = {"type": "object", "additionalProperties": True}


def _map_snapshot(request_prop: dict, response_body: dict) -> dict:
    snap = _mini(request_prop, STR)
    snap["paths"]["/api/v1/x"]["post"]["responses"]["200"] = {"application/json": response_body}
    return snap


def test_a_response_map_that_loses_its_value_type_is_a_break():
    """The exact alert-health case: a map of arrays of objects became an untyped map."""
    old = _map_snapshot(STR, TYPED_MAP)
    breaks = tool.breaking_changes(old, _map_snapshot(STR, UNTYPED_MAP))
    assert any("response 200" in b and "additionalProperties loosened" in b for b in breaks)


def test_a_response_map_that_gains_a_value_type_is_safe():
    assert tool.breaking_changes(_map_snapshot(STR, UNTYPED_MAP), _map_snapshot(STR, TYPED_MAP)) == []


def test_a_request_map_may_loosen_but_not_tighten():
    assert tool.breaking_changes(_map_snapshot(TYPED_MAP, STR), _map_snapshot(UNTYPED_MAP, STR)) == []
    breaks = tool.breaking_changes(_map_snapshot(UNTYPED_MAP, STR), _map_snapshot(TYPED_MAP, STR))
    assert any("additionalProperties tightened" in b for b in breaks)


def test_a_changed_map_value_type_is_checked_inside():
    other = {"type": "object", "additionalProperties": {"type": "array", "items": {"type": "string"}}}
    breaks = tool.breaking_changes(_map_snapshot(STR, TYPED_MAP), _map_snapshot(STR, other))
    assert any("type changed" in b for b in breaks)


def test_an_unchanged_union_of_a_date_and_a_date_time_string_reports_nothing():
    union = {
        "anyOf": [
            {"type": "string", "format": "date"},
            {"type": "string", "format": "date-time"},
            {"type": "null"},
        ]
    }
    assert tool.breaking_changes(_mini(union, union), _mini(union, union)) == []
    reordered = {"anyOf": list(reversed(union["anyOf"]))}
    assert tool.breaking_changes(_mini(union, union), _mini(reordered, reordered)) == []


def test_changing_one_option_of_a_union_of_two_strings_is_still_caught():
    was = {"anyOf": [{"type": "string", "format": "date"}, {"type": "string", "format": "date-time"}]}
    now = {"anyOf": [{"type": "string", "format": "date"}, {"type": "string", "format": "time"}]}
    assert tool.breaking_changes(_mini(was, was), _mini(now, now))


def _with_model(snap: dict, name: str = "Model") -> dict:
    snap["schemas"][name] = {"type": "object", "properties": {"a": {"type": "string"}}}
    return snap


def test_an_untyped_response_object_becoming_a_named_model_is_a_safe_tightening():
    """The alert-health case after #791: a plain object response became a typed model."""
    old = _map_snapshot(STR, {"type": "object", "additionalProperties": True})
    new = _with_model(_map_snapshot(STR, {"$ref": "Model"}))
    assert tool.breaking_changes(old, new) == []


def test_a_named_model_response_becoming_an_untyped_object_is_still_a_break():
    old = _with_model(_map_snapshot(STR, {"$ref": "Model"}))
    new = _map_snapshot(STR, {"type": "object", "additionalProperties": True})
    assert tool.breaking_changes(old, new)  # the model's fields are gone from the response


def test_a_response_changing_from_one_model_to_another_is_still_reported():
    old = _with_model(_map_snapshot(STR, {"$ref": "Model"}))
    new = _with_model(_with_model(_map_snapshot(STR, {"$ref": "Other"})), "Other")
    assert tool.breaking_changes(old, new)


def test_a_file_upload_is_one_spelling_whatever_the_fastapi_version():
    older = {"type": "string", "contentMediaType": "application/octet-stream"}
    newer = {"type": "string", "contentMediaType": "application/octet-stream", "format": "binary"}
    assert tool._schema(older) == tool._schema(newer) == {"type": "string", "format": "binary"}


def test_the_pins_are_read_from_constraints_text():
    text = "fastapi==0.165.1\npydantic==2.14.4  # core\nuvicorn==0.1\n# starlette==9\nstarlette==1.10.0\n"
    assert tool.pinned_versions(text) == {"fastapi": "0.165.1", "pydantic": "2.14.4", "starlette": "1.10.0"}


def test_a_wrong_version_is_named_in_plain_words(monkeypatch):
    monkeypatch.setattr(
        tool, "installed_versions", lambda: {"fastapi": "0.1.0", "pydantic": "9.9.9", "starlette": "9.9.9"}
    )
    monkeypatch.setattr(tool, "pinned_versions", lambda _text: {"fastapi": "0.165.1", "pydantic": "9.9.9"})
    assert tool.version_mismatches() == ["fastapi: installed 0.1.0, constraints.txt pins 0.165.1"]


def test_an_upload_with_another_format_is_not_folded_into_binary():
    other = {"type": "string", "contentMediaType": "application/octet-stream", "format": "byte"}
    assert tool._schema(other) == other
    assert tool._schema({"type": "string", "format": "binary"}) == {"type": "string", "format": "binary"}


def test_regenerating_in_the_wrong_environment_is_refused_and_writes_nothing(monkeypatch, tmp_path, capsys):
    target = tmp_path / "openapi_v1.json"
    target.write_text("committed contents\n", encoding="utf-8")
    monkeypatch.setattr(tool, "SNAPSHOT", target)
    monkeypatch.setattr(
        tool, "version_mismatches", lambda: ["fastapi: installed 0.1.0, constraints.txt pins 0.165.1"]
    )
    monkeypatch.setattr(tool, "build_live_spec", lambda: pytest.fail("the app must not even be built"))
    monkeypatch.setattr(tool.sys, "argv", ["update_openapi_snapshot.py"])
    assert tool.main() == 2
    assert target.read_text(encoding="utf-8") == "committed contents\n"
    assert "fastapi: installed 0.1.0, constraints.txt pins 0.165.1" in capsys.readouterr().err
