"""Rules of the REST contract that the code can check: PATCH bodies, error codes and the copies."""

import pytest
from pydantic import ValidationError

from sergo import contract_check, public_api, schemas
from sergo.app import app
from sergo.routes.admin.ai_models import ModelPatch
from sergo.routes.agent_keys import AgentKeyPatch

# ── PATCH: only the fields sent, and null only where a field can be empty ────


def test_every_patch_body_is_a_patch():
    for path, route in public_api.api_routes(app.routes):
        if "PATCH" in route.methods and route.include_in_schema:
            body = [p.field_info.annotation for p in route.dependant.body_params]
            assert len(body) == 1 and issubclass(body[0], schemas.Patch), path
            assert body[0].__name__.endswith("Patch"), path


def test_a_patch_carries_only_what_was_sent():
    assert AgentKeyPatch().sent() == {}
    assert AgentKeyPatch(name="reports").sent() == {"name": "reports"}


def test_null_empties_a_field_that_can_be_empty():
    assert AgentKeyPatch(description=None).sent() == {"description": None}
    assert ModelPatch(margin_percent=None).sent() == {"margin_percent": None}


@pytest.mark.parametrize("body, field", [(AgentKeyPatch, "name"), (ModelPatch, "enabled"), (ModelPatch, "input_cost")])
def test_null_is_refused_for_a_field_that_cannot_be_empty(body, field):
    with pytest.raises(ValidationError):
        body(**{field: None})


def test_a_field_the_body_does_not_have_is_refused():
    with pytest.raises(ValidationError):
        AgentKeyPatch(nmae="reports")


def test_the_schema_tells_the_two_kinds_of_field_apart():
    fields = AgentKeyPatch.model_json_schema()["properties"]
    assert fields["name"] == {"title": "Name", "type": "string"}
    assert {"type": "null"} in fields["description"]["anyOf"]


# ── Errors: a caller branches on the code ────────────────────────────


def test_each_error_code_has_one_status():
    codes = contract_check.error_codes()  # raises when a code has two, or is not a literal
    assert codes["not_found"] == 404 and codes["invalid_request"] == 422


def test_every_operation_answers_errors_in_one_shape():
    for path, item in app.openapi()["paths"].items():
        if path.startswith("/v1/"):
            for operation in item.values():
                schema = operation["responses"]["default"]["content"]["application/json"]["schema"]
                assert schema == {"$ref": "#/components/schemas/Error"}, path


# ── The copies in contracts/ ─────────────────────────────────────────


def test_the_contract_copies_match_the_code():
    stale = [str(path) for path, body in contract_check._snapshots()
             if not path.exists() or path.read_text(encoding="utf-8") != body]
    assert not stale, "run `python -m sergo.contract_check write` and review the diff"
