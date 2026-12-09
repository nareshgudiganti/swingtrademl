"""Regenerate the committed /api/v1 OpenAPI snapshot (#767). Run it ON PURPOSE.

    cd backend && PYTHONPATH=src python scripts/update_openapi_snapshot.py

The snapshot (tests/snapshots/openapi_v1.json) is what clients were promised. tests/test_openapi_snapshot.py
fails when the live API removes or changes something from it. If the break is deliberate (a versioned,
announced change), run this script and commit the new snapshot in the same PR, saying why in the PR text.
Additive changes (new routes, new optional fields) never need it; run it anyway to keep the file current.

GENERATE IT WITH THE PINNED VERSIONS. The schema text depends on the FastAPI and Pydantic versions; CI uses
`backend/constraints.txt`. So regenerate in an environment built the same way:

    cd backend && pip install --constraint constraints.txt -e ".[dev]"

The script reads the FastAPI and Pydantic pins from constraints.txt and refuses to write the snapshot when the
installed versions differ (`--allow-other-versions` overrides, for a throwaway look only). One known spelling
difference (a file upload as `contentMediaType` or `format: binary`) is normalised away, so the file does not
change for that alone; every other difference is a real one and is compared exactly.

This module also holds the normaliser and the comparison, which the test imports.
"""

from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
SNAPSHOT = BACKEND / "tests" / "snapshots" / "openapi_v1.json"
PREFIX = "/api/v1"
METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")
# Wording and examples churn without changing the contract, so they are not part of the snapshot.
_DROP = {"title", "description", "example", "examples", "default", "summary", "externalDocs", "deprecated"}


def build_live_spec() -> dict:
    """The app's OpenAPI document, built in the safe test environment (never the developer's .env)."""
    sys.path.insert(0, str(BACKEND / "tests"))
    sys.path.insert(0, str(BACKEND / "src"))
    import _env_safety

    _env_safety.pin_safe_environment(os.environ)
    from swing_trade_ml.main import app

    return app.openapi()


def _ref_name(ref: str) -> str:
    return ref.rsplit("/", 1)[-1]


def _schema(node):
    """A schema reduced to what a client depends on: type, format, enum, required, properties, items, refs."""
    if isinstance(node, list):
        return [_schema(n) for n in node]
    if not isinstance(node, dict):
        return node
    out = {}
    for key, value in node.items():
        if key in _DROP:
            continue
        if key == "$ref":
            out["$ref"] = _ref_name(value)
        elif key == "properties":
            out[key] = {name: _schema(sub) for name, sub in value.items()}
        elif key == "required":
            out[key] = sorted(value)
        elif key == "enum":
            out[key] = sorted(value, key=repr)
        elif key in ("anyOf", "oneOf", "allOf"):
            out[key] = sorted((_schema(s) for s in value), key=lambda s: json.dumps(s, sort_keys=True))
        else:
            out[key] = _schema(value)
    # One file upload, two spellings by FastAPI version: older say contentMediaType, newer both that and
    # format "binary". They are the same thing to a client, so the snapshot keeps one spelling.
    # Fold only a plain upload: a different `format` beside it means something else and is kept as it is.
    plain = out.get("format") in (None, "binary")
    if plain and out.get("contentMediaType") == "application/octet-stream" and out.get("type") == "string":
        del out["contentMediaType"]
        out["format"] = "binary"
    return out


def _body_schemas(content: dict | None) -> dict:
    return {ctype: _schema(body.get("schema", {})) for ctype, body in sorted((content or {}).items())}


def normalize(spec: dict) -> dict:
    paths: dict = {}
    for path, item in sorted(spec["paths"].items()):
        if not path.startswith(PREFIX):
            continue
        ops: dict = {}
        for method in METHODS:
            op = item.get(method)
            if op is None:
                continue
            body = op.get("requestBody")
            ops[method] = {
                "parameters": {
                    f"{p['in']}:{p['name']}": {
                        "required": bool(p.get("required")),
                        "schema": _schema(p.get("schema", {})),
                    }
                    for p in sorted(op.get("parameters", []), key=lambda p: (p["in"], p["name"]))
                },
                "request": (
                    {"required": bool(body.get("required")), "content": _body_schemas(body.get("content"))}
                    if body
                    else None
                ),
                "responses": {
                    code: _body_schemas(r.get("content"))
                    for code, r in sorted(op.get("responses", {}).items())
                },
            }
        paths[path] = ops
    schemas = {name: _schema(s) for name, s in sorted(spec.get("components", {}).get("schemas", {}).items())}
    return {"paths": paths, "schemas": schemas}


def _refs(node, found: set) -> None:
    if isinstance(node, dict):
        for k, v in node.items():
            if k == "$ref":
                found.add(v)
            else:
                _refs(v, found)
    elif isinstance(node, list):
        for v in node:
            _refs(v, found)


def _reachable(start: set, schemas: dict) -> set:
    seen: set = set()
    todo = list(start)
    while todo:
        name = todo.pop()
        if name in seen or name not in schemas:
            continue
        seen.add(name)
        more: set = set()
        _refs(schemas[name], more)
        todo.extend(more)
    return seen


def _io_schemas(snap: dict) -> tuple[set, set]:
    """Schema names a client SENDS (request bodies, parameters) and RECEIVES (responses)."""
    sent: set = set()
    got: set = set()
    for ops in snap["paths"].values():
        for op in ops.values():
            _refs(op["parameters"], sent)
            _refs(op["request"], sent)
            _refs(op["responses"], got)
    return _reachable(sent, snap["schemas"]), _reachable(got, snap["schemas"])


def _kinds(node: dict) -> set[str]:
    """What a node may be: its type, or $ref name, or all the anyOf/oneOf options. {"*"} = unconstrained."""
    found: set[str] = set()
    if "$ref" in node:
        found.add("ref:" + node["$ref"])
    if isinstance(node.get("type"), str):
        found.add(node["type"])
    for key in ("anyOf", "oneOf"):
        for option in node.get(key, []):
            found |= _kinds(option) if isinstance(option, dict) else {"*"}
    return found or {"*"}


# The schemas of the two snapshots being compared, so a $ref can be read as the type it names.
_SCHEMAS: dict[str, dict] = {"old": {}, "new": {}}


def _has_ref(kinds: set[str]) -> bool:
    return any(k.startswith("ref:") for k in kinds)


def _base_kinds(kinds: set[str], schemas: dict) -> set[str]:
    """Replace each ref:Name by the type that schema declares (an object stays an object)."""
    out = set()
    for k in kinds:
        if k.startswith("ref:"):
            base = schemas.get(k[4:], {}).get("type")
            out.add(base if isinstance(base, str) else k)
        else:
            out.add(k)
    return out


def _covers(wide: set[str], narrow: set[str]) -> bool:
    return "*" in wide or narrow <= wide


def _compare_kinds(where: str, old: dict, new: dict, sent: bool, received: bool, out: list) -> None:
    """Requests may widen (accept more), responses may narrow (promise less variety); the opposite breaks."""
    ko, kn = _kinds(old), _kinds(new)
    if ko == kn:
        return
    if not (_has_ref(ko) and _has_ref(kn)):
        # An inline object that became a named model (or back) is the same kind of thing: judge by base type.
        bo, bn = _base_kinds(ko, _SCHEMAS["old"]), _base_kinds(kn, _SCHEMAS["new"])
        if bo == bn:
            return
        ko, kn = bo, bn
    if sent and not received:
        ok = _covers(kn, ko)
    elif received and not sent:
        ok = _covers(ko, kn)
    else:  # used both ways: it must stay the same
        ok = False
    if not ok:
        out.append(f"{where}: type changed from {sorted(ko)} to {sorted(kn)}")


def _leaves(node: dict) -> list[dict]:
    """The concrete options of a node: the node itself, or every leaf under its anyOf/oneOf (Optional[X])."""
    options = node.get("anyOf") or node.get("oneOf")
    if not options:
        return [node]
    return [leaf for option in options if isinstance(option, dict) for leaf in _leaves(option)]


def _compare_schema(where: str, old, new, sent: bool, received: bool, out: list) -> None:
    """Append plain-English breaking changes between two normalised schema nodes."""
    if isinstance(old, dict) and isinstance(new, dict):
        _compare_kinds(where, old, new, sent, received, out)
        # Look INSIDE each option (Optional[date], Optional[list[int]], an inline object): pair old and new
        # options of the same kind and compare them. Referenced schemas are compared by name elsewhere.
        # Identical options pair with each other first (so a union holding a date and a date-time string, both
        # of type string, compares cleanly); only what is left over is paired by kind and compared.
        olds = [leaf for leaf in _leaves(old) if "$ref" not in leaf]
        news = [leaf for leaf in _leaves(new) if "$ref" not in leaf]
        for leaf in list(olds):
            if leaf in news:
                olds.remove(leaf)
                news.remove(leaf)
        for old_leaf in olds:
            for new_leaf in news:
                if _kinds(new_leaf) == _kinds(old_leaf):
                    _compare_leaf(where, old_leaf, new_leaf, sent, received, out)
                    news.remove(new_leaf)
                    break
    elif old != new:
        out.append(f"{where}: changed")


def _compare_leaf(where: str, old: dict, new: dict, sent: bool, received: bool, out: list) -> None:
    for key in ("format", "const"):
        if old.get(key) != new.get(key) and key in old:
            out.append(f"{where}: {key} changed from {old[key]!r} to {new.get(key)!r}")
    if "enum" in old:
        gone = [v for v in old["enum"] if v not in new.get("enum", old["enum"])]
        if gone:
            out.append(f"{where}: enum value(s) removed: {gone}")
    for name, sub in old.get("properties", {}).items():
        if name not in new.get("properties", {}):
            out.append(f"{where}: field '{name}' removed")
        else:
            _compare_schema(f"{where}.{name}", sub, new["properties"][name], sent, received, out)
    old_req, new_req = set(old.get("required", [])), set(new.get("required", []))
    for name in sorted(new_req - old_req):
        if sent and name in old.get("properties", {}):
            out.append(f"{where}: field '{name}' became required")
        elif sent:
            out.append(f"{where}: new required field '{name}'")
    if received:
        for name in sorted(old_req - new_req):
            if name in new.get("properties", {}):
                out.append(f"{where}: field '{name}' is no longer always present")
    if isinstance(old.get("additionalProperties"), dict):  # a map whose values are typed
        was, now = old["additionalProperties"], new.get("additionalProperties")
        if isinstance(now, dict):
            _compare_schema(f"{where}{{}}", was, now, sent, received, out)
        else:  # the values are now untyped (True, or no longer described)
            if (
                received or not sent
            ):  # clients that read the values lose their type; only a pure request may loosen
                out.append(f"{where}: map values were typed, now untyped (additionalProperties loosened)")
    elif old.get("additionalProperties") is True and isinstance(new.get("additionalProperties"), dict):
        if sent:  # an untyped map the client may SEND is now restricted to typed values
            out.append(f"{where}: map values were untyped, now typed (additionalProperties tightened)")
    if "items" in old:
        _compare_schema(f"{where}[]", old["items"], new.get("items", {}), sent, received, out)


def breaking_changes(old: dict, new: dict) -> list[str]:
    """Every way `new` breaks what `old` promised. Empty list means only additive (or no) change."""
    out: list[str] = []
    _SCHEMAS["old"], _SCHEMAS["new"] = old["schemas"], new["schemas"]
    for path, ops in old["paths"].items():
        if path not in new["paths"]:
            out.append(f"route removed: {path}")
            continue
        for method, op in ops.items():
            where = f"{method.upper()} {path}"
            cur = new["paths"][path].get(method)
            if cur is None:
                out.append(f"{where}: method removed")
                continue
            for pname, p in op["parameters"].items():
                if pname not in cur["parameters"]:
                    out.append(f"{where}: parameter '{pname}' removed")
                    continue
                if cur["parameters"][pname]["required"] and not p["required"]:
                    out.append(f"{where}: parameter '{pname}' became required")
                _compare_schema(
                    f"{where} parameter '{pname}'",
                    p["schema"],
                    cur["parameters"][pname]["schema"],
                    True,
                    False,
                    out,
                )
            for pname, p in cur["parameters"].items():
                if p["required"] and pname not in op["parameters"]:
                    out.append(f"{where}: new required parameter '{pname}'")
            if op["request"] and not cur["request"]:
                out.append(f"{where}: request body removed")
            elif cur["request"] and not op["request"] and cur["request"]["required"]:
                out.append(f"{where}: new required request body")
            elif op["request"]:
                if cur["request"]["required"] and not op["request"]["required"]:
                    out.append(f"{where}: request body became required")
                for ctype, s in op["request"]["content"].items():
                    if ctype not in cur["request"]["content"]:
                        out.append(f"{where}: request content type {ctype} removed")
                    else:
                        _compare_schema(
                            f"{where} request", s, cur["request"]["content"][ctype], True, False, out
                        )
            for code, content in op["responses"].items():
                if code not in cur["responses"]:
                    out.append(f"{where}: response {code} removed")
                    continue
                for ctype, s in content.items():
                    if ctype not in cur["responses"][code]:
                        out.append(f"{where}: response {code} content type {ctype} removed")
                    else:
                        _compare_schema(
                            f"{where} response {code}", s, cur["responses"][code][ctype], False, True, out
                        )
    sent_old, got_old = _io_schemas(old)
    for name, schema in old["schemas"].items():
        if name not in new["schemas"]:
            out.append(f"schema removed: {name}")
        else:
            _compare_schema(
                f"schema {name}", schema, new["schemas"][name], name in sent_old, name in got_old, out
            )
    return sorted(set(out))


def dump(snap: dict) -> str:
    return json.dumps(snap, indent=1, sort_keys=True, ensure_ascii=False) + "\n"


PINNED = ("fastapi", "pydantic", "starlette")


def pinned_versions(text: str) -> dict[str, str]:
    """name -> version for the packages the schema text depends on, from the lines of a constraints file."""
    found: dict[str, str] = {}
    for line in text.splitlines():
        name, sep, version = line.split("#", 1)[0].strip().partition("==")
        if sep and name.strip().lower() in PINNED:
            found[name.strip().lower()] = version.strip()
    return found


def installed_versions() -> dict[str, str]:
    from importlib.metadata import version

    return {name: version(name) for name in PINNED}


def version_mismatches() -> list[str]:
    """Plain sentences for every pinned package whose installed version is not the constraints.txt one."""
    want = pinned_versions((BACKEND / "constraints.txt").read_text(encoding="utf-8"))
    have = installed_versions()
    return [
        f"{n}: installed {have[n]}, constraints.txt pins {v}" for n, v in sorted(want.items()) if have[n] != v
    ]


def main() -> int:
    if "--allow-other-versions" not in sys.argv:
        wrong = version_mismatches()
        if wrong:
            print(
                "Refusing to write the snapshot: this environment is not the pinned one ("
                + "; ".join(wrong)
                + ").\n"
                'Build it with: cd backend && pip install --constraint constraints.txt -e ".[dev]"',
                file=sys.stderr,
            )
            return 2
    snap = normalize(copy.deepcopy(build_live_spec()))
    SNAPSHOT.parent.mkdir(parents=True, exist_ok=True)
    SNAPSHOT.write_text(dump(snap), encoding="utf-8", newline="\n")
    print(f"wrote {SNAPSHOT} ({len(snap['paths'])} paths, {len(snap['schemas'])} schemas)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
