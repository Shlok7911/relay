"""Workspace creation. Membership is not created until the identity adapter exists."""

import re
from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from relay.api.deps import get_session
from relay.api.errors import APIError
from relay.api.workspace_context import WorkspaceContext, require_dev_mode, require_workspace
from relay.models import Workspace
from relay.schemas.http import WorkspaceCreate, WorkspaceUpdate, WorkspaceView

router = APIRouter(tags=["workspaces"])

_NON_SLUG = re.compile(r"[^a-z0-9]+")


@router.post("/workspaces", response_model=WorkspaceView, status_code=201)
def create_workspace(body: WorkspaceCreate, session: Session = Depends(get_session)) -> WorkspaceView:
    require_dev_mode()
    workspace = Workspace(name=body.name, slug=_unique_slug(session, body.name))
    session.add(workspace)
    session.flush()
    return WorkspaceView(id=workspace.id, name=workspace.name, slug=workspace.slug)


@router.get("/workspaces/{workspace_id}", response_model=WorkspaceView)
def get_workspace(
    workspace_id: UUID,
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> WorkspaceView:
    if workspace_id != context.workspace_id:
        raise APIError(404, "workspace_not_found", "Workspace does not exist.")
    workspace = session.get(Workspace, workspace_id)
    if workspace is None:
        raise APIError(404, "workspace_not_found", "Workspace does not exist.")
    return WorkspaceView(id=workspace.id, name=workspace.name, slug=workspace.slug)


@router.patch("/workspaces/{workspace_id}", response_model=WorkspaceView)
def update_workspace(
    workspace_id: UUID,
    body: WorkspaceUpdate,
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> WorkspaceView:
    """Rename a workspace. The id, documents, and datasets stay on the same row."""

    if workspace_id != context.workspace_id:
        raise APIError(404, "workspace_not_found", "Workspace does not exist.")
    workspace = session.get(Workspace, workspace_id)
    if workspace is None:
        raise APIError(404, "workspace_not_found", "Workspace does not exist.")
    workspace.name = body.name
    workspace.slug = _unique_slug(session, body.name, ignore_id=workspace.id)
    session.flush()
    return WorkspaceView(id=workspace.id, name=workspace.name, slug=workspace.slug)


def _unique_slug(session: Session, name: str, *, ignore_id: UUID | None = None) -> str:
    base = _NON_SLUG.sub("-", name.casefold()).strip("-")[:72].strip("-") or "workspace"
    candidate = base
    number = 2
    while True:
        owner = session.scalar(select(Workspace.id).where(Workspace.slug == candidate))
        if owner is None or owner == ignore_id:
            return candidate
        suffix = f"-{number}"
        candidate = f"{base[: 80 - len(suffix)]}{suffix}"
        number += 1
