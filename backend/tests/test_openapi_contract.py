"""OpenAPI response-envelope contract guard.

Runs in the standard backend-tests job (no live server, no codegen). It pins
the ``{data, error, meta}`` envelope into the OpenAPI schema so the contract
can't silently regress to ``response_model=None`` (which types every response
as ``unknown`` on the frontend and defeats the api-types.ts single source).

Structural, not byte-exact — so it's stable across FastAPI patch versions.
Byte-level freshness of ``openapi.json`` / ``api-types.ts`` is the CI
regen-diff gate's job (``.github/workflows/contract.yml``).
"""

from __future__ import annotations

import ast
import json
import pathlib

import pytest

from backend.app.main import create_app

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
COMMITTED_OPENAPI = REPO_ROOT / "openapi.json"


@pytest.fixture(scope="module")
def spec() -> dict:
    return create_app().openapi()


# Curated core endpoints → the payload model their envelope must wrap.
# Keeps the highest-value surfaces pinned; the empty-200 sweep below covers the
# rest so nothing regresses to `unknown`.
CORE_CONTRACT = {
    ("post", "/api/v1/risk/score_from_active"): "ScoreResponse",
    ("post", "/api/v1/risk/report_from_active"): "RiskReportOut",
    ("post", "/api/v1/risk/scenarios"): "ScenariosOut",
    ("post", "/api/v1/risk/var_backtest"): "VarBacktestOut",
    ("post", "/api/v1/risk/alerts"): "RiskAlertsOutput",
    ("post", "/api/v1/quant/attribution"): "AttributionResponse",
    ("post", "/api/v1/options/analyze"): "OptionAnalyzeResponse",
    ("get", "/api/v1/macro/regime"): "RegimeResponse",
    ("get", "/api/v1/market/prices"): "PricesResponse",
    ("get", "/api/v1/ml/regime"): "MLRegimeOut",
    ("post", "/api/v1/public/risk_check"): "PublicRiskCheckOut",
    # These three routers each expose sibling endpoints with DIFFERENT payloads;
    # pin them so a bulk annotation can't reuse the wrong model (a real review
    # find). institutions/{top,cik} return their own models, not SmartMoneyOut.
    ("get", "/api/v1/institutions/top"): "TopInstitutionsOut",
    ("get", "/api/v1/institutions/{cik}"): "InstitutionDetailOut",
    ("post", "/api/v1/quant/backtest"): "BacktestResponse",
    ("post", "/api/v1/options/explain"): "OptionExplainOutput",
    ("post", "/api/v1/copilot/ask"): "CopilotAnswer",
}


def _json200_schema(op: dict) -> dict | None:
    content = op.get("responses", {}).get("200", {}).get("content", {})
    j = content.get("application/json")
    return j.get("schema") if isinstance(j, dict) else None


@pytest.mark.parametrize("key,model", list(CORE_CONTRACT.items()))
def test_core_endpoint_wraps_expected_model(spec, key, model):
    verb, path = key
    op = spec["paths"][path][verb]
    schema = _json200_schema(op)
    ref = (schema or {}).get("$ref", "")
    assert (
        ref == f"#/components/schemas/Envelope_{model}_"
    ), f"{verb.upper()} {path} 200 must be Envelope[{model}], got {ref or schema!r}"


def test_envelope_shape_documented(spec):
    """The Envelope_ScoreResponse_ component must carry data/error/meta with a
    typed (non-`unknown`) data payload."""
    env = spec["components"]["schemas"]["Envelope_ScoreResponse_"]
    assert set(["data", "error", "meta"]).issubset(env["properties"])
    data = env["properties"]["data"]
    refs = [x.get("$ref", "") for x in data.get("anyOf", [])]
    assert any(r.endswith("/ScoreResponse") for r in refs), data


def test_no_main_endpoint_returns_untyped_200(spec):
    """Guard against a route regressing to response_model=None (→ `unknown`).
    Every /api/v1 JSON 200 must reference a schema."""
    offenders = []
    for path, ops in spec["paths"].items():
        if not path.startswith("/api/v1"):
            continue
        for verb, op in ops.items():
            if verb not in ("get", "post", "put", "delete", "patch"):
                continue
            schema = _json200_schema(op)
            if schema is None:
                continue  # no JSON 200 declared (bodyless) — fine
            if not (schema.get("$ref") or schema.get("type") or schema.get("anyOf")):
                offenders.append(f"{verb.upper()} {path}")
    assert not offenders, f"untyped (response_model=None?) 200 responses: {offenders}"


def _typed_text_fields(spec: dict, schema: dict, seen: tuple[str, ...] = ()) -> set[str]:
    """Names of the request fields that take any text the caller types: strings
    with no pattern, format or fixed choices."""
    if "$ref" in schema:
        name = schema["$ref"].rsplit("/", 1)[-1]
        if name in seen:
            return set()
        return _typed_text_fields(spec, spec["components"]["schemas"][name], (*seen, name))
    found: set[str] = set()
    for branch in [*schema.get("anyOf", []), *schema.get("oneOf", []), *schema.get("allOf", [])]:
        found |= _typed_text_fields(spec, branch, seen)
    for name, field in schema.get("properties", {}).items():
        variants = [field, *field.get("anyOf", [])]
        if any(
            v.get("type") == "string" and not {"pattern", "format", "enum", "const"} & set(v)
            for v in variants
        ):
            found.add(name)
        found |= _typed_text_fields(spec, field, seen)
        for v in variants:
            if isinstance(v.get("items"), dict):
                found |= _typed_text_fields(spec, v["items"], seen)
    return found


# Typed text that is not a question: a receipt the server signed, a chart label.
NOT_A_QUESTION = {"record", "label"}


def test_ask_is_the_only_copilot_endpoint_that_can_call_a_model(spec):
    """In ``/copilot/ask`` a model picks ids of sentences the server wrote. A
    second Copilot endpoint that takes a typed question, or Copilot code that
    asks for a model elsewhere, is a way for free model text to reach a user."""
    takes_a_question = {
        path
        for path, ops in spec["paths"].items()
        if path.startswith("/api/v1/copilot")
        for op in ops.values()
        for body in [op.get("requestBody", {}).get("content", {}).get("application/json", {})]
        if _typed_text_fields(spec, body.get("schema", {})) - NOT_A_QUESTION
    }
    assert takes_a_question == {"/api/v1/copilot/ask"}

    callers = set()
    for source in sorted((REPO_ROOT / "backend" / "app").rglob("copilot*.py")):
        for node in ast.walk(ast.parse(source.read_text())):
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                names = {getattr(n, "id", getattr(n, "attr", "")) for n in ast.walk(node)}
                if "get_llm_callable" in names:
                    callers.add(node.name)
    assert callers == {"copilot_ask_endpoint"}


def _contract_map(spec: dict) -> dict[str, str]:
    """Version-stable projection: (VERB path) → 200 response schema $ref.

    Ignores everything FastAPI renders differently across patch versions
    (descriptions, examples, ordering) so this compares only the contract that
    matters: which endpoints exist and what envelope they return."""
    out: dict[str, str] = {}
    for path, ops in spec["paths"].items():
        for verb, op in ops.items():
            if verb not in ("get", "post", "put", "delete", "patch"):
                continue
            schema = _json200_schema(op) or {}
            out[f"{verb.upper()} {path}"] = schema.get("$ref", "")
    return out


def test_committed_openapi_matches_live_contract(spec):
    """The committed ``openapi.json`` must not be stale vs the live app: same
    endpoints, same envelope model per 200. Structural (not byte-exact), so it
    holds across FastAPI patch versions while still catching a new/changed
    endpoint that skipped ``python scripts/export_openapi.py``."""
    assert COMMITTED_OPENAPI.exists(), "openapi.json missing — run scripts/export_openapi.py"
    committed = json.loads(COMMITTED_OPENAPI.read_text())
    live_map = _contract_map(spec)
    committed_map = _contract_map(committed)
    changed = sorted(
        k for k in live_map.keys() & committed_map.keys() if live_map[k] != committed_map[k]
    )
    assert live_map == committed_map, (
        "openapi.json is stale — run 'python scripts/export_openapi.py' and "
        "'cd frontend && npm run gen:api', then commit. "
        f"only-in-live={sorted(set(live_map) - set(committed_map))} "
        f"only-in-committed={sorted(set(committed_map) - set(live_map))} "
        f"changed={changed}"
    )


# NOTE: field-level drift (a model gaining/losing/renaming a field) is
# deliberately NOT gated here. A comparison of committed-vs-live component
# schemas is NOT version-stable: FastAPI/pydantic change the schema
# DECOMPOSITION across versions (input/output model splits like
# `RiskReportOut-Input`, collision-disambiguation names like
# `backend__app__schemas__regime_summary__RegimeVixOut`), so the committed
# openapi.json (local toolchain) and the live app under CI's pinned runtime
# (fastapi <0.120) legitimately differ at the schema-set level — only the
# endpoint→envelope-model refs above are version-stable. Field-level byte-exact
# freshness is the staged `.github/workflows/contract.yml` gate's job (it pins
# the same codegen toolchain that produced the committed artifacts).
