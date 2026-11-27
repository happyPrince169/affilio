"""Per-Page capability checks for Facebook Pages (D2.2B.1).

Publishing and commenting are separate capabilities with separate requirements:

| Capability | Page task       | Scopes                                                    |
| ---------- | --------------- | --------------------------------------------------------- |
| Publish    | CREATE_CONTENT  | META_OAUTH_SCOPES minus every comment scope                |
| Comment    | MODERATE        | META_COMMENT_REQUIRED_SCOPES (optional per Page)           |

A Page without comment permission keeps publishing exactly as before. Nothing here writes:
these are read-only verdicts computed from what the connection and the Page already record.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from affilio.core.config import Settings

if TYPE_CHECKING:
    from affilio.modules.accounts.models import PlatformConnection, SocialAccount

MODERATE_TASK = "MODERATE"

# Verdicts for comment automation, most fundamental first.
COMMENT_OK = "ok"
COMMENT_NOT_CONNECTED = "not_connected"
COMMENT_TASKS_UNKNOWN = "unknown"
COMMENT_MISSING_SCOPES = "missing_comment_scopes"
COMMENT_MISSING_MODERATE = "missing_moderate_task"


@dataclass(frozen=True, slots=True)
class CommentPermission:
    status: str
    missing_scopes: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return self.status == COMMENT_OK


def missing_comment_scopes(settings: Settings, connection: PlatformConnection | None) -> list[str]:
    granted = set(connection.granted_scopes or []) if connection is not None else set()
    return [s for s in settings.meta_comment_required_scopes if s not in granted]


def comment_permission(settings: Settings, account: SocialAccount) -> CommentPermission:
    """Can automation comment as this Page? Scopes first, then the Page task."""
    if not account.is_connected or account.connection is None:
        return CommentPermission(COMMENT_NOT_CONNECTED)
    missing = missing_comment_scopes(settings, account.connection)
    if missing:
        return CommentPermission(COMMENT_MISSING_SCOPES, tuple(missing))
    if account.page_tasks is None:
        return CommentPermission(COMMENT_TASKS_UNKNOWN)
    if MODERATE_TASK not in account.page_tasks:
        return CommentPermission(COMMENT_MISSING_MODERATE)
    return CommentPermission(COMMENT_OK)
