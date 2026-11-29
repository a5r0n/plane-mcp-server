"""`step_template` against the fork's step-templates routes, and against a Plane that has none."""

from __future__ import annotations

import pytest
from plane.errors.errors import HttpError

PROJECT = "acme/projects/proj-1"
TEMPLATES = f"{PROJECT}/step-templates"
NOT_FOUND = HttpError("Not found", status_code=404)
STEPS = [{"title": "Plan", "actor": "pilot"}, {"title": "Approve plan", "actor": "owner", "detail": "kind: gate"}]


def _call(registered, **arguments):
    return registered["step_template"].fn(project_id="proj-1", **arguments)


def test_list_reads_the_projects_templates(registered, spy):
    _call(registered, action="list")

    call = spy.recorder.only()
    assert (call.method, call.kwargs["endpoint"]) == ("work_items._get", TEMPLATES)


def test_retrieve_reads_one_template(registered, spy):
    _call(registered, action="retrieve", template_id="t-1")

    call = spy.recorder.only()
    assert (call.method, call.kwargs["endpoint"]) == ("work_items._get", f"{TEMPLATES}/t-1")


def test_create_posts_name_description_and_steps(registered, spy):
    _call(registered, action="create", name="Standard", description="the usual path", steps=STEPS)

    call = spy.recorder.only()
    assert (call.method, call.kwargs["endpoint"]) == ("work_items._post", TEMPLATES)
    assert call.kwargs["data"] == {"name": "Standard", "description": "the usual path", "steps": STEPS}


def test_create_accepts_steps_sent_as_a_json_string(registered, spy):
    _call(registered, action="create", name="Standard", steps='[{"title": "Plan"}]')

    assert spy.recorder.only().kwargs["data"]["steps"] == [{"title": "Plan"}]


@pytest.mark.parametrize(
    ("steps", "expected"),
    [
        ([], "non-empty list"),
        (["Plan"], "steps[0] must be an object"),
        ([{"title": "Plan", "status": "done"}], "steps[0] has unknown keys status"),
    ],
)
def test_create_refuses_bad_steps_before_calling_plane(registered, spy, steps, expected):
    result = _call(registered, action="create", name="Standard", steps=steps)

    assert expected in result
    assert spy.recorder.calls == []


def test_create_requires_steps(registered, spy):
    assert _call(registered, action="create", name="Standard") == "Error: action 'create' requires: steps."
    assert spy.recorder.calls == []


def test_update_patches_only_the_fields_given(registered, spy):
    _call(registered, action="update", template_id="t-1", description="the usual path")

    call = spy.recorder.only()
    assert (call.method, call.kwargs["endpoint"]) == ("work_items._patch", f"{TEMPLATES}/t-1")
    assert call.kwargs["data"] == {"description": "the usual path"}


def test_update_with_null_description_clears_it(registered, spy):
    _call(registered, action="update", template_id="t-1", name="Standard", description=None)

    assert spy.recorder.only().kwargs["data"] == {"name": "Standard", "description": ""}


def test_update_with_empty_description_leaves_it_alone(registered, spy):
    _call(registered, action="update", template_id="t-1", name="Standard", description="")

    assert spy.recorder.only().kwargs["data"] == {"name": "Standard"}


def test_update_with_nothing_to_change_is_refused(registered, spy):
    assert _call(registered, action="update", template_id="t-1").startswith("Error:")
    assert spy.recorder.calls == []


def test_delete_removes_the_template(registered, spy):
    assert _call(registered, action="delete", template_id="t-1") is None

    call = spy.recorder.only()
    assert (call.method, call.kwargs["endpoint"]) == ("work_items._delete", f"{TEMPLATES}/t-1")


def test_apply_posts_the_template_to_the_items_path(registered, spy):
    path = [{"id": "s-1", "title": "Plan", "status": "pending"}]
    spy.returns["work_items._post"] = path

    result = _call(registered, action="apply", template_id="t-1", workitem_id="wi-1", position=0)

    assert result == path
    call = spy.recorder.only()
    assert (call.method, call.kwargs["endpoint"]) == (
        "work_items._post",
        f"{PROJECT}/work-items/wi-1/steps/apply-template",
    )
    assert call.kwargs["data"] == {"template": "t-1", "position": 0}


def test_apply_without_position_appends(registered, spy):
    _call(registered, action="apply", template_id="t-1", workitem_id="wi-1")

    assert spy.recorder.only().kwargs["data"] == {"template": "t-1"}


@pytest.mark.parametrize(
    ("arguments", "needed"),
    [
        ({"action": "retrieve"}, "template_id"),
        ({"action": "apply", "workitem_id": "wi-1"}, "template_id"),
        ({"action": "apply", "template_id": "t-1"}, "workitem_id"),
    ],
)
def test_missing_ids_are_named_before_calling_plane(registered, spy, arguments, needed):
    assert _call(registered, **arguments) == f"Error: action '{arguments['action']}' requires: {needed}."
    assert spy.recorder.calls == []


@pytest.mark.parametrize(
    ("method", "arguments"),
    [
        ("work_items._get", {"action": "list"}),
        ("work_items._post", {"action": "apply", "template_id": "t-1", "workitem_id": "wi-1"}),
    ],
)
def test_a_plane_without_templates_is_named(registered, spy, method, arguments):
    spy.returns[method] = NOT_FOUND

    result = _call(registered, **arguments)

    assert result.startswith("Error: Plane answered 404")
    assert "no step templates" in result


def test_other_http_errors_propagate(registered, spy):
    spy.returns["work_items._post"] = HttpError("Bad request", status_code=400)

    with pytest.raises(HttpError):
        _call(registered, action="apply", template_id="t-1", workitem_id="wi-1")
