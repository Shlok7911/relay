"""Workspace mapping profiles.

Active versions are immutable. Saving a changed mapping creates the next version.
"""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from relay.api.deps import get_session
from relay.api.errors import APIError
from relay.api.present import saved_mapping_view
from relay.api.workspace_context import WorkspaceContext, require_workspace
from relay.ingestion.confirmation import ConfirmationError, list_mapping_profiles, save_mapping_profile
from relay.schemas.http import ProfileCreateBody, ProfileListView, ProfileSavedView, ProfileSummaryView

router = APIRouter(tags=["mapping-profiles"])


@router.get("/mapping-profiles", response_model=ProfileListView)
def get_mapping_profiles(
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> ProfileListView:
    profiles = list_mapping_profiles(session, context.workspace_id)
    return ProfileListView(
        profiles=[
            ProfileSummaryView(
                id=profile.id,
                name=profile.name,
                version=profile.version,
                status=profile.status,
                structural_fingerprint=profile.structural_fingerprint,
                schema_version=profile.schema_version,
                current=profile.current,
                created_at=profile.created_at,
            )
            for profile in profiles
        ]
    )


@router.post("/mapping-profiles", response_model=ProfileSavedView, status_code=201)
def create_mapping_profile(
    body: ProfileCreateBody,
    context: WorkspaceContext = Depends(require_workspace),
    session: Session = Depends(get_session),
) -> ProfileSavedView:
    try:
        saved = save_mapping_profile(session, context.workspace_id, body.job_id, body.name)
    except ConfirmationError as exc:
        raise APIError(exc.status_code, exc.code, exc.message) from exc
    return ProfileSavedView(
        id=saved.id,
        name=saved.name,
        version=saved.version,
        status=saved.status,
        structural_fingerprint=saved.structural_fingerprint,
        schema_version=saved.schema_version,
        current=saved.current,
        created_at=saved.created_at,
        mappings=[saved_mapping_view(mapping) for mapping in saved.mappings],
    )
