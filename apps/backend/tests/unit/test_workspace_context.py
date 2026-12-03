"""Workspace context rules that do not open a database."""

from uuid import uuid4

import pytest

from relay.api.errors import APIError
from relay.api.workspace_context import (
    MembershipGrant,
    require_workspace,
    resolve_dev_header,
    resolve_identity,
)


def test_dev_header_requires_a_real_workspace_id():
    workspace_id = uuid4()

    with pytest.raises(APIError) as missing:
        resolve_dev_header(None, exists=lambda _workspace_id: True)
    assert missing.value.status_code == 401
    assert missing.value.code == "workspace_required"

    with pytest.raises(APIError) as unknown:
        resolve_dev_header(str(workspace_id), exists=lambda _workspace_id: False)
    assert unknown.value.status_code == 404
    assert unknown.value.code == "workspace_not_found"

    context = resolve_dev_header(str(workspace_id), exists=lambda candidate: candidate == workspace_id)
    assert context.workspace_id == workspace_id
    assert context.principal_id is None
    assert context.auth_mode == "dev_header"


def test_identity_seam_rejects_a_header_that_disagrees_with_the_grant():
    grant = MembershipGrant(principal_id=uuid4(), workspace_id=uuid4())

    with pytest.raises(APIError) as caught:
        resolve_identity(grant, str(uuid4()))

    assert caught.value.status_code == 403
    assert caught.value.code == "workspace_mismatch"


def test_identity_seam_uses_the_grant_when_the_header_matches_or_is_absent():
    grant = MembershipGrant(principal_id=uuid4(), workspace_id=uuid4())

    matched = resolve_identity(grant, str(grant.workspace_id))
    absent = resolve_identity(grant, None)
    blank = resolve_identity(grant, "  ")

    assert matched.workspace_id == grant.workspace_id
    assert matched.principal_id == grant.principal_id
    assert matched.auth_mode == "identity"
    assert absent.workspace_id == grant.workspace_id
    assert blank.auth_mode == "identity"


def test_live_dependency_does_not_call_the_identity_resolver():
    import inspect

    assert "resolve_identity" not in inspect.getsource(require_workspace)
