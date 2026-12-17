"""The only workspace-access seam.

Route modules accept ``WorkspaceContext`` and do not read a client workspace
header. In ``dev_header`` mode this module checks that header against a
workspace row. The header selects context. It is not a credential.

When ``RELAY_WORKSPACE_ID`` is set, the header must match that workspace.
The identity adapter is not wired: a membership grant is the authorization
source, and a disagreeing header is rejected.
"""

from collections.abc import Callable
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, Header
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from relay.api.deps import get_session
from relay.api.errors import APIError
from relay.core.config import get_settings
from relay.models import Workspace

_HEADER = "X-Workspace-Id"


class WorkspaceContext(BaseModel):
    model_config = ConfigDict(frozen=True)

    workspace_id: UUID
    principal_id: UUID | None = None
    auth_mode: Literal["dev_header", "identity"]


class MembershipGrant(BaseModel):
    """Stub grant for the identity seam. Membership tables are not migrated."""

    model_config = ConfigDict(frozen=True)

    principal_id: UUID
    workspace_id: UUID


def require_dev_mode() -> None:
    if get_settings().auth_mode != "dev_header":
        raise _identity_not_implemented()


def require_workspace(
    workspace_header: Annotated[str | None, Header(alias=_HEADER)] = None,
    session: Session = Depends(get_session),
) -> WorkspaceContext:
    """Supply workspace context. The header is read only in this dependency."""

    require_dev_mode()
    context = resolve_dev_header(
        workspace_header,
        exists=lambda workspace_id: session.get(Workspace, workspace_id) is not None,
    )
    _enforce_configured_workspace(context.workspace_id)
    return context


def resolve_dev_header(
    header_value: str | None,
    *,
    exists: Callable[[UUID], bool],
) -> WorkspaceContext:
    if header_value is None or not header_value.strip():
        raise APIError(401, "workspace_required", "A workspace id is required.")
    workspace_id = _parse_uuid(header_value)
    if workspace_id is None:
        raise APIError(401, "workspace_invalid", "The workspace id is not a valid id.")
    if not exists(workspace_id):
        raise APIError(404, "workspace_not_found", "Workspace does not exist.")
    return WorkspaceContext(workspace_id=workspace_id, principal_id=None, auth_mode="dev_header")


def resolve_identity(grant: MembershipGrant, header_value: str | None) -> WorkspaceContext:
    """Authorize from the grant. A client workspace id is not proof of access.

    This function is not called by the live dependency. Identity mode stays
    unwired until membership tables and a session exist.
    """

    if header_value is not None and header_value.strip():
        parsed = _parse_uuid(header_value)
        if parsed != grant.workspace_id:
            raise APIError(
                403,
                "workspace_mismatch",
                "The workspace header does not match the membership grant.",
            )
    return WorkspaceContext(
        workspace_id=grant.workspace_id,
        principal_id=grant.principal_id,
        auth_mode="identity",
    )


def _enforce_configured_workspace(workspace_id: UUID) -> None:
    """Reject a header that tries to leave the deployed workspace.

    An empty setting keeps local multi-workspace tests unchanged.
    """

    raw = get_settings().configured_workspace_id.strip()
    if not raw:
        return
    pinned = _parse_uuid(raw)
    if pinned is None or pinned != workspace_id:
        raise APIError(
            403,
            "workspace_mismatch",
            "The workspace header does not match the configured workspace.",
        )


def _identity_not_implemented() -> APIError:
    return APIError(
        501,
        "identity_not_implemented",
        "The identity adapter is not implemented. Workspace access is not taken from a client header.",
    )


def _parse_uuid(value: str) -> UUID | None:
    try:
        return UUID(value.strip())
    except (ValueError, AttributeError):
        return None
