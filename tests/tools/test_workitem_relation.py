"""`workitem_relation` against Community Edition's answers, which differ from the SDK's types.

The fixtures copy CE's `/relations/` responses. `relations.list` is typed `list[str]`
and CE sends objects, so a spy that returned the SDK's model would pass while the
real call failed on the first item that has a relation.
"""

from __future__ import annotations

import pytest
from plane.errors.errors import HttpError

from plane_mcp.tools.workitem_relation import RELATION_TYPES

ITEM = {"project_id": "proj-1", "workitem_id": "wi-1"}
CE_LIST = {
    "blocking": [],
    "blocked_by": [{"project_id": "proj-1", "issue_id": "wi-2"}],
    "duplicate": [],
    "relates_to": [],
    "start_after": [],
    "start_before": [],
    "finish_after": [],
    "finish_before": [],
}
FORK_LIST = {**CE_LIST, "implemented_by": [{"project_id": "proj-1", "issue_id": "wi-3"}], "implements": []}
RAW_GET = "work_items.relations._get"
CREATE = "work_items.relations.create"
CUSTOM_LIST = "work_items.custom_relations.list"
NOT_FOUND = HttpError("Not found", status_code=404)


def _call(registered, **arguments):
    return registered["workitem_relation"].fn(**arguments)


def test_the_sdk_types_and_the_implements_pair_are_offered():
    assert set(RELATION_TYPES) == {
        "implemented_by",
        "implements",
        "blocking",
        "blocked_by",
        "duplicate",
        "relates_to",
        "start_before",
        "start_after",
        "finish_before",
        "finish_after",
    }


@pytest.mark.parametrize("relation_type", RELATION_TYPES)
def test_create_posts_to_relations_with_the_shape_plane_reads(registered, spy, relation_type):
    spy.returns[CREATE] = [{"id": "wi-2", "relation_type": relation_type}]

    result = _call(registered, action="create", workitem_ids=["wi-2"], relation_type=relation_type, **ITEM)

    assert result == [{"id": "wi-2", "relation_type": relation_type}]
    call = spy.recorder.only()
    assert call.method == CREATE
    assert call.kwargs["data"].model_dump() == {"relation_type": relation_type, "issues": ["wi-2"]}


def test_create_refuses_an_unknown_type_without_calling_plane(registered, spy):
    result = _call(registered, action="create", workitem_ids=["wi-2"], relation_type="parent_of", **ITEM)

    assert result.startswith("Error: relation_type must be one of:")
    assert "relates_to" in result
    assert spy.recorder.calls == []


def test_a_create_plane_skipped_is_an_error_not_a_success(registered, spy):
    spy.returns[CREATE] = []  # CE's 201 when the pair already has another relation type

    result = _call(registered, action="create", workitem_ids=["wi-2"], relation_type="blocking", **ITEM)

    assert result.startswith("Error: no relation created for wi-2.")


def test_a_partly_skipped_create_names_what_was_left_out(registered, spy):
    created = [{"id": "wi-2", "relation_type": "blocked_by"}]
    spy.returns[CREATE] = created

    result = _call(registered, action="create", workitem_ids=["wi-2", "wi-3"], relation_type="blocked_by", **ITEM)

    assert result["created"] == created
    assert result["not_related"] == ["wi-3"]


def test_a_create_with_no_body_is_not_read_as_skipped(registered, spy):
    spy.returns[CREATE] = None

    assert _call(registered, action="create", workitem_ids=["wi-2"], relation_type="blocking", **ITEM) is None


def test_list_keeps_the_objects_plane_sends(registered, spy):
    spy.returns[RAW_GET] = CE_LIST
    spy.returns[CUSTOM_LIST] = NOT_FOUND

    result = _call(registered, action="list", **ITEM)

    assert result == {"dependencies": CE_LIST, "custom": {}}
    assert spy.recorder.calls[0].kwargs["endpoint"] == "acme/projects/proj-1/work-items/wi-1/relations"


def test_list_keeps_keys_beyond_the_sdk_types(registered, spy):
    spy.returns[RAW_GET] = FORK_LIST
    spy.returns[CUSTOM_LIST] = NOT_FOUND

    assert _call(registered, action="list", **ITEM)["dependencies"] == FORK_LIST


@pytest.mark.parametrize("relation_type", ["implemented_by", "implements"])
def test_a_plane_without_the_implements_pair_says_so(registered, spy, relation_type):
    spy.returns[CREATE] = HttpError(
        "Bad request", 400, {"relation_type": [f'"{relation_type}" is not a valid choice.']}
    )

    result = _call(registered, action="create", workitem_ids=["wi-2"], relation_type=relation_type, **ITEM)

    assert result.startswith(f"Error: Plane refused relation_type {relation_type}")


def test_a_400_about_the_ids_is_not_read_as_a_missing_type(registered, spy):
    spy.returns[CREATE] = HttpError("Bad request", 400, {"issues": {"0": ["Must be a valid UUID."]}})

    with pytest.raises(HttpError):
        _call(registered, action="create", workitem_ids=["nope"], relation_type="implemented_by", **ITEM)


def test_a_400_on_a_built_in_type_is_not_reworded(registered, spy):
    spy.returns[CREATE] = HttpError("Bad request", 400, {"relation_type": ["not a valid choice."]})

    with pytest.raises(HttpError):
        _call(registered, action="create", workitem_ids=["wi-2"], relation_type="blocked_by", **ITEM)


def test_list_does_not_read_an_auth_failure_as_no_custom_relations(registered, spy):
    spy.returns[RAW_GET] = CE_LIST
    spy.returns[CUSTOM_LIST] = HttpError("Unauthorized", status_code=401)

    with pytest.raises(HttpError):
        _call(registered, action="list", **ITEM)


def test_list_still_reports_a_missing_work_item(registered, spy):
    spy.returns[RAW_GET] = NOT_FOUND

    with pytest.raises(HttpError):
        _call(registered, action="list", **ITEM)


@pytest.mark.parametrize(
    ("method", "arguments"),
    [
        ("work_item_relation_definitions.list", {"action": "list_definitions"}),
        ("work_item_relation_definitions.create", {"action": "create_definition", "name": "Tracks"}),
        (
            "work_item_relation_definitions.update",
            {"action": "update_definition", "definition_id": "def-1", "name": "Tracks"},
        ),
        ("work_item_relation_definitions.delete", {"action": "delete_definition", "definition_id": "def-1"}),
        (
            "work_items.custom_relations.create",
            {
                "action": "create",
                "workitem_ids": ["wi-2"],
                "relation_definition_id": "def-1",
                "relation_definition_label": "tracks",
                **ITEM,
            },
        ),
    ],
)
def test_custom_relations_fail_cleanly_where_the_edition_has_none(registered, spy, method, arguments):
    spy.returns[method] = NOT_FOUND

    result = _call(registered, **arguments)

    assert result.startswith("Error: Plane answered 404: custom relations are not on this edition")
    assert "relates_to" in result


def test_delete_explains_a_404_on_a_built_in_relation(registered, spy):
    spy.returns["work_items.relations.delete"] = NOT_FOUND

    result = _call(registered, action="delete", related_workitem_id="wi-2", is_dependency=True, **ITEM)

    assert spy.recorder.only().method == "work_items.relations.delete"
    assert result.startswith("Error: Plane answered 404: these work items have no relation")
    assert "list action" in result


def test_delete_without_is_dependency_points_at_it(registered, spy):
    spy.returns["work_items.custom_relations.remove"] = NOT_FOUND

    result = _call(registered, action="delete", related_workitem_id="wi-2", **ITEM)

    assert spy.recorder.only().method == "work_items.custom_relations.remove"
    assert result.startswith("Error: Plane answered 404:") and "is_dependency=true" in result


def test_delete_succeeds_silently(registered, spy):
    result = _call(registered, action="delete", related_workitem_id="wi-2", is_dependency=True, **ITEM)

    assert result is None


def test_delete_sends_the_field_plane_reads(registered, spy):
    _call(registered, action="delete", related_workitem_id="wi-2", is_dependency=True, **ITEM)

    assert spy.recorder.only().kwargs["data"].model_dump() == {"related_issue": "wi-2"}


def test_a_server_error_is_not_read_as_a_missing_feature(registered, spy):
    spy.returns["work_item_relation_definitions.list"] = HttpError("Boom", status_code=500)

    with pytest.raises(HttpError):
        _call(registered, action="list_definitions")


RAW_POST = "work_items.relations._post"
RELATIONS = "acme/projects/proj-1/work-items/wi-1/relations"
STEP = {"id": "st-1", "title": "Build"}
RELATED_STEP = {"id": "st-9", "title": "Merge"}
BLOCK = {
    "id": "wi-2",
    "project_id": "proj-1",
    "sequence_id": 2,
    "relation_type": "blocked_by",
    "step": STEP,
    "related_step": RELATED_STEP,
    "open": True,
}
BLOCK_LIST = {
    **FORK_LIST,
    "blocked_by": [
        {"project_id": "proj-1", "issue_id": "wi-2", "step": None, "related_step": None, "open": True},
        {"project_id": "proj-1", "issue_id": "wi-2", "step": STEP, "related_step": RELATED_STEP, "open": True},
        {"project_id": "proj-1", "issue_id": "wi-2", "step": STEP, "related_step": None, "open": False},
    ],
}


def test_create_with_step_ends_posts_them_and_returns_the_block(registered, spy):
    spy.returns[RAW_POST] = [BLOCK]

    result = _call(
        registered,
        action="create",
        workitem_ids=["wi-2"],
        relation_type="blocked_by",
        step_id="st-1",
        related_step_id="st-9",
        **ITEM,
    )

    assert result == [BLOCK]
    call = spy.recorder.only()
    assert (call.method, call.kwargs["endpoint"]) == (RAW_POST, RELATIONS)
    assert call.kwargs["data"] == {
        "relation_type": "blocked_by",
        "issues": ["wi-2"],
        "step": "st-1",
        "related_step": "st-9",
    }


def test_create_sends_only_the_step_end_given(registered, spy):
    spy.returns[RAW_POST] = [{**BLOCK, "step": None}]

    _call(registered, action="create", workitem_ids=["wi-2"], relation_type="blocking", related_step_id="st-9", **ITEM)

    assert spy.recorder.only().kwargs["data"] == {
        "relation_type": "blocking",
        "issues": ["wi-2"],
        "related_step": "st-9",
    }


def test_create_without_step_ends_keeps_the_sdk_route(registered, spy):
    spy.returns[CREATE] = [{"id": "wi-2", "relation_type": "blocked_by"}]

    _call(registered, action="create", workitem_ids=["wi-2"], relation_type="blocked_by", **ITEM)

    assert spy.recorder.only().method == CREATE


@pytest.mark.parametrize(
    ("arguments", "error"),
    [
        ({"workitem_ids": ["wi-2"], "relation_type": "relates_to"}, "need relation_type blocked_by or blocking"),
        ({"workitem_ids": ["wi-2", "wi-3"], "relation_type": "blocked_by"}, "need exactly one work item"),
    ],
)
def test_create_refuses_step_ends_plane_would_refuse_without_calling_it(registered, spy, arguments, error):
    result = _call(registered, action="create", step_id="st-1", **arguments, **ITEM)

    assert result.startswith("Error: step_id and related_step_id " + error)
    assert spy.recorder.calls == []


def test_create_on_a_plane_without_step_blocks_says_the_ends_were_ignored(registered, spy):
    spy.returns[RAW_POST] = [{"id": "wi-2", "relation_type": "blocked_by"}]  # no open: the ends were dropped

    result = _call(
        registered, action="create", workitem_ids=["wi-2"], relation_type="blocked_by", step_id="st-1", **ITEM
    )

    assert result.startswith("Error: this Plane has no step blocks")
    assert "whole-item relation" in result


def test_create_lets_plane_explain_a_loop(registered, spy):
    spy.returns[RAW_POST] = HttpError("HTTP 400: Bad Request", 400, {"error": "a loop: A > B > A"})

    with pytest.raises(HttpError, match="a loop: A > B > A"):
        _call(registered, action="create", workitem_ids=["wi-2"], relation_type="blocked_by", step_id="st-1", **ITEM)


def test_list_keeps_the_step_ends_and_open(registered, spy):
    spy.returns[RAW_GET] = BLOCK_LIST
    spy.returns[CUSTOM_LIST] = NOT_FOUND

    assert _call(registered, action="list", **ITEM)["dependencies"] == BLOCK_LIST


def test_delete_with_step_ends_removes_that_block(registered, spy):
    spy.returns[RAW_GET] = BLOCK_LIST

    result = _call(
        registered, action="delete", related_workitem_id="wi-2", step_id="st-1", related_step_id="st-9", **ITEM
    )

    assert result is None
    read, remove = spy.recorder.calls
    assert (read.method, read.kwargs["endpoint"]) == (RAW_GET, RELATIONS)
    assert (remove.method, remove.kwargs["endpoint"]) == (RAW_POST, f"{RELATIONS}/remove")
    assert remove.kwargs["data"] == {"related_issue": "wi-2", "step": "st-1", "related_step": "st-9"}


def test_delete_with_step_ends_explains_a_404(registered, spy):
    spy.returns[RAW_GET] = BLOCK_LIST
    spy.returns[RAW_POST] = NOT_FOUND

    result = _call(registered, action="delete", related_workitem_id="wi-2", related_step_id="st-1", **ITEM)

    assert result.startswith("Error: no block between these work items with those steps")


def test_delete_with_step_ends_and_no_block_with_that_item_removes_nothing(registered, spy):
    spy.returns[RAW_GET] = {**FORK_LIST, "blocked_by": [], "relates_to": [{"project_id": "proj-1", "issue_id": "wi-2"}]}

    result = _call(registered, action="delete", related_workitem_id="wi-2", step_id="st-1", **ITEM)

    assert result.startswith("Error: no block between")
    assert spy.recorder.only().method == RAW_GET


def test_delete_with_step_ends_on_a_plane_without_step_blocks_removes_nothing(registered, spy):
    spy.returns[RAW_GET] = CE_LIST  # a whole-item blocked_by, with no open: the ends would be ignored

    result = _call(registered, action="delete", related_workitem_id="wi-2", step_id="st-1", **ITEM)

    assert result.startswith("Error: this Plane has no step blocks")
    assert "nothing was removed" in result
    assert spy.recorder.only().method == RAW_GET
