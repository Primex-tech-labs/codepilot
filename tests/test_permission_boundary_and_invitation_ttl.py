from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.extensions import db
from app.models import ActivityEvent, Workspace, WorkspaceInvitation, WorkspaceMember
from app.models.activity_event import EVENT_COMMENT_ADDED, EVENT_MEMBER_ADDED
from app.models.workspace_member import ROLE_CONTRIBUTOR, ROLE_OWNER, ROLE_VIEWER
from app.services import ratelimit
from app.services.permissions import role_can, role_for


def _setup_workspace_with_roles(make_user):
    owner = make_user(username="permowner", email="perm-owner@example.com")
    viewer = make_user(username="permviewer", email="perm-viewer@example.com")
    contributor = make_user(username="permcontrib", email="perm-contrib@example.com")
    outsider = make_user(username="permoutsider", email="perm-outsider@example.com")

    workspace = Workspace(user_id=owner.id, name="Boundary Workspace")
    db.session.add(workspace)
    db.session.commit()

    db.session.add_all(
        [
            WorkspaceMember(workspace_id=workspace.id, user_id=viewer.id, role=ROLE_VIEWER),
            WorkspaceMember(
                workspace_id=workspace.id,
                user_id=contributor.id,
                role=ROLE_CONTRIBUTOR,
            ),
        ]
    )
    db.session.commit()
    return workspace, owner, viewer, contributor, outsider


def test_permission_boundaries_for_non_member_unknown_and_member_roles(
    client, make_user, login
) -> None:
    workspace, owner, viewer, contributor, outsider = _setup_workspace_with_roles(make_user)

    assert role_for(workspace.id, outsider) is None
    assert role_for(workspace.id, viewer) == ROLE_VIEWER
    assert role_for(workspace.id, contributor) == ROLE_CONTRIBUTOR
    assert role_for(workspace.id, owner) == ROLE_OWNER

    restricted_caps = (
        "manage_members",
        "manage_invitations",
        "manage_settings",
        "transfer_ownership",
        "view_audit",
    )
    for cap in restricted_caps:
        assert role_can("unknown_role", cap) is False
        assert role_can(None, cap) is False
        assert role_can(ROLE_VIEWER, cap) is False
        assert role_can(ROLE_CONTRIBUTOR, cap) is False
        assert role_can(ROLE_OWNER, cap) is True

    # Non-member receives uniform 404 on workspace/invitation surfaces
    login(email=outsider.email)
    assert client.get(f"/workspaces/api/workspaces/{workspace.id}/invitations").status_code == 404
    assert (
        client.post(
            f"/workspaces/api/workspaces/{workspace.id}/invitations",
            json={"email": "new@example.com", "role": ROLE_VIEWER},
        ).status_code
        == 404
    )

    # Low-privilege members (viewer & contributor) cannot access admin/invitation list
    for member in (viewer, contributor):
        login(email=member.email)
        resp = client.get(f"/workspaces/api/workspaces/{workspace.id}/invitations")
        assert resp.status_code in (403, 404)

    # Owner succeeds on the same surface
    login(email=owner.email)
    owner_resp = client.get(f"/workspaces/api/workspaces/{workspace.id}/invitations")
    assert owner_resp.status_code == 200


def test_invitation_expires_after_invite_ttl_hours(app, client, make_user, login) -> None:
    app.config["INVITE_TTL_HOURS"] = 12
    owner = make_user(username="ttlowner", email="ttl-owner@example.com")
    invitee = make_user(username="ttlinvitee", email="ttl-invitee@example.com")
    workspace = Workspace(user_id=owner.id, name="TTL Workspace")
    db.session.add(workspace)
    db.session.commit()

    login(email=owner.email)
    create_resp = client.post(
        f"/workspaces/api/workspaces/{workspace.id}/invitations",
        json={"email": invitee.email, "role": ROLE_VIEWER},
    )
    assert create_resp.status_code == 201
    raw_token = create_resp.get_json()["token"]

    invitation = WorkspaceInvitation.query.filter_by(workspace_id=workspace.id).one()
    now_utc = datetime.now(UTC)
    expires_at = invitation.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)
    remaining = expires_at - now_utc
    assert timedelta(hours=11) <= remaining <= timedelta(hours=12, minutes=1)

    # Force expiry past INVITE_TTL_HOURS
    invitation.expires_at = datetime.now(UTC) - timedelta(minutes=5)
    db.session.commit()

    login(email=invitee.email)
    accept_resp = client.post(f"/workspaces/api/invitations/{raw_token}/accept")
    assert accept_resp.status_code in (400, 404, 410)
    membership = WorkspaceMember.query.filter_by(
        workspace_id=workspace.id, user_id=invitee.id
    ).first()
    assert membership is None


def test_invitation_endpoints_enforce_rate_limit_window(app, client, make_user, login) -> None:
    ratelimit.reset()
    app.config["RATE_LIMIT_MAX"] = 3
    app.config["RATE_LIMIT_WINDOW_SECONDS"] = 60

    make_user(username="rluser", email="rl-user@example.com")
    login(email="rl-user@example.com")

    statuses = []
    for _ in range(5):
        resp = client.post("/workspaces/api/invitations/nonexistent-token/accept")
        statuses.append(resp.status_code)

    assert statuses[0] == 404
    assert 429 in statuses
    ratelimit.reset()


def test_activity_feed_hides_audit_events_from_members_and_shows_to_owner(
    client, make_user, login
) -> None:
    workspace, owner, viewer, contributor, _ = _setup_workspace_with_roles(make_user)

    db.session.add_all(
        [
            ActivityEvent(
                workspace_id=workspace.id,
                actor_id=owner.id,
                event_type=EVENT_MEMBER_ADDED,
                created_at=datetime.now(UTC) - timedelta(minutes=2),
            ),
            ActivityEvent(
                workspace_id=workspace.id,
                actor_id=owner.id,
                event_type=EVENT_COMMENT_ADDED,
                created_at=datetime.now(UTC) - timedelta(minutes=1),
            ),
        ]
    )
    db.session.commit()

    for member in (viewer, contributor):
        login(email=member.email)
        member_data = client.get(f"/workspaces/api/workspaces/{workspace.id}/activity").get_json()
        member_types = [item["event_type"] for item in member_data["items"]]
        assert EVENT_MEMBER_ADDED not in member_types
        assert EVENT_COMMENT_ADDED in member_types

    login(email=owner.email)
    owner_data = client.get(f"/workspaces/api/workspaces/{workspace.id}/activity").get_json()
    owner_types = [item["event_type"] for item in owner_data["items"]]
    assert EVENT_MEMBER_ADDED in owner_types
    assert EVENT_COMMENT_ADDED in owner_types
