"""`knowledge` against the fork's knowledge routes, and against a Plane that has none."""

from __future__ import annotations

import asyncio
import json

import pytest
from fastmcp import Client, FastMCP
from plane.errors.errors import HttpError

import plane_mcp.server as server_module
from plane_mcp.tools import knowledge

ROOT = "acme/knowledge"
OPERATIONS = [{"op": "add", "kind": "fact", "section": "Deploy", "body": "Ships by tag."}]
PROPOSAL = {"action": "propose", "address": "repo:api/profile", "reason": "It moved", "operations": OPERATIONS}

READS = {
    "read": {"address": "charter"},
    "search": {"query": "deploy"},
    "history": {},
    "cited_by": {"address": "charter#R1"},
    "levels": {},
    "context": {"workitem_identifier": "KEY-12"},
}
LOCAL = {"route": "local-marks", "body": {"comment": "c-1"}}
SOURCE = {"route": "foldback-marks", "body": {"source": "feature:KEY/login#F1"}}
WRITES = {
    "propose": {key: value for key, value in PROPOSAL.items() if key != "action"},
    "decide": {"revision_id": "rev-1", "decision": "accept"},
    "confirm": {"address": "charter#R1"},
    "mark": {"workitem_identifier": "KEY-12", "mark": SOURCE},
    "unmark": {"workitem_identifier": "KEY-12", "mark": SOURCE},
}


def _call(registered, **arguments):
    return registered["knowledge"].fn(**arguments)


def _read_only(**arguments) -> str:
    return _served(read_only=True, **arguments)


def _served(*, read_only: bool = False, **arguments) -> str:
    """A call through the whole server: coercion, the argument checks and schema validation."""
    server = server_module._configured(FastMCP("served"), read_only=read_only)

    async def run():
        async with Client(server) as client:
            result = await client.call_tool("knowledge", arguments, raise_on_error=False)
            return str(result.content[0].text if result.content else "")

    return asyncio.new_event_loop().run_until_complete(run())


@pytest.mark.parametrize(
    ("arguments", "route", "params"),
    [
        ({"action": "read", "address": "KEY-12/spec"}, "docs", {"address": "KEY-12/spec"}),
        ({"action": "read", "address": "KEY-12/spec#M1"}, "entries", {"address": "KEY-12/spec#M1"}),
        (
            {"action": "search", "query": "deploy", "cursor": "50:1:0", "per_page": 50},
            "entries",
            {"search": "deploy", "cursor": "50:1:0", "per_page": 50},
        ),
        (
            {
                "action": "history",
                "address": "charter#R1",
                "workitem_identifier": "KEY-12",
                "status": "proposed",
                "since": "2026-01-01T00:00:00Z",
                "until": "2026-02-01T00:00:00Z",
                "cursor": "50:1:0",
                "per_page": 50,
            },
            "revisions",
            # Plane ignores a query name it doesn't know, so a wrong one here would go unnoticed live
            {
                "address": "charter#R1",
                "item": "KEY-12",
                "status": "proposed",
                "since": "2026-01-01T00:00:00Z",
                "until": "2026-02-01T00:00:00Z",
                "cursor": "50:1:0",
                "per_page": 50,
            },
        ),
        (
            {"action": "cited_by", "address": "charter", "cursor": "50:1:0", "per_page": 50},
            "cited-by",
            {"address": "charter", "cursor": "50:1:0", "per_page": 50},
        ),
        ({"action": "context", "workitem_identifier": "KEY-12"}, "context", {"item": "KEY-12"}),
        (
            {"action": "context", "address": "repo:api/profile", "project_key": "KEY"},
            "context",
            {"address": "repo:api/profile", "project": "KEY"},
        ),
    ],
)
def test_reads_ask_their_route(registered, spy, arguments, route, params):
    _call(registered, **arguments)

    call = spy.recorder.only()
    assert (call.method, call.kwargs["endpoint"]) == ("work_items._get", f"{ROOT}/{route}")
    assert call.kwargs["params"] == params


def test_levels_reads_the_policy(registered, spy):
    _call(registered, action="levels")

    call = spy.recorder.only()
    assert (call.method, call.kwargs["endpoint"]) == ("work_items._get", f"{ROOT}/levels")


def test_propose_sends_only_what_was_given(registered, spy):
    _call(registered, **PROPOSAL)

    call = spy.recorder.only()
    assert (call.method, call.kwargs["endpoint"]) == ("work_items._post", f"{ROOT}/revisions")
    assert call.kwargs["data"] == {"address": "repo:api/profile", "reason": "It moved", "operations": OPERATIONS}


def test_propose_sends_the_item_cause_plan_and_challenge(registered, spy):
    extra = {
        "cause": {"comment": "c-1", "quote": "the words it came from"},
        "plan": {"entry": "KEY-12/design#D1"},
        "challenge": {"rule": "charter#R1", "why": "a", "alternative": "b", "improves": "c"},
    }
    _call(registered, **PROPOSAL, workitem_identifier="KEY-12", **extra)

    body = spy.recorder.only().kwargs["data"]
    assert {key: body[key] for key in ("item", *extra)} == {"item": "KEY-12", **extra}
    assert "workitem_identifier" not in body


@pytest.mark.parametrize(
    "answer",
    [
        {"id": "rev-1", "status": "applied", "level": 0, "rules": ["note"], "waits_on": None},
        {"id": "rev-1", "status": "proposed", "level": 1, "rules": ["item_change"], "waits_on": "review"},
        {"id": "rev-1", "status": "proposed", "level": None, "rules": ["record"], "waits_on": "owner"},
    ],
    ids=["applied", "waits-on-review", "waits-on-owner"],
)
def test_propose_returns_planes_answer_as_given(registered, spy, answer):
    spy.returns["work_items._post"] = dict(answer)

    assert _call(registered, **PROPOSAL) == answer


def test_decide_posts_the_decision(registered, spy):
    _call(registered, action="decide", revision_id="rev-1", decision="reject", note="Not now")

    call = spy.recorder.only()
    assert (call.method, call.kwargs["endpoint"]) == ("work_items._post", f"{ROOT}/revisions/rev-1/decide")
    assert call.kwargs["data"] == {"decision": "reject", "note": "Not now"}


def test_confirm_posts_the_address(registered, spy):
    _call(registered, action="confirm", address="charter#R1")

    call = spy.recorder.only()
    assert (call.method, call.kwargs["endpoint"]) == ("work_items._post", f"{ROOT}/confirm")
    assert call.kwargs["data"] == {"address": "charter#R1"}


@pytest.mark.parametrize("arguments", [{}, {"workitem_identifier": "KEY-12", "address": "repo:api/profile"}])
def test_context_takes_one_start(registered, spy, arguments):
    assert _call(registered, action="context", **arguments).startswith("Error: context takes one of")
    assert spy.recorder.calls == []


# The marks Plane's foldback rows carry. It refuses a body with any key it doesn't know.
FOLDBACK_BODIES = {
    "source": SOURCE["body"],
    "feature": {"feature": "feature:KEY/login"},
    "note": {"note": "a-1", "step": "s-1"},
    "purged": {"purged": "c-2"},
}


@pytest.mark.parametrize("body", FOLDBACK_BODIES.values(), ids=FOLDBACK_BODIES)
@pytest.mark.parametrize(("action", "extra"), [("mark", {}), ("unmark", {"done": False})])
def test_a_foldback_mark_names_the_item(registered, spy, action, extra, body):
    mark = {"route": "foldback-marks", "body": body}
    _call(registered, action=action, workitem_identifier="KEY-12", mark=mark)

    call = spy.recorder.only()
    assert (call.method, call.kwargs["endpoint"]) == ("work_items._post", f"{ROOT}/foldback-marks")
    assert call.kwargs["data"] == {**body, "item": "KEY-12", **extra}


@pytest.mark.parametrize("body", [LOCAL["body"], {"step": "s-1"}], ids=["comment", "step"])
@pytest.mark.parametrize(("action", "extra"), [("mark", {}), ("unmark", {"local": False})])
def test_a_local_mark_sends_only_the_comment_or_step(registered, spy, action, extra, body):
    _call(registered, action=action, workitem_identifier="KEY-12", mark={"route": "local-marks", "body": body})

    call = spy.recorder.only()
    assert (call.method, call.kwargs["endpoint"]) == ("work_items._post", f"{ROOT}/local-marks")
    assert call.kwargs["data"] == {**body, **extra}


@pytest.mark.parametrize("encode", [dict, json.dumps], ids=["object", "json-text"])
@pytest.mark.parametrize("action", ["mark", "unmark"])
@pytest.mark.parametrize(
    "mark",
    [LOCAL, *({"route": "foldback-marks", "body": body} for body in FOLDBACK_BODIES.values())],
    ids=["comment", *FOLDBACK_BODIES],
)
def test_a_rows_mark_gets_through_the_whole_server(spy, mark, action, encode):
    """The other mark tests call the function itself, past the server's coercion and validation."""
    _served(action=action, workitem_identifier="KEY-12", mark=encode(mark))

    call = spy.recorder.only()
    local = mark["route"] == "local-marks"
    undone = {} if action == "mark" else {"local": False} if local else {"done": False}
    assert call.kwargs["endpoint"] == f"{ROOT}/{mark['route']}"
    assert call.kwargs["data"] == {**mark["body"], **({} if local else {"item": "KEY-12"}), **undone}


def test_a_mark_sends_the_url_that_dealt_with_it(registered, spy):
    url = "https://github.com/acme/docs/pull/7"
    _call(registered, action="mark", workitem_identifier="KEY-12", mark=SOURCE, url=url)

    assert spy.recorder.only().kwargs["data"] == {**SOURCE["body"], "item": "KEY-12", "url": url}


def test_mark_returns_planes_answer_and_unmark_says_what_it_took_back(registered, spy):
    answer = {"item": "KEY-12", "source": "feature:KEY/login#F1", "url": ""}
    spy.returns["work_items._post"] = answer

    assert _call(registered, action="mark", **WRITES["mark"]) == answer
    assert _call(registered, action="unmark", **WRITES["unmark"]) == {"unmarked": SOURCE}


@pytest.mark.parametrize(
    "arguments",
    [
        {"mark": {"route": "confirm", "body": {"address": "charter#R1"}}},
        {"mark": {"route": "../../projects", "body": {"name": "x"}}},
        {"mark": {"route": ["local-marks"], "body": {"comment": "c-1"}}},
        {"mark": {"comment": "c-1"}},
        {"mark": {"route": "local-marks", "body": "c-1"}},
        {"mark": LOCAL, "url": "https://github.com/acme/docs/pull/7"},
    ],
    ids=["other-route", "path", "list-route", "bare-body", "text-body", "url-on-local"],
)
def test_a_mark_plane_would_not_take_is_refused_here(registered, spy, arguments):
    assert _call(registered, action="mark", workitem_identifier="KEY-12", **arguments).startswith("Error:")
    assert spy.recorder.calls == []


@pytest.mark.parametrize(
    ("method", "arguments", "status", "reason"),
    [
        ("_get", {"action": "levels"}, 404, "No levels policy is set"),
        ("_get", {"action": "levels"}, 503, "The levels policy can't be read: no rules"),
        ("_get", {"action": "read", "address": "charter"}, 404, "Doc not found"),
        ("_post", PROPOSAL, 400, "add needs kind"),
        ("_post", {"action": "decide", **WRITES["decide"]}, 403, "only an owner account decides a revision"),
        ("_post", {"action": "decide", **WRITES["decide"]}, 409, "charter#R1 has changed since"),
    ],
)
def test_a_refusal_comes_back_in_planes_words(registered, spy, method, arguments, status, reason):
    spy.returns[f"work_items.{method}"] = HttpError("refused", status_code=status, response={"error": reason})

    assert _call(registered, **arguments) == f"Error: {reason}"


@pytest.mark.parametrize("response", [{"error": "Page not found."}, "<html>Not Found</html>", None])
def test_a_plane_without_knowledge_is_named(registered, spy, response):
    spy.returns["work_items._get"] = HttpError("Not Found", status_code=404, response=response)

    assert "this Plane has no knowledge" in _call(registered, action="levels")


@pytest.mark.parametrize(
    ("status", "response"),
    [(500, {"error": "Something went wrong"}), (403, {"detail": "You do not have permission"})],
)
def test_other_http_errors_propagate(registered, spy, status, response):
    spy.returns["work_items._get"] = HttpError("failed", status_code=status, response=response)

    with pytest.raises(HttpError):
        _call(registered, action="levels")


def test_the_reads_are_declared_read():
    """Written out, since every other read-only test follows the declaration itself."""
    assert {action.name for action in knowledge.ACTIONS if action.read} == set(READS)
    assert {action.name for action in knowledge.ACTIONS if not action.read} == set(WRITES)


@pytest.mark.parametrize("action", READS)
def test_the_read_only_server_serves_the_reads(spy, action):
    answer = _read_only(action=action, **READS[action])

    assert "read-only" not in answer
    assert spy.recorder.only().method == "work_items._get"


@pytest.mark.parametrize("action", WRITES)
def test_the_read_only_server_refuses_the_writes(spy, action):
    assert "read-only" in _read_only(action=action, **WRITES[action])
    assert spy.recorder.calls == []


@pytest.mark.parametrize("action", ["mark", "unmark"])
def test_the_read_only_server_refuses_a_local_mark(spy, action):
    assert "read-only" in _read_only(action=action, workitem_identifier="KEY-12", mark=LOCAL)
    assert spy.recorder.calls == []


@pytest.mark.parametrize("read_only", [False, True])
def test_only_this_tool_raises_the_clients_result_limit(read_only):
    """Claude Code saves a longer answer to a file unless the tool's own `_meta` allows it."""
    server = server_module._configured(FastMCP("served"), read_only=read_only)

    async def run():
        async with Client(server) as client:
            return await client.list_tools()

    tools = asyncio.new_event_loop().run_until_complete(run())
    wire = [tool.model_dump(mode="json", by_alias=True) for tool in tools]
    key = "anthropic/maxResultSizeChars"

    assert {tool["name"]: tool["_meta"][key] for tool in wire if key in (tool["_meta"] or {})} == {"knowledge": 100_000}


def test_the_description_says_how_to_open_a_cut_text(registered):
    (line,) = [line for line in registered["knowledge"].description.splitlines() if "cut: true" in line]

    assert line.startswith("context:")
    assert "read its address" in line
