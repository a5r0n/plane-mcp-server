"""Knowledge: docs of short entries, changed by revision, on the knowledge routes of Plane builds that have them.

The SDK has no such resource, so this calls the v1 routes through the work items
resource's raw helpers. Plane works out each revision's level and who decides it,
so its answers and its refusals go back as it gave them. Stock Community Edition
has no such routes.
"""

from __future__ import annotations

from typing import Any, Literal

from fastmcp import FastMCP
from plane.errors.errors import HttpError

from plane_mcp.client import get_plane_client_context
from plane_mcp.toolkit import Action, build_annotations, build_description, needs, page_params

NAME = "knowledge"
TITLE = "Knowledge"

ACTIONS = (
    Action("read", ("address",), read=True, note="a doc with its active entries, or one entry"),
    Action("search", ("query",), ("cursor", "per_page"), read=True, note="active entries holding the text"),
    Action(
        "history",
        (),
        ("address", "workitem_identifier", "status", "since", "until", "cursor", "per_page"),
        read=True,
        note="revisions, newest first",
    ),
    Action("cited_by", ("address",), ("cursor", "per_page"), read=True, note="comments and step notes naming it"),
    Action("levels", read=True, note="the levels policy"),
    Action(
        "propose",
        ("address", "reason", "operations"),
        ("workitem_identifier", "cause", "plan", "challenge"),
        note="a revision of one doc, created if missing",
    ),
    Action("decide", ("revision_id", "decision"), ("note",), note="accept, or reject with a note"),
    Action("confirm", ("address",), note="one entry; owner accounts only"),
)

FOOTER = (
    "address: charter, KEY-12/spec, KEY-12/design, feature:KEY/slug, repo:name/profile, group:name/profile, "
    "project:KEY/profile, project:KEY/product or ref:slug; add #R1 for an entry. propose takes a doc's, or levels.\n"
    "operations: [{op, ...}], op one of add (kind, section, body, reason, overrides: a charter rule's address), "
    "edit (key), supersede (keys, body), retire (key), doc, repo, feature, changes, levels (policy); an error names "
    "the fields an op takes. kind: goal, rule, decision, must_hold, behaviour, out_of_scope, done, fact, question, "
    "incident, text, source. section: read lists a doc's; a spec has Goal, Behaviour, Must hold, Out of scope, Done.\n"
    "workitem_identifier (KEY-12): the item whose review decides it. cause: {comment or step: id, quote}. "
    "plan: {comment, quote} or {entry}. challenge: {rule, why, alternative, improves}.\n"
    "The answer's status is applied, or proposed with waits_on review or owner; level is why. "
    "history's status: proposed, applied or rejected."
)

LEGACY: dict[str, str] = {}

_NO_ROUTE = (
    "Error: Plane answered 404: this Plane has no knowledge (stock Community Edition), or revision_id is not a UUID."
)
_REFUSALS = (400, 403, 404, 409, 503)


def _refusal(exc: HttpError) -> str | None:
    """Plane's own reason for refusing, or None when it gave none."""
    reason = exc.response.get("error") if isinstance(exc.response, dict) else None
    if exc.status_code == 404 and (not reason or reason == "Page not found."):  # no view answered
        return _NO_ROUTE
    return f"Error: {reason}" if reason and exc.status_code in _REFUSALS else None


def register(mcp: FastMCP) -> None:
    @mcp.tool(
        name=NAME,
        description=build_description(
            "Knowledge: docs of rules, decisions and facts, each entry with an address.", ACTIONS, FOOTER
        ),
        annotations=build_annotations(TITLE, ACTIONS),
    )
    def knowledge(
        action: Literal["read", "search", "history", "cited_by", "levels", "propose", "decide", "confirm"],
        address: str = "",
        query: str = "",
        workitem_identifier: str = "",
        status: str = "",
        since: str = "",
        until: str = "",
        reason: str = "",
        operations: list[dict[str, Any]] | None = None,
        cause: dict[str, str] | None = None,
        plan: dict[str, str] | None = None,
        challenge: dict[str, str] | None = None,
        revision_id: str = "",
        decision: str = "",
        note: str = "",
        cursor: str = "",
        per_page: int = 0,
    ) -> Any:
        if action in ("read", "cited_by", "confirm") and (error := needs(action, address=address)):
            return error

        client, workspace_slug = get_plane_client_context()
        raw = client.work_items
        path = f"{workspace_slug}/knowledge"

        try:
            if action == "read":
                return raw._get(f"{path}/{'entries' if '#' in address else 'docs'}", params={"address": address})

            if action == "search":
                if error := needs(action, query=query):
                    return error
                return raw._get(f"{path}/entries", params=page_params(cursor, per_page, search=query))

            if action == "history":
                params = page_params(
                    cursor,
                    per_page,
                    address=address,
                    item=workitem_identifier,
                    status=status,
                    since=since,
                    until=until,
                )
                return raw._get(f"{path}/revisions", params=params)

            if action == "cited_by":
                return raw._get(f"{path}/cited-by", params=page_params(cursor, per_page, address=address))

            if action == "levels":
                return raw._get(f"{path}/levels")

            if action == "propose":
                if error := needs(action, address=address, reason=reason, operations=operations):
                    return error
                body: dict[str, Any] = {"address": address, "reason": reason, "operations": operations}
                extra = {"item": workitem_identifier, "cause": cause, "plan": plan, "challenge": challenge}
                body.update({key: value for key, value in extra.items() if value})
                return raw._post(f"{path}/revisions", body)

            if action == "decide":
                if error := needs(action, revision_id=revision_id, decision=decision):
                    return error
                verdict = {"decision": decision, **({"note": note} if note else {})}
                return raw._post(f"{path}/revisions/{revision_id}/decide", verdict)

            return raw._post(f"{path}/confirm", {"address": address})
        except HttpError as exc:
            if refusal := _refusal(exc):
                return refusal
            raise
