"""Models for the self-assignable roles feature (`/roles`)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any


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
        EXPIRE (str): The role was removed because its duration elapsed.
        REPLACE (str): The role was removed because another one was chosen (unique mode).
    """

    ADD = "add"
    """The member took the role."""
    REMOVE = "remove"
    """The member dropped the role."""
    EXPIRE = "expire"
    """The role was removed because its duration elapsed."""
    REPLACE = "replace"
    """The role was removed because another one was chosen (unique mode)."""


@dataclass
class SelfRoleMessage:
    """A published message whose buttons let members pick roles.

    Attributes:
        message_id (int): The Discord message ID.
        channel_id (int): The channel the message lives in.
        title (str): The title displayed in the embed.
        description (str | None): Optional text displayed above the role list.
        mode (SelfRoleMode): How the buttons behave.
        role_ids (list[int]): The roles offered, in display order.
        duration_days (int | None): When set, roles taken from this message expire after this many days.
    """

    message_id: int
    """The Discord message ID."""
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

    def to_dict(self) -> dict[str, Any]:
        """Serialize the message.

        Returns:
            dict[str, Any]: The dictionary representation.
        """
        data = asdict(self)
        data["mode"] = self.mode.value
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SelfRoleMessage:
        """Deserialize a message.

        Args:
            data (dict[str, Any]): The serialized message.

        Returns:
            SelfRoleMessage: The message.
        """
        try:
            mode = SelfRoleMode(data.get("mode", SelfRoleMode.NORMAL.value))
        except ValueError:
            mode = SelfRoleMode.NORMAL
        duration = data.get("duration_days")
        return cls(
            message_id=int(data.get("message_id", 0)),
            channel_id=int(data.get("channel_id", 0)),
            title=str(data.get("title", "")),
            description=data.get("description"),
            mode=mode,
            role_ids=[int(r) for r in data.get("role_ids", [])],
            duration_days=int(duration) if duration else None,
        )


@dataclass
class RoleExpiration:
    """A temporary role that must be removed at a given time.

    Attributes:
        user_id (int): The member holding the role.
        role_id (int): The role to remove.
        expires_at (str): ISO timestamp after which the role is removed.
    """

    user_id: int
    """The member holding the role."""
    role_id: int
    """The role to remove."""
    expires_at: str
    """ISO timestamp after which the role is removed."""

    def is_due(self, now: datetime) -> bool:
        """Tell whether the role should be removed.

        Args:
            now (datetime): The current (timezone-aware) time.

        Returns:
            bool: True when the expiration time is reached.
        """
        try:
            return datetime.fromisoformat(self.expires_at) <= now
        except ValueError:
            return True

    def to_dict(self) -> dict[str, Any]:
        """Serialize the expiration.

        Returns:
            dict[str, Any]: The dictionary representation.
        """
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RoleExpiration:
        """Deserialize an expiration.

        Args:
            data (dict[str, Any]): The serialized expiration.

        Returns:
            RoleExpiration: The expiration.
        """
        return cls(
            user_id=int(data.get("user_id", 0)),
            role_id=int(data.get("role_id", 0)),
            expires_at=str(data.get("expires_at", "")),
        )


@dataclass
class SelfRoleEvent:
    """A history entry for a self-role change.

    Attributes:
        ts_iso (str): ISO timestamp of the change.
        user_id (int): The member concerned.
        user_name (str): The member display name at the time.
        role_id (int): The role concerned.
        role_name (str): The role name at the time.
        action (SelfRoleAction): What happened.
    """

    ts_iso: str
    """ISO timestamp of the change."""
    user_id: int
    """The member concerned."""
    user_name: str
    """The member display name at the time."""
    role_id: int
    """The role concerned."""
    role_name: str
    """The role name at the time."""
    action: SelfRoleAction
    """What happened."""

    def to_dict(self) -> dict[str, Any]:
        """Serialize the event.

        Returns:
            dict[str, Any]: The dictionary representation.
        """
        data = asdict(self)
        data["action"] = self.action.value
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SelfRoleEvent:
        """Deserialize an event.

        Args:
            data (dict[str, Any]): The serialized event.

        Returns:
            SelfRoleEvent: The event.
        """
        try:
            action = SelfRoleAction(data.get("action", SelfRoleAction.ADD.value))
        except ValueError:
            action = SelfRoleAction.ADD
        return cls(
            ts_iso=str(data.get("ts_iso", "")),
            user_id=int(data.get("user_id", 0)),
            user_name=str(data.get("user_name", "")),
            role_id=int(data.get("role_id", 0)),
            role_name=str(data.get("role_name", "")),
            action=action,
        )
