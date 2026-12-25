"""Curated catalog of Graph/Teams/Copilot actions, backing search_actions.

This is a hand-picked subset of the Graph v1.0 surface, not a full mirror of
it — the full surface is thousands of endpoints. Entries marked
stability="beta" or "verify" are less certain (newer Graph Copilot APIs move
fast); double-check against https://learn.microsoft.com/graph/api/overview
before relying on them in production. Anything not listed here is still
reachable via `execute_action` with a raw Graph path.
"""

from __future__ import annotations

from dataclasses import dataclass
from difflib import get_close_matches


@dataclass(frozen=True)
class ActionSpec:
    id: str
    method: str
    path_template: str
    description: str
    params: tuple[str, ...] = ()
    stability: str = "stable"  # "stable" | "beta" | "verify"
    # True for endpoints Microsoft Graph documents as delegated-auth-only
    # (Application permissions explicitly "Not supported"). This server only
    # implements app-only (client-credentials) auth, so execute_action must
    # refuse these rather than send a call that will always 403.
    requires_delegated_auth: bool = False
    # Least-privileged tenant-wide application permission Microsoft Learn lists
    # for the call. None where app-only auth cannot make it: /me paths,
    # delegated-only endpoints, and sending messages (app-only is supported for
    # migration imports alone).
    permission: str | None = None


CATALOG: tuple[ActionSpec, ...] = (
    # --- Teams & channels ---
    ActionSpec(
        "list_joined_teams",
        "GET",
        "/me/joinedTeams",
        "List teams the calling identity's delegated user is a member of. "
        "Note: app-only auth has no signed-in user — use list_teams_in_org "
        "or a specific /users/{id}/joinedTeams instead in that mode.",
    ),
    ActionSpec(
        "list_teams_in_org",
        "GET",
        "/teams",
        "List all Teams-enabled groups in the tenant (requires Team.ReadBasic.All).",
        permission="Team.ReadBasic.All",
    ),
    ActionSpec(
        "list_channels",
        "GET",
        "/teams/{team_id}/channels",
        "List channels in a team.",
        params=("team_id",),
        permission="Channel.ReadBasic.All",
    ),
    ActionSpec(
        "list_channel_messages",
        "GET",
        "/teams/{team_id}/channels/{channel_id}/messages",
        "List recent messages in a channel.",
        params=("team_id", "channel_id"),
        permission="ChannelMessage.Read.All",
    ),
    ActionSpec(
        "send_channel_message",
        "POST",
        "/teams/{team_id}/channels/{channel_id}/messages",
        "Post a message to a channel. Body: {'body': {'content': '<html or text>'}}.",
        params=("team_id", "channel_id"),
    ),
    ActionSpec(
        "list_team_members",
        "GET",
        "/teams/{team_id}/members",
        "List members of a team.",
        params=("team_id",),
        permission="TeamMember.Read.All",
    ),
    # --- Chats (1:1 / group, not channels) ---
    ActionSpec(
        "list_chat_messages",
        "GET",
        "/chats/{chat_id}/messages",
        "List messages in a 1:1 or group chat.",
        params=("chat_id",),
        permission="Chat.Read.All",
    ),
    ActionSpec(
        "send_chat_message",
        "POST",
        "/chats/{chat_id}/messages",
        "Send a message to a 1:1 or group chat. Body: {'body': {'content': '<html or text>'}}.",
        params=("chat_id",),
    ),
    # --- Online meetings & transcripts ---
    ActionSpec(
        "create_online_meeting",
        "POST",
        "/users/{user_id}/onlineMeetings",
        "Create a Teams online meeting on behalf of a user.",
        params=("user_id",),
        permission="OnlineMeetings.ReadWrite.All",
    ),
    ActionSpec(
        "get_online_meeting",
        "GET",
        "/users/{user_id}/onlineMeetings/{meeting_id}",
        "Get details of an online meeting.",
        params=("user_id", "meeting_id"),
        permission="OnlineMeetings.Read.All",
    ),
    ActionSpec(
        "list_meeting_transcripts",
        "GET",
        "/users/{user_id}/onlineMeetings/{meeting_id}/transcripts",
        "List transcript artifacts for a meeting (metadata only, not content).",
        params=("user_id", "meeting_id"),
        permission="OnlineMeetingTranscript.Read.All",
    ),
    ActionSpec(
        "get_meeting_transcript_content",
        "GET",
        "/users/{user_id}/onlineMeetings/{meeting_id}/transcripts/{transcript_id}/content",
        "Fetch the actual transcript content (VTT format) for a meeting.",
        params=("user_id", "meeting_id", "transcript_id"),
        permission="OnlineMeetingTranscript.Read.All",
    ),
    # --- Calendar ---
    ActionSpec(
        "list_calendar_events",
        "GET",
        "/users/{user_id}/calendar/events",
        "List calendar events for a user.",
        params=("user_id",),
        permission="Calendars.ReadBasic",
    ),
    ActionSpec(
        "create_calendar_event",
        "POST",
        "/users/{user_id}/calendar/events",
        "Create a calendar event for a user.",
        params=("user_id",),
        permission="Calendars.ReadWrite",
    ),
    # --- Users & presence ---
    ActionSpec(
        "get_user",
        "GET",
        "/users/{user_id}",
        "Get a user's profile by id or userPrincipalName.",
        params=("user_id",),
        permission="User.Read.All",
    ),
    ActionSpec(
        "list_users",
        "GET",
        "/users",
        "List users in the tenant (supports $filter, $search via execute_action params).",
        permission="User.Read.All",
    ),
    ActionSpec(
        "get_user_presence",
        "GET",
        "/users/{user_id}/presence",
        "Get a user's Teams presence (available/busy/away/offline).",
        params=("user_id",),
        permission="Presence.Read.All",
    ),
    # --- Copilot (newer Graph surface; verify before relying on in prod) ---
    ActionSpec(
        "copilot_retrieval_query",
        "POST",
        "/copilot/retrieval",
        "Query the Microsoft Graph Copilot Retrieval API for grounding content "
        "across connected data sources. Body: {queryString, dataSource: "
        "'sharePoint'|'oneDriveBusiness'|'externalItem', filterExpression?, "
        "dataSourceConfiguration?, maximumNumberOfResults? (max 25)}. Requires "
        "delegated (signed-in-user) auth — Application permissions are not "
        "supported by this endpoint. Not usable via this server's app-only "
        "auth; see the dedicated copilot_retrieval_query tool for details.",
        stability="verify",
        requires_delegated_auth=True,
    ),
)


def find(action_id: str) -> ActionSpec | None:
    for spec in CATALOG:
        if spec.id == action_id:
            return spec
    return None


def search(query: str) -> list[ActionSpec]:
    """Return catalog actions matching every whitespace-separated query word.

    Words are matched case-insensitively against the action id, description,
    and path parameter names, so "send channel message" finds
    send_channel_message even though that exact phrase is not in the text.
    """
    tokens = query.lower().split()
    if not tokens:
        return []

    def haystack(spec: ActionSpec) -> str:
        return " ".join((spec.id, spec.description, *spec.params)).lower()

    return [spec for spec in CATALOG if all(token in haystack(spec) for token in tokens)]


def suggest_ids(query: str, limit: int = 3) -> list[str]:
    """Suggest close catalog action ids for an unknown/typo'd action_id."""
    ids = [spec.id for spec in CATALOG]
    close = get_close_matches(query, ids, n=limit, cutoff=0.4)
    if close:
        return close
    return [spec.id for spec in search(query)][:limit]
