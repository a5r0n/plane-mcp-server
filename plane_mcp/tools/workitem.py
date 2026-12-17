"""Work items: the core issue/task/epic record.

`state__group` is a valid `group_by` value for the count action but is NOT a
filterable PQL field. The two vocabularies are documented separately below;
merging them teaches the model to filter on a field the API rejects.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal, get_args

from fastmcp import FastMCP
from fastmcp.utilities.logging import get_logger
from plane.errors.errors import HttpError
from plane.models.enums import PriorityEnum
from plane.models.query_params import (
    RetrieveQueryParams,
    WorkItemCountQueryParams,
    WorkItemQueryParams,
)
from plane.models.work_items import (
    CreateWorkItem,
    PaginatedWorkItemResponse,
    UpdateWorkItem,
    WorkItem,
    WorkItemDetail,
    WorkItemSearch,
)
from pydantic import Field

from plane_mcp.client import get_plane_client_context
from plane_mcp.pql_reference import PQL_FIELD_HINT
from plane_mcp.toolkit import (
    Action,
    ProjectIdentifiers,
    build_annotations,
    build_description,
    build_web_url,
    coerce_list,
    envelope,
    ids_of,
    missing,
    one_of,
    opt,
    pql_failure,
    rich_text,
    with_web_url,
)

logger = get_logger(__name__)

NAME = "workitem"
TITLE = "Work items"

PRIORITIES = get_args(PriorityEnum)

WRITE_FIELDS = (
    "name",
    "assignees",
    "labels",
    "type_id",
    "point",
    "description_html",
    "description_stripped",
    "priority",
    "start_date",
    "target_date",
    "sort_order",
    "is_draft",
    "parent",
    "state",
    "estimate_point",
    "external_source",
    "external_id",
    "custom_fields",
)
QUERY_FIELDS = ("order_by", "per_page", "cursor", "expand", "fields", "external_id", "external_source")

ACTIONS = (
    Action(
        "list",
        optional=("project_id", "pql", *QUERY_FIELDS),
        note="omit project_id to search the whole workspace",
        read=True,
    ),
    Action("list_archived", ("project_id",), ("pql", *QUERY_FIELDS), read=True),
    Action(
        "retrieve",
        ("project_id", "workitem_id"),
        ("expand", "fields", "external_id", "external_source", "order_by"),
        read=True,
    ),
    Action(
        "retrieve_by_identifier",
        ("workitem_identifier",),
        ("expand", "fields", "external_id", "external_source", "order_by"),
        note="identifier is PROJECT-N, e.g. ENG-42",
        read=True,
    ),
    Action("search", ("query",), ("expand", "fields", "external_id", "external_source", "order_by"), read=True),
    Action(
        "count",
        optional=("project_id", "pql", "group_by", "sub_group_by"),
        note="counts the whole workspace unless project_id narrows it",
        read=True,
    ),
    Action("create", ("project_id", "name"), WRITE_FIELDS[1:]),
    Action("update", ("project_id", "workitem_id"), WRITE_FIELDS, note="only the fields you pass are changed"),
    Action("delete", ("project_id", "workitem_id"), destructive=True),
    Action(
        "archive",
        ("project_id", "workitem_id"),
        ("archive",),
        note="archive defaults to true; pass archive=false to unarchive. Only completed or "
        "cancelled items can be archived",
    ),
    Action(
        "manage_assignee",
        ("project_id", "workitem_id"),
        ("add_user_id", "remove_user_id"),
        note="each takes one id or several; the list is merged, not replaced, and removals apply first",
    ),
    Action(
        "manage_label",
        ("project_id", "workitem_id"),
        ("add_label_id", "remove_label_id"),
        note="each takes one id or several; the list is merged, not replaced, and removals apply first",
    ),
)

GROUP_BY_VALUES = (
    "state_id",
    "state__group",
    "priority",
    "project_id",
    "type_id",
    "labels__id",
    "assignees__id",
    "issue_module__module_id",
    "release_work_items__release_id",
    "cycle_id",
    "milestone_id",
    "created_by",
    "target_date",
    "start_date",
)

FOOTER = (
    f"priority: {', '.join(PRIORITIES)}.\n"
    "UUID fields (assignees, labels, state, parent, type_id) need UUIDs -- list the relevant "
    "resource first if you only have a name.\n"
    "description_stripped is plain text and is wrapped into HTML on save; description_html wins "
    "if both are given.\n"
    "To clear a field on update: assignees=[] or labels=[], and start_date=null or "
    "target_date=null. A field you leave out is not changed.\n"
    "fields is a sparse fieldset: use `project`, not project_id, and `description_html`, not "
    "description. It may name web_url, and the result holds only the fields named. Where Plane has "
    "knowledge it also takes spec, readiness (what holds the item back) and foldback (what no doc records yet).\n"
    f"count group_by and sub_group_by accept: {', '.join(GROUP_BY_VALUES)}. These are grouping "
    "keys only -- they are not PQL filter fields, and filtering on state__group is rejected.\n"
    "custom_fields: property key to value; null clears a key, a list replaces, keys left out are "
    "unchanged. Keys come from the custom_field tool; filter with pql prop.<key>.\n"
    "Work items come back with web_url, the item's link in the Plane web app -- use it rather than "
    "building one. It is left out when the result lacks a field it needs."
)

LEGACY = {
    "list_work_items": "list",
    "list_archived_work_items": "list_archived",
    "retrieve_work_item": "retrieve",
    "retrieve_work_item_by_identifier": "retrieve_by_identifier",
    "search_work_items": "search",
    "count_work_items": "count",
    "create_work_item": "create",
    "update_work_item": "update",
    "delete_work_item": "delete",
    "manage_work_item_archive": "archive",
    "manage_work_item_assignee": "manage_assignee",
    "manage_work_item_label": "manage_label",
}


# web_url is built here, not by Plane, from these two fields.
_WEB_URL_INPUTS = ("project", "sequence_id")


def _sparse(fields: str) -> tuple[set[str] | None, str | None]:
    """The fields the caller asked for, and the fieldset to send Plane for them.

    Plane drops a name it does not know, so `web_url` is swapped for the fields it is built from.
    """
    requested = {name.strip() for name in fields.split(",")} - {""} if fields else set()
    if not requested:
        return None, None
    sent = requested - {"web_url"} | (set(_WEB_URL_INPUTS) if "web_url" in requested else set())
    return requested, ",".join(sorted(sent))


def _only(item: Any, requested: set[str]) -> dict[str, Any]:
    """`item` reduced to the requested fields, `web_url` included when it was built."""
    dumped = item.model_dump() if hasattr(item, "model_dump") else dict(item)
    return {name: value for name, value in dumped.items() if name in requested}


def _scoped_pql(pql: str, project_id: str) -> str:
    """Narrow a PQL filter to one project, since the count endpoint is workspace-wide."""
    if not project_id:
        return pql
    scope = f'project = "{project_id}"'
    return f"({pql}) AND {scope}" if pql else scope


def _custom_fields_failure(action: str, exc: HttpError) -> dict[str, Any] | None:
    """A rejected custom_fields write as a correctable answer, or None for any other error."""
    body = exc.response
    if exc.status_code not in (400, 409) or not isinstance(body, dict):
        return None
    reasons = body.get("custom_fields")
    if not isinstance(reasons, dict):
        return None
    if exc.status_code == 409:
        retry = (
            "The work item exists, so don't create it again: find it (workitem search by name), read the "
            "custom_field definitions again, then retry workitem update with these keys only."
            if action == "create"
            else "Read the custom_field definitions again, then retry workitem update with these keys only."
        )
        return {
            "error": "the work item was saved, but these custom_fields were not: a property or option "
            "changed while saving",
            "custom_fields": reasons,
            "hint": retry,
        }
    return {
        "error": "custom_fields rejected; nothing was saved",
        "custom_fields": reasons,
        "hint": f"Fix each key named above (list its definition with custom_field) and retry workitem {action}.",
    }


def register(mcp: FastMCP) -> None:
    @mcp.tool(
        name=NAME,
        description=build_description("Work items -- issues, tasks and epics.", ACTIONS, FOOTER),
        annotations=build_annotations(TITLE, ACTIONS),
    )
    def workitem(  # noqa: PLR0911, PLR0912 - one branch per action is the point
        action: Literal[
            "list",
            "list_archived",
            "retrieve",
            "retrieve_by_identifier",
            "search",
            "count",
            "create",
            "update",
            "delete",
            "archive",
            "manage_assignee",
            "manage_label",
        ],
        project_id: str = "",
        workitem_id: str = "",
        workitem_identifier: str = "",
        query: str = "",
        pql: Annotated[str, Field(description=PQL_FIELD_HINT)] = "",
        group_by: str = "",
        sub_group_by: str = "",
        name: str = "",
        assignees: list[str] | None = None,
        labels: list[str] | None = None,
        type_id: str = "",
        point: int = 0,
        description_html: str = "",
        description_stripped: str = "",
        priority: str = "",
        start_date: str | None = "",
        target_date: str | None = "",
        sort_order: float = 0,
        parent: str = "",
        state: str = "",
        estimate_point: str = "",
        add_user_id: str = "",
        remove_user_id: str = "",
        add_label_id: str = "",
        remove_label_id: str = "",
        external_source: str = "",
        external_id: str = "",
        order_by: str = "",
        expand: str = "",
        fields: str = "",
        cursor: str = "",
        per_page: int = 0,
        # Tri-state: False publishes a draft, unset leaves the flag alone.
        is_draft: bool | None = None,
        archive: bool | None = None,
        custom_fields: dict[str, str | float | bool | list[str] | None] | None = None,
    ) -> WorkItem | WorkItemDetail | WorkItemSearch | dict[str, Any] | list[Any] | str | None:
        client, workspace_slug = get_plane_client_context()
        identifiers = ProjectIdentifiers(client, workspace_slug)

        requested, plane_fields = _sparse(fields)

        def linked(item: Any) -> Any:
            return with_web_url(item, identifiers)

        def answered(item: Any) -> Any:
            """The item linked, then reduced to the sparse fieldset when one was asked for."""
            item = linked(item)
            return _only(item, requested) if requested else item

        if error := one_of("priority", priority, PRIORITIES):
            return error
        if error := one_of("group_by", group_by, GROUP_BY_VALUES):
            return error
        if error := one_of("sub_group_by", sub_group_by, GROUP_BY_VALUES):
            return error

        def retrieve_params() -> RetrieveQueryParams:
            return RetrieveQueryParams(
                expand=opt(expand),
                fields=plane_fields,
                external_id=opt(external_id),
                external_source=opt(external_source),
                order_by=opt(order_by),
            )

        def write_payload() -> dict[str, Any]:
            """The fields the caller supplied, and no others."""
            payload = {
                "name": opt(name),
                "assignees": coerce_list(assignees),
                "labels": coerce_list(labels),
                "type_id": opt(type_id),
                "point": opt(point),
                "description_html": rich_text(description_html, description_stripped),
                "priority": opt(priority),
                "start_date": opt(start_date),
                "target_date": opt(target_date),
                "sort_order": opt(sort_order),
                "is_draft": is_draft,
                "external_source": opt(external_source),
                "external_id": opt(external_id),
                "parent": opt(parent),
                "state": opt(state),
                "estimate_point": opt(estimate_point),
            }
            supplied = {field: value for field, value in payload.items() if value is not None}
            dates = {"start_date": start_date, "target_date": target_date}
            return supplied | {field: None for field, value in dates.items() if value is None}

        if action in ("list", "list_archived"):
            if action == "list_archived" and not project_id:
                return missing(action, "project_id")
            params = WorkItemQueryParams(
                pql=opt(pql),
                order_by=opt(order_by),
                per_page=opt(per_page),
                cursor=opt(cursor),
                expand=opt(expand),
                fields=plane_fields,
                external_id=opt(external_id),
                external_source=opt(external_source),
            )
            try:
                if action == "list_archived":
                    response = client.work_items.list_archived(
                        workspace_slug=workspace_slug, project_id=project_id, params=params
                    )
                elif project_id:
                    response: PaginatedWorkItemResponse = client.work_items.list(
                        workspace_slug=workspace_slug, project_id=project_id, params=params
                    )
                else:
                    response = client.work_items.list_workspace(workspace_slug=workspace_slug, params=params)
            except HttpError as exc:
                failure = pql_failure("workitem", action, pql, exc)
                if failure:
                    return failure
                raise
            page = envelope(response, plane_fields)
            page["results"] = [answered(item) for item in page["results"]]
            return page

        if action == "count":
            scoped = _scoped_pql(pql, project_id)
            try:
                response = client.work_items.count_workspace(
                    workspace_slug=workspace_slug,
                    params=WorkItemCountQueryParams(
                        pql=opt(scoped), group_by=opt(group_by), sub_group_by=opt(sub_group_by)
                    ),
                )
            except HttpError as exc:
                failure = pql_failure("workitem", action, scoped, exc)
                if failure:
                    return failure
                raise
            return response.model_dump()

        if action == "search":
            if not query:
                return missing(action, "query")
            found = client.work_items.search(workspace_slug=workspace_slug, query=query, params=retrieve_params())
            for hit in getattr(found, "issues", None) or []:
                url = build_web_url(
                    getattr(hit, "workspace__slug", None) or workspace_slug,
                    getattr(hit, "project__identifier", None),
                    getattr(hit, "sequence_id", None),
                )
                if url:
                    hit.web_url = url
            return found

        if action == "retrieve_by_identifier":
            if not workitem_identifier:
                return missing(action, "workitem_identifier")
            head, _, sequence = workitem_identifier.rpartition("-")
            if not head or not sequence.isdigit():
                return (
                    f"Error: invalid work item identifier {workitem_identifier!r}. "
                    "Expected PROJECT-N, for example ENG-42."
                )
            return answered(
                client.work_items.retrieve_by_identifier(
                    workspace_slug=workspace_slug,
                    project_identifier=head,
                    issue_identifier=int(sequence),
                    params=retrieve_params(),
                )
            )

        if not project_id:
            return missing(action, "project_id")

        if custom_fields is not None and not isinstance(custom_fields, dict):
            return "Error: custom_fields must be an object of property key to value."

        def written(data: CreateWorkItem | UpdateWorkItem) -> Any:
            """Create or update; with custom_fields, sent raw, since the SDK models drop unknown fields."""
            items = f"{workspace_slug}/projects/{project_id}/work-items"
            try:
                if not custom_fields:
                    if action == "create":
                        return client.work_items.create(workspace_slug=workspace_slug, project_id=project_id, data=data)
                    return client.work_items.update(
                        workspace_slug=workspace_slug, project_id=project_id, work_item_id=workitem_id, data=data
                    )
                if action == "create":
                    body = data.model_dump(exclude_none=True) | {"custom_fields": custom_fields}
                    return WorkItem.model_validate(client.work_items._post(items, body))
                body = data.model_dump(exclude_unset=True) | {"custom_fields": custom_fields}
                return WorkItem.model_validate(client.work_items._patch(f"{items}/{workitem_id}", body))
            except HttpError as exc:
                if custom_fields and (failure := _custom_fields_failure(action, exc)):
                    return failure
                raise

        if action == "create":
            if not name:
                return missing(action, "name")
            return linked(written(CreateWorkItem(**write_payload())))

        if not workitem_id:
            return missing(action, "workitem_id")

        if action == "retrieve":
            return answered(
                client.work_items.retrieve(
                    workspace_slug=workspace_slug,
                    project_id=project_id,
                    work_item_id=workitem_id,
                    params=retrieve_params(),
                )
            )

        if action == "update":
            return linked(written(UpdateWorkItem(**write_payload())))

        if action == "delete":
            client.work_items.delete(workspace_slug=workspace_slug, project_id=project_id, work_item_id=workitem_id)
            return None

        if action == "archive":
            archiving = archive is not False
            operation = client.work_items.archive if archiving else client.work_items.unarchive
            operation(workspace_slug=workspace_slug, project_id=project_id, work_item_id=workitem_id)
            return {"workitem_id": workitem_id, "archived": archiving}

        # manage_assignee / manage_label: read the current set, mutate it, write it back.
        add, remove, field = (
            (add_user_id, remove_user_id, "assignees")
            if action == "manage_assignee"
            else (add_label_id, remove_label_id, "labels")
        )
        if not add and not remove:
            return missing(action, f"add_{field[:-1]}_id or remove_{field[:-1]}_id")
        # Either side takes one id or several, so adding three assignees is one call.
        adding, removing = coerce_list(add) or [], coerce_list(remove) or []
        current = client.work_items.retrieve(
            workspace_slug=workspace_slug, project_id=project_id, work_item_id=workitem_id
        )
        ids = [value for value in ids_of(getattr(current, field)) if value not in removing]
        ids += [value for value in adding if value not in ids]
        return client.work_items.update(
            workspace_slug=workspace_slug,
            project_id=project_id,
            work_item_id=workitem_id,
            data=UpdateWorkItem(**{field: ids}),
        )
