"""Step templates: a project's named step lists, on the step-templates routes of Plane builds that have them.

The SDK has no such resource, so this calls the v1 routes through the work items
resource's raw helpers. Applying one copies its steps into a work item's path.
Stock Community Edition has no such routes.
"""

from __future__ import annotations

from typing import Any, Literal

from fastmcp import FastMCP
from plane.errors.errors import HttpError

from plane_mcp.client import get_plane_client_context
from plane_mcp.toolkit import Action, build_annotations, build_description, coerce_list, missing, needs

NAME = "step_template"
TITLE = "Step templates"

STEP_KEYS = ("title", "detail", "actor")
ROLES = ("owner", "pilot", "wingman")

_UNAVAILABLE = "this Plane has no step templates (stock Community Edition)"
_NOT_FOUND = f"Error: Plane answered 404: no such project, template or work item, or {_UNAVAILABLE}."

ACTIONS = (
    Action("list", ("project_id",), read=True),
    Action("retrieve", ("project_id", "template_id"), read=True),
    Action("create", ("project_id", "name", "steps"), ("description",)),
    Action(
        "update",
        ("project_id", "template_id"),
        ("name", "description", "steps"),
        note="steps replaces the list; description=null clears it",
    ),
    Action("delete", ("project_id", "template_id"), destructive=True),
    Action(
        "apply",
        ("project_id", "template_id", "workitem_id"),
        ("position",),
        note="copies the steps into the item's path as pending steps at position (0-based; the end by default) "
        "and returns the path's steps",
    ),
)

FOOTER = (
    f"steps: a non-empty list of {{{', '.join(STEP_KEYS)}}}; actor is a member id, null, or a role "
    f"({', '.join(ROLES)}) resolved to a member on apply. Applied steps don't link back: editing them or the "
    "template later changes only that one. Not Plane's work item templates (the template tool)."
)

LEGACY: dict[str, str] = {}


def _steps(steps: Any) -> list[dict[str, Any]] | str:
    """The template's steps, or an error naming what's wrong with them."""
    entries = coerce_list(steps, split=False)
    if not entries:
        return "Error: steps must be a non-empty list of step objects."
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            return f"Error: steps[{index}] must be an object with keys from: {', '.join(STEP_KEYS)}."
        unknown = sorted(set(entry) - set(STEP_KEYS))
        if unknown:
            return f"Error: steps[{index}] has unknown keys {', '.join(unknown)}; allowed: {', '.join(STEP_KEYS)}."
    return entries


def register(mcp: FastMCP) -> None:
    @mcp.tool(
        name=NAME,
        description=build_description(
            "A project's step templates: standard paths to copy into items.", ACTIONS, FOOTER
        ),
        annotations=build_annotations(TITLE, ACTIONS),
    )
    def step_template(
        action: Literal["list", "retrieve", "create", "update", "delete", "apply"],
        project_id: str = "",
        template_id: str = "",
        workitem_id: str = "",
        name: str = "",
        description: str | None = "",
        steps: list[dict[str, Any]] | None = None,
        position: int | None = None,
    ) -> Any:
        if error := needs(action, project_id=project_id):
            return error
        if action != "list" and action != "create" and not template_id:
            return missing(action, "template_id")

        body: dict[str, Any] = {}
        if name:
            body["name"] = name
        if description is None:  # null clears it; "" leaves it alone
            body["description"] = ""
        elif description:
            body["description"] = description
        if steps is not None:
            entries = _steps(steps)
            if isinstance(entries, str):
                return entries
            body["steps"] = entries

        client, workspace_slug = get_plane_client_context()
        raw = client.work_items
        project = f"{workspace_slug}/projects/{project_id}"
        path = f"{project}/step-templates"

        try:
            if action == "list":
                return raw._get(path)

            if action == "retrieve":
                return raw._get(f"{path}/{template_id}")

            if action == "create":
                if error := needs(action, name=name, steps=steps):
                    return error
                return raw._post(path, body)

            if action == "update":
                if not body:
                    return "Error: action 'update' needs at least one of: name, description, steps."
                return raw._patch(f"{path}/{template_id}", body)

            if action == "apply":
                if not workitem_id:
                    return missing(action, "workitem_id")
                request: dict[str, Any] = {"template": template_id}
                if position is not None:
                    request["position"] = position
                return raw._post(f"{project}/work-items/{workitem_id}/steps/apply-template", request)

            raw._delete(f"{path}/{template_id}")
            return None
        except HttpError as exc:
            if exc.status_code == 404:
                return _NOT_FOUND
            raise
