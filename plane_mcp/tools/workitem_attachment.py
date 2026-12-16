"""Files attached to a work item.

`read` returns an image or text inline for the model; `download_url` returns a
presigned link for everything else. The return union must stay intact -- the
image channel is lost if this ever collapses to a string.
"""

from __future__ import annotations

import mimetypes
import os
import shlex
from typing import Any, Literal
from urllib.parse import urlparse, urlsplit, urlunsplit

import requests
from fastmcp import FastMCP
from fastmcp.utilities.logging import get_logger
from fastmcp.utilities.types import Image
from plane.errors.errors import HttpError

from plane_mcp.attachments import (
    HTTP_TIMEOUT,
    IMAGE_READ_LIMIT,
    READABLE_IMAGE_TYPES,
    READABLE_TEXT_TYPES,
    TEXT_READ_LIMIT,
    UPLOAD_SIZE_LIMIT,
    attachment_to_dict,
    fetch_validated_get,
)
from plane_mcp.client import PlaneSession, _origin, get_plane_client_context, is_plane_origin
from plane_mcp.toolkit import Action, build_annotations, build_description, missing, needs
from plane_mcp.toolkit.weburl import WEB_URL_ENV, web_base

logger = get_logger(__name__)

NAME = "workitem_attachment"
TITLE = "Work item attachments"

ACTIONS = (
    Action("list", ("project_id", "workitem_id"), read=True),
    Action(
        "read",
        ("project_id", "workitem_id", "attachment_id"),
        note="returns images and text inline; use download_url for anything else",
        read=True,
    ),
    Action("download_url", ("project_id", "workitem_id", "attachment_id"), read=True),
    Action("upload_from_url", ("project_id", "workitem_id", "url"), ("name",), open_world=True),
    Action(
        "upload_begin",
        ("project_id", "workitem_id", "name", "size"),
        ("content_type",),
        note="uploads a local file: returns a curl command that posts it to storage; run it, then upload_complete",
    ),
    Action(
        "upload_complete",
        ("project_id", "workitem_id", "attachment_id"),
        note="after the upload_begin curl succeeds; until then the attachment does not show",
    ),
    Action("delete", ("project_id", "workitem_id", "attachment_id"), destructive=True),
)

FOOTER = (
    f"read supports PNG/JPEG/GIF/WEBP up to {IMAGE_READ_LIMIT // 1024 // 1024} MB and "
    f"TXT/MD/CSV/HTML/XML/YAML/JSON up to {TEXT_READ_LIMIT // 1024 // 1024} MB. "
    "Get attachment_id from the list action. upload_from_url fetches the file server-side, so "
    "the URL must be reachable without authentication and must not resolve to a private address. "
    "For a file on your own machine use upload_begin with its name and exact size in bytes, run the "
    "curl it returns with FILE set to the file's path, then call upload_complete with the "
    "attachment_id it returned. The presigned upload expires, so run it straight away."
)

LEGACY = {
    "list_work_item_attachments": "list",
    "read_work_item_attachment": "read",
    "get_work_item_attachment_download_url": "download_url",
    "upload_work_item_attachment_from_url": "upload_from_url",
    "delete_work_item_attachment": "delete",
}


def _find(client, workspace_slug: str, project_id: str, workitem_id: str, attachment_id: str):
    """Locate attachment metadata. The retrieve endpoint returns bytes, so list instead."""
    try:
        attachments = client.work_items.attachments.list(
            workspace_slug=workspace_slug, project_id=project_id, work_item_id=workitem_id
        )
    except HttpError as exc:
        raise ValueError(f"Failed to fetch attachment metadata: HTTP {exc.status_code} - {exc.response}") from exc
    attachment = next((a for a in attachments if a.id == attachment_id), None)
    if attachment is None:
        raise ValueError(f"Attachment {attachment_id!r} not found on work item {workitem_id!r}")
    return attachment


def _download_url(client, workspace_slug: str, project_id: str, workitem_id: str, attachment_id: str) -> str:
    try:
        return client.work_items.attachments.get_download_url(
            workspace_slug=workspace_slug,
            project_id=project_id,
            work_item_id=workitem_id,
            attachment_id=attachment_id,
        )
    except HttpError as exc:
        raise ValueError(f"Failed to get download URL: HTTP {exc.status_code} - {exc.response}") from exc


def _public_download_url(client, workspace_slug: str, project_id: str, workitem_id: str, attachment_id: str) -> str:
    """A download URL signed for PLANE_WEB_URL's host, when the API is reached on another origin.

    Plane signs for the request's Host, and a presigned GET signs the host, so it cannot be moved after.
    """
    api = client.work_items.attachments
    url = api._build_url(f"{workspace_slug}/projects/{project_id}/work-items/{workitem_id}/attachments/{attachment_id}")
    if os.getenv(WEB_URL_ENV, "").strip() and _origin(url) != _origin(web_base()):
        web = urlsplit(web_base())
        headers = {**api._headers(), "Host": web.netloc, "X-Forwarded-Proto": web.scheme}
        try:
            response = api.session.get(url, headers=headers, allow_redirects=False, timeout=api.config.timeout)
            if response.is_redirect:
                return response.headers["Location"]
            reason = f"HTTP {response.status_code}"
        except requests.RequestException as exc:
            reason = str(exc)
        # e.g. a restricted ALLOWED_HOSTS; the API's own signing is still right for callers beside the server
        logger.warning("attachment link: signing for %s failed (%s); using the API host", web.netloc, reason)
    return _download_url(client, workspace_slug, project_id, workitem_id, attachment_id)


def _read(client, workspace_slug: str, project_id: str, workitem_id: str, attachment_id: str):
    attachment = _find(client, workspace_slug, project_id, workitem_id, attachment_id)
    attrs = attachment.attributes or {}
    name = attrs.get("name") or attachment_id
    content_type = attrs.get("type") or ""
    if not content_type or content_type == "application/octet-stream":
        content_type = mimetypes.guess_type(name)[0] or "application/octet-stream"

    is_image = content_type in READABLE_IMAGE_TYPES
    is_text = content_type in READABLE_TEXT_TYPES
    if not is_image and not is_text:
        raise ValueError(
            f"Unsupported content type {content_type!r} for file {name!r}. Supported: "
            "PNG/JPEG/GIF/WEBP (images) and TXT/MD/CSV/HTML/XML/YAML/JSON (text). "
            "For PDFs and Office documents use the download_url action."
        )

    # An internal API origin need not serve storage, so fetch the link callers get.
    url = _public_download_url(client, workspace_slug, project_id, workitem_id, attachment_id)
    try:
        with PlaneSession() as session:
            response = session.get(url, timeout=HTTP_TIMEOUT)
        response.raise_for_status()
    except requests.RequestException as exc:
        raise ValueError(f"Failed to fetch attachment content: {exc}") from exc

    payload = response.content
    limit = IMAGE_READ_LIMIT if is_image else TEXT_READ_LIMIT
    if len(payload) > limit:
        raise ValueError(
            f"{name!r} is {len(payload) / 1024 / 1024:.1f} MB, which exceeds the "
            f"{limit // 1024 // 1024} MB limit. Use the download_url action instead."
        )
    if is_image:
        # FastMCP Image(format=X) sets the MIME type to "image/X", so strip the prefix.
        return Image(data=payload, format=content_type.removeprefix("image/"))
    return payload.decode("utf-8", errors="replace")


def _upload(client, workspace_slug: str, project_id: str, workitem_id: str, url: str, name: str):
    try:
        response = fetch_validated_get(url, max_bytes=UPLOAD_SIZE_LIMIT)
        response.raise_for_status()
    except ValueError as exc:
        raise ValueError(f"Failed to fetch file from {url!r}: {exc}") from exc

    declared = response.headers.get("Content-Length")
    payload = response.content
    size = max(int(declared) if declared else 0, len(payload))
    if size > UPLOAD_SIZE_LIMIT:
        raise ValueError(
            f"File at {url!r} is too large ({size // 1024 // 1024} MB). Maximum allowed "
            f"size is {UPLOAD_SIZE_LIMIT // 1024 // 1024} MB."
        )

    filename = name or os.path.basename(urlparse(url).path.rstrip("/")) or "attachment"
    raw_type = response.headers.get("Content-Type", "")
    content_type = raw_type.split(";")[0].strip() if raw_type else ""
    if not content_type or content_type == "application/octet-stream":
        content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"

    try:
        attachment = client.work_items.attachments.upload_from_bytes(
            workspace_slug=workspace_slug,
            project_id=project_id,
            work_item_id=workitem_id,
            file_bytes=payload,
            name=filename,
            content_type=content_type,
        )
    except HttpError as exc:
        raise ValueError(f"Failed to upload attachment: HTTP {exc.status_code} - {exc.response}") from exc
    return attachment_to_dict(attachment, workspace_slug)


def _reachable(url: str) -> str:
    """`url` moved onto the web app's origin when Plane signed it for an API origin a caller may not reach.

    The POST policy signs the bucket, key and fields, not the host, so the move keeps it valid.
    """
    if not is_plane_origin(url):
        return url
    web = urlsplit(web_base())
    return urlunsplit(urlsplit(url)._replace(scheme=web.scheme, netloc=web.netloc))


def _curl(url: str, fields: dict[str, Any]) -> str:
    """A curl command that posts $FILE with the presigned fields; the file must come last."""
    parts = ["curl", "--fail-with-body", "-sS"]
    for key, value in fields.items():
        # --form-string: a value starting with @ or < is sent as text, never read as a file.
        parts += ["--form-string", shlex.quote(f"{key}={value}")]
    parts += ["-F", '"file=@$FILE"', shlex.quote(url)]
    return " ".join(parts)


def _begin(client, workspace_slug: str, project_id: str, workitem_id: str, name: str, size: int, content_type: str):
    if size <= 0:
        return "Error: size is the file's exact size in bytes, and must be greater than 0."
    if size > UPLOAD_SIZE_LIMIT:
        return f"Error: the file is {size} bytes; the maximum is {UPLOAD_SIZE_LIMIT // 1024 // 1024} MB."
    content_type = content_type or mimetypes.guess_type(name)[0] or "application/octet-stream"
    try:
        # The SDK's create() cannot parse this response (the attachment is nested), so post as its upload does.
        raw = client.work_items.attachments._post(
            f"{workspace_slug}/projects/{project_id}/work-items/{workitem_id}/attachments",
            {"name": name, "type": content_type, "size": size},
        )
    except HttpError as exc:
        raise ValueError(f"Failed to create attachment: HTTP {exc.status_code} - {exc.response}") from exc
    upload = raw["upload_data"]
    url = _reachable(upload["url"])
    fields = upload.get("fields") or {}
    return {
        "attachment_id": str(raw["asset_id"]),
        "upload_url": url,
        "upload_fields": fields,
        "curl": _curl(url, fields),
        "next": "Run FILE=<path to the file> first, then curl, then upload_complete with this attachment_id.",
    }


def _complete(client, workspace_slug: str, project_id: str, workitem_id: str, attachment_id: str):
    try:
        # Plane answers 204 with no body, which the SDK's update() cannot parse.
        client.work_items.attachments._patch(
            f"{workspace_slug}/projects/{project_id}/work-items/{workitem_id}/attachments/{attachment_id}",
            {"is_uploaded": True},
        )
    except HttpError as exc:
        raise ValueError(f"Failed to mark attachment uploaded: HTTP {exc.status_code} - {exc.response}") from exc
    return attachment_to_dict(_find(client, workspace_slug, project_id, workitem_id, attachment_id), workspace_slug)


def register(mcp: FastMCP) -> None:
    @mcp.tool(
        name=NAME,
        description=build_description("Files attached to a work item.", ACTIONS, FOOTER),
        annotations=build_annotations(TITLE, ACTIONS),
    )
    def workitem_attachment(
        action: Literal["list", "read", "download_url", "upload_from_url", "upload_begin", "upload_complete", "delete"],
        project_id: str = "",
        workitem_id: str = "",
        attachment_id: str = "",
        url: str = "",
        name: str = "",
        size: int = 0,
        content_type: str = "",
    ) -> Image | list[dict[str, Any]] | dict[str, Any] | str | None:
        client, workspace_slug = get_plane_client_context()

        if error := needs(action, project_id=project_id, workitem_id=workitem_id):
            return error

        if action == "list":
            attachments = client.work_items.attachments.list(
                workspace_slug=workspace_slug, project_id=project_id, work_item_id=workitem_id
            )
            return [attachment_to_dict(a, workspace_slug) for a in attachments]

        if action == "upload_from_url":
            if not url:
                return missing(action, "url")
            return _upload(client, workspace_slug, project_id, workitem_id, url, name)

        if action == "upload_begin":
            if error := needs(action, name=name, size=size):
                return error
            return _begin(client, workspace_slug, project_id, workitem_id, name, size, content_type)

        if not attachment_id:
            return missing(action, "attachment_id")

        if action == "upload_complete":
            return _complete(client, workspace_slug, project_id, workitem_id, attachment_id)

        if action == "read":
            return _read(client, workspace_slug, project_id, workitem_id, attachment_id)

        if action == "download_url":
            attachment = _find(client, workspace_slug, project_id, workitem_id, attachment_id)
            attrs = attachment.attributes or {}
            return {
                "download_url": _public_download_url(client, workspace_slug, project_id, workitem_id, attachment_id),
                "attachment_id": attachment_id,
                "name": attrs.get("name") or attachment_id,
            }

        client.work_items.attachments.delete(
            workspace_slug=workspace_slug,
            project_id=project_id,
            work_item_id=workitem_id,
            attachment_id=attachment_id,
        )
        return None
