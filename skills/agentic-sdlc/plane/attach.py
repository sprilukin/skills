#!/usr/bin/env python3
"""Attaches a local file to a Plane work item (the MCP server can attach only from a URL).

    attach.py <project-id> <work-item-id> <file>

Reads PLANE_BASE_URL, PLANE_API_KEY and PLANE_WORKSPACE_SLUG from the environment. Plane's three steps: ask for upload
credentials, post the file to the storage they name, tell Plane the upload is done. The key goes to Plane only, never
to the storage address. Standard library only; prints the attachment id on success.

Plane's documentation does not show the credentials response, so the reader below accepts the shapes Plane uses
(`upload_data.url` and `upload_data.fields`, with the id as `attachment.id`, `asset_id` or `id`) and fails with the keys it did
see otherwise. The first run against a live instance confirms it.
"""

import json
import mimetypes
import os
import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path

MAX_BYTES = 25 * 1024 * 1024


class AttachError(Exception):
    pass


def request(method, url, key=None, body=None, headers=None):
    headers = dict(headers or {})
    if key:
        headers["X-API-Key"] = key
    data = body
    if isinstance(body, (dict, list)):
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    call = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(call, timeout=60) as response:
            raw = response.read()
            return response.status, json.loads(raw) if raw.strip().startswith((b"{", b"[")) else None
    except urllib.error.HTTPError as error:
        raise AttachError("%s %s answered %d" % (method, url.split("?")[0], error.code)) from None
    except urllib.error.URLError as error:
        raise AttachError("%s %s failed: %s" % (method, url.split("?")[0], error.reason)) from None


def multipart(fields, name, filename, content):
    """A multipart/form-data body: the form fields in order, the file last (storage policies need that)."""
    boundary = "----plane" + uuid.uuid4().hex
    parts = []
    for field, value in fields.items():
        parts.append(
            ('--%s\r\nContent-Disposition: form-data; name="%s"\r\n\r\n%s\r\n' % (boundary, field, value)).encode("utf-8")
        )
    parts.append(
        (
            '--%s\r\nContent-Disposition: form-data; name="%s"; filename="%s"\r\n'
            "Content-Type: application/octet-stream\r\n\r\n" % (boundary, name, filename)
        ).encode("utf-8")
    )
    parts.append(content)
    parts.append(("\r\n--%s--\r\n" % boundary).encode("utf-8"))
    return b"".join(parts), "multipart/form-data; boundary=" + boundary


def read_credentials(answer):
    try:
        upload = answer["upload_data"]
        url, fields = upload["url"], upload["fields"]
    except (KeyError, TypeError):
        keys = sorted(answer) if isinstance(answer, dict) else type(answer).__name__
        raise AttachError("The credentials answer has no upload_data.url and fields; it holds: %s" % (keys,)) from None
    attachment = answer.get("attachment")
    attachment_id = (attachment.get("id") if isinstance(attachment, dict) else None) or answer.get("asset_id") or answer.get("id")
    if not attachment_id:
        raise AttachError("The credentials answer names no attachment id; it holds: %s" % (sorted(answer),))
    return url, fields, attachment_id


def attach(base, key, workspace, project, work_item, path):
    path = Path(path)
    if not path.is_file():
        raise AttachError("%s is not a file." % path)
    content = path.read_bytes()
    if len(content) > MAX_BYTES:
        raise AttachError("%s is %d bytes; the limit here is %d." % (path.name, len(content), MAX_BYTES))
    mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    item = "%s/api/v1/workspaces/%s/projects/%s/work-items/%s/attachments/" % (base.rstrip("/"), workspace, project, work_item)
    _, answer = request("POST", item, key, {"name": path.name, "type": mime, "size": len(content)})
    url, fields, attachment_id = read_credentials(answer)
    fields = dict(fields)
    fields.setdefault("Content-Type", mime)
    body, content_type = multipart(fields, "file", path.name, content)
    request("POST", url, None, body, {"Content-Type": content_type})
    request("PATCH", "%s%s/" % (item, attachment_id), key, {"is_uploaded": True})
    return attachment_id


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 3:
        print(__doc__)
        return 2
    missing = [name for name in ("PLANE_BASE_URL", "PLANE_API_KEY", "PLANE_WORKSPACE_SLUG") if not os.environ.get(name)]
    if missing:
        print("Set %s in the environment." % ", ".join(missing))
        return 2
    try:
        print(
            attach(
                os.environ["PLANE_BASE_URL"],
                os.environ["PLANE_API_KEY"],
                os.environ["PLANE_WORKSPACE_SLUG"],
                *argv,
            )
        )
    except AttachError as error:
        print("Not attached: %s" % error)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
