"""Models for the self-assignable roles feature (`/roles`)."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


class SelfRoleMode(StrEnum):
    """Behaviour of a self-role message.

    Attributes:
        NORMAL (str): Each button toggles its role independently.
        UNIQUE (str): Only one role of the message can be held at a time.
    """

    NORMAL = "normal"
    """Each button toggles its role independently."""
    UNIQUE = "unique"
    """Only one role of the message can be held at a time."""


class SelfRoleAction(StrEnum):
    """Kind of change recorded in the history.

    Attributes:
        ADD (str): The member took the role.
        REMOVE (str): The member dropped the role.
        REPLACE (str): The role was removed because another one was chosen (unique mode).
        EXPIRE (str): The role was removed because its duration elapsed.
    """

    ADD = "add"
    """The member took the role."""
    REMOVE = "remove"
    """The member dropped the role."""
    REPLACE = "replace"
    """The role was removed because another one was chosen (unique mode)."""
    EXPIRE = "expire"
    """The role was removed because its duration elapsed."""


@dataclass
class SelfRoleMessage:
    """A published message whose buttons let members pick roles.

    Attributes:
        message_id (int): The Discord message ID; 0 while the message is a draft.
        channel_id (int): The channel the message lives in.
        title (str): The title displayed in the embed.
        description (str | None): Optional text displayed above the role list.
        mode (SelfRoleMode): How the buttons behave.
        role_ids (list[int]): The roles offered, in display order.
        duration_days (int | None): When set, roles taken from this message expire after this many days.
    """

    message_id: int
    """The Discord message ID; 0 while the message is a draft."""
    channel_id: int
    """The channel the message lives in."""
    title: str
    """The title displayed in the embed."""
    description: str | None = None
    """Optional text displayed above the role list."""
    mode: SelfRoleMode = SelfRoleMode.NORMAL
    """How the buttons behave."""
    role_ids: list[int] = field(default_factory=list)
    """The roles offered, in display order."""
    duration_days: int | None = None
    """When set, roles taken from this message expire after this many days."""


@dataclass(frozen=True)
class RoleExpiration:
    """A temporary role whose time is up.

    Attributes:
        guild_id (int): The server.
        member_id (int): The member holding the role.
        role_id (int): The role to take back.
    """

    guild_id: int
    """The server."""
    member_id: int
    """The member holding the role."""
    role_id: int
    """The role to take back."""


@dataclass(frozen=True)
class SelfRoleEvent:
    """A history entry for a self-role change, by ID only.

    Attributes:
        ts_iso (str): ISO timestamp of the change.
        user_id (int): The member concerned.
        role_id (int): The role concerned.
        action (SelfRoleAction): What happened.
    """

    ts_iso: str
    """ISO timestamp of the change."""
    user_id: int
    """The member concerned."""
    role_id: int
    """The role concerned."""
    action: SelfRoleAction
    """What happened."""
