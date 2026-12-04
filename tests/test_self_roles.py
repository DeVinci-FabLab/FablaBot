"""`/roles`: role messages are stored per server, buttons give and take allowed roles, and changes are kept by ID only."""

from __future__ import annotations

from datetime import datetime, timedelta
import logging
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock

from discord import Permissions
import pytest

from fablabot import db
from fablabot.cogs import self_role_management
from fablabot.cogs.self_role_management import SelfRoleManagement, allowed_roles, csv_safe, validate
from fablabot.helpers.constants import PARIS_TZ, SELF_ASSIGNABLE_ROLES, SELF_ROLE_REQUIRED_ROLE, RoleNames
from fablabot.helpers.retention import apply_retention
from fablabot.models.self_role import SelfRoleAction, SelfRoleMessage, SelfRoleMode
from fablabot.services import self_roles
from fablabot.ui.self_role import SelfRoleButton, build_role_view
from tests.conftest import make_guild, make_interaction, make_member, make_role

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

GUILD = 1234
OTHER_GUILD = 5678
MESSAGE = 555
NAME = "kevin_secret_name"


@pytest.fixture(autouse=True)
def _database() -> Iterator[None]:
    """Open a fresh database at the latest schema."""
    db.open_database()
    yield
    db.close_database()


def _role(name: str, role_id: int, *, position: int = 5, permissions: Permissions | None = None) -> MagicMock:
    """Build a stub role the bot can hand out, with the given permissions."""
    role = make_role(name, role_id=role_id, position=position)
    role.mention = f"<@&{role_id}>"
    role.managed = False
    role.permissions = permissions or Permissions.none()
    role.is_default = MagicMock(return_value=False)
    role.is_assignable = MagicMock(return_value=True)
    return role


@pytest.fixture
def world() -> dict[str, Any]:
    """Build a server with the allowed roles, `Membre ✓`, an admin role, and a cog whose server is served."""
    roles = {
        "myfab": _role("Agent Myfab", 1),
        "num": _role("Pole numerique", 2),
        "event": _role(RoleNames.EVENTS_POLE, 3),
        "member": _role(SELF_ROLE_REQUIRED_ROLE, 4, position=1),
        "admin": _role(RoleNames.ADMIN, 9, position=50),
        "mod": _role(RoleNames.COMMUNICATION_POLE, 6, permissions=Permissions(manage_messages=True)),
    }
    guild = make_guild(GUILD, list(roles.values()), [])
    guild.me.guild_permissions = Permissions(manage_roles=True)
    guild.owner_id = 1
    bot = MagicMock()
    bot.guild_access.is_served = MagicMock(return_value=True)
    return {"roles": roles, "guild": guild, "bot": bot, "cog": SelfRoleManagement(bot)}


def _click_interaction(guild: Any, member: Any) -> MagicMock:
    """Build the interaction of a click on the stored message."""
    interaction = make_interaction(guild_id=guild.id)
    interaction.guild = guild
    interaction.user = member
    interaction.message = MagicMock(id=MESSAGE)
    return interaction


def _reply(interaction: MagicMock) -> str:
    """Return the private answer the click got."""
    call = interaction.followup.send.call_args or interaction.response.send_message.call_args
    return call.args[0]


# region ====== Storage ======


def test_a_message_reads_back_whole_with_its_roles_in_order() -> None:
    """Every field and the role order come back as saved, and editing replaces the roles."""
    config = SelfRoleMessage(MESSAGE, 42, "Titre", "Texte", SelfRoleMode.UNIQUE, [3, 1, 2], 30)
    self_roles.save_message(GUILD, config)
    assert self_roles.get_message(GUILD, MESSAGE) == config

    config.role_ids = [2]
    config.mode = SelfRoleMode.NORMAL
    self_roles.save_message(GUILD, config)
    assert self_roles.get_message(GUILD, MESSAGE) == config
    assert self_roles.list_messages(GUILD) == [config]


def test_a_server_reads_and_forgets_its_own_messages_only() -> None:
    """Another server neither reads nor forgets a message it does not own."""
    self_roles.save_message(GUILD, SelfRoleMessage(MESSAGE, 42, "Titre", role_ids=[1]))
    assert self_roles.get_message(OTHER_GUILD, MESSAGE) is None
    assert not self_roles.forget_message(OTHER_GUILD, MESSAGE)
    assert self_roles.forget_message(GUILD, MESSAGE)
    assert self_roles.list_messages(GUILD) == []


def test_a_deleted_role_leaves_every_message_and_its_expiries() -> None:
    """The role goes from the messages that offered it, and nobody waits to lose it any more."""
    self_roles.save_message(GUILD, SelfRoleMessage(MESSAGE, 42, "Titre", role_ids=[1, 2]))
    self_roles.set_expiry(GUILD, 7, 2, datetime.now(PARIS_TZ) - timedelta(days=1))

    assert self_roles.forget_role(GUILD, 2) == [MESSAGE]
    message = self_roles.get_message(GUILD, MESSAGE)
    assert message is not None
    assert message.role_ids == [1]
    assert self_roles.take_due_expiries(datetime.now(PARIS_TZ)) == []


def test_only_due_expiries_are_taken_and_only_once() -> None:
    """An end in the past is returned and forgotten; an end to come stays."""
    now = datetime.now(PARIS_TZ)
    self_roles.set_expiry(GUILD, 7, 1, now - timedelta(minutes=1))
    self_roles.set_expiry(GUILD, 7, 2, now + timedelta(days=1))

    due = self_roles.take_due_expiries(now)
    assert [(e.member_id, e.role_id) for e in due] == [(7, 1)]
    assert self_roles.take_due_expiries(now) == []
    assert [e.role_id for e in self_roles.take_due_expiries(now + timedelta(days=2))] == [2]


def test_the_history_is_filtered_limited_and_deleted_after_three_years(tmp_path: Path) -> None:
    """The newest changes come last, a member filter applies, and the retention deletes what is past 3 years."""
    now = datetime.now(PARIS_TZ)
    self_roles.record_event(GUILD, 7, 1, SelfRoleAction.ADD, now - timedelta(days=4 * 365))
    self_roles.record_event(GUILD, 7, 1, SelfRoleAction.REMOVE, now - timedelta(days=1))
    self_roles.record_event(GUILD, 8, 2, SelfRoleAction.ADD, now)

    assert [e.action for e in self_roles.events(GUILD, user_id=7)] == [SelfRoleAction.ADD, SelfRoleAction.REMOVE]
    assert [e.user_id for e in self_roles.events(GUILD, limit=2)] == [7, 8]

    report = apply_retention(now, log_dir=tmp_path / "logs", backups=tmp_path / "backups")
    assert report.role_changes == 1
    assert len(self_roles.events(GUILD)) == 2


# endregion Storage

# region ====== Rules ======


def test_every_offered_role_is_a_named_role() -> None:
    """The list of roles a member may take names roles the bot knows, among them the agreed ones."""
    names = {value for key, value in vars(RoleNames).items() if key.isupper()}
    assert set(SELF_ASSIGNABLE_ROLES) <= names
    assert RoleNames.AGENTS_MYFAB in SELF_ASSIGNABLE_ROLES
    assert SELF_ROLE_REQUIRED_ROLE == RoleNames.MEMBER_VERIFIED


def test_allowed_roles_match_without_case_or_accents(world: dict[str, Any]) -> None:
    """`Agent Myfab` and `Pole numerique` match the agreed names; a role outside the list is never offered."""
    names = [role.name for role in allowed_roles(world["guild"])]
    assert names == ["Agent Myfab", "Pole numerique", RoleNames.EVENTS_POLE, RoleNames.COMMUNICATION_POLE]


@pytest.mark.parametrize(
    ("role_ids", "expected"),
    [
        ([], "au moins un rôle"),
        ([9], "ne fait pas partie"),
        ([6], "modération/administration"),
    ],
)
def test_a_message_refuses_no_role_an_unlisted_role_and_a_moderation_role(
    world: dict[str, Any], role_ids: list[int], expected: str
) -> None:
    """Publishing needs a role, from the list, that grants no moderation or administration permission."""
    admin = make_member(100, world["roles"]["admin"])
    error = validate(world["guild"], admin, SelfRoleMessage(0, 42, "T", role_ids=role_ids))
    assert error is not None
    assert expected in error


def test_a_message_refuses_a_role_not_below_the_author(world: dict[str, Any]) -> None:
    """An author whose highest role is not above the role cannot offer it."""
    author = make_member(100, world["roles"]["member"])
    error = validate(world["guild"], author, SelfRoleMessage(0, 42, "T", role_ids=[1]))
    assert error is not None
    assert "plus haut" in error


def test_a_message_refuses_a_role_above_the_bot(world: dict[str, Any]) -> None:
    """The bot cannot hand out a role above its own."""
    world["roles"]["event"].is_assignable.return_value = False
    admin = make_member(100, world["roles"]["admin"])
    error = validate(world["guild"], admin, SelfRoleMessage(0, 42, "T", role_ids=[3]))
    assert error is not None
    assert "au-dessus du rôle du bot" in error


@pytest.mark.parametrize(
    ("cell", "expected"), [("=HYPERLINK(1)", "'=HYPERLINK(1)"), ("-1", "'-1"), ("Pôle Event", "Pôle Event")]
)
def test_the_export_neutralises_spreadsheet_formulas(cell: str, expected: str) -> None:
    """A cell a spreadsheet would read as a formula starts with a quote."""
    assert csv_safe(cell) == expected


def test_each_button_carries_its_role_and_survives_a_restart(world: dict[str, Any]) -> None:
    """The message gets one button per existing role, each with a custom ID the bot rebuilds after a restart."""
    view = build_role_view(world["guild"], SelfRoleMessage(MESSAGE, 42, "T", role_ids=[1, 2, 99]))
    assert [item.item.custom_id for item in view.children if isinstance(item, SelfRoleButton)] == [
        "fablabot:selfrole:1",
        "fablabot:selfrole:2",
    ]


# endregion Rules

# region ====== Clicks ======


@pytest.fixture
def stored() -> SelfRoleMessage:
    """Store a message offering the first three roles, in unique mode, for 30 days."""
    config = SelfRoleMessage(MESSAGE, 42, "T", None, SelfRoleMode.UNIQUE, [1, 2, 3], 30)
    self_roles.save_message(GUILD, config)
    return config


@pytest.mark.usefixtures("stored")
async def test_a_member_without_membre_verified_gets_nothing(world: dict[str, Any]) -> None:
    """The click is refused and no role is given."""
    member = make_member(7)
    interaction = _click_interaction(world["guild"], member)
    await world["cog"].handle_button(interaction, 1)
    member.add_roles.assert_not_awaited()
    assert SELF_ROLE_REQUIRED_ROLE in _reply(interaction)


@pytest.mark.usefixtures("stored")
async def test_a_click_on_a_server_not_served_changes_nothing(world: dict[str, Any]) -> None:
    """The allow-list applies to the buttons as it does to commands."""
    world["bot"].guild_access.is_served.return_value = False
    member = make_member(7, world["roles"]["member"])
    interaction = _click_interaction(world["guild"], member)
    await world["cog"].handle_button(interaction, 1)
    member.add_roles.assert_not_awaited()


@pytest.mark.usefixtures("stored")
async def test_a_click_gives_the_role_until_its_end_and_logs_ids_only(
    world: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    """The role is given, its end is recorded, the history keeps IDs and no log line names the member."""
    member = make_member(7, world["roles"]["member"])
    member.name = NAME
    interaction = _click_interaction(world["guild"], member)
    with caplog.at_level(logging.DEBUG):
        await world["cog"].handle_button(interaction, 1)

    member.add_roles.assert_awaited_once()
    assert "ajouté jusqu'au" in _reply(interaction)
    assert [(e.user_id, e.role_id, e.action) for e in self_roles.events(GUILD)] == [(7, 1, SelfRoleAction.ADD)]
    due = self_roles.take_due_expiries(datetime.now(PARIS_TZ) + timedelta(days=31))
    assert [(e.member_id, e.role_id) for e in due] == [(7, 1)]
    assert NAME not in caplog.text
    sent = world["guild"].get_channel.return_value.send.call_args
    assert sent.kwargs["allowed_mentions"].users is False


@pytest.mark.usefixtures("stored")
async def test_unique_mode_takes_the_other_role_back(world: dict[str, Any]) -> None:
    """Picking a role in unique mode removes the other role of the message the member held."""
    member = make_member(7, world["roles"]["member"], world["roles"]["myfab"])
    interaction = _click_interaction(world["guild"], member)
    await world["cog"].handle_button(interaction, 3)

    member.remove_roles.assert_awaited_once()
    assert member.remove_roles.call_args.args == (world["roles"]["myfab"],)
    assert [e.action for e in self_roles.events(GUILD)] == [SelfRoleAction.REPLACE, SelfRoleAction.ADD]


@pytest.mark.usefixtures("stored")
async def test_a_second_click_drops_the_role_and_its_end(world: dict[str, Any]) -> None:
    """A member holding the role drops it, and nothing waits to take it back."""
    member = make_member(7, world["roles"]["member"], world["roles"]["num"])
    self_roles.set_expiry(GUILD, 7, 2, datetime.now(PARIS_TZ) + timedelta(days=1))
    interaction = _click_interaction(world["guild"], member)
    await world["cog"].handle_button(interaction, 2)

    member.remove_roles.assert_awaited_once()
    assert "retiré" in _reply(interaction)
    assert self_roles.take_due_expiries(datetime.now(PARIS_TZ) + timedelta(days=2)) == []


@pytest.mark.usefixtures("stored")
async def test_clicks_too_close_together_are_refused(world: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """A member clicks once every few seconds at most."""
    monkeypatch.setattr(self_role_management.time, "monotonic", lambda: 1000.0)
    member = make_member(7, world["roles"]["member"])
    await world["cog"].handle_button(_click_interaction(world["guild"], member), 1)
    second = _click_interaction(world["guild"], member)
    await world["cog"].handle_button(second, 2)

    assert member.add_roles.await_count == 1
    assert "Doucement" in _reply(second)


async def test_a_role_that_gained_a_moderation_permission_is_refused_at_the_click(world: dict[str, Any]) -> None:
    """A role checked when the message was published is checked again at each click."""
    self_roles.save_message(GUILD, SelfRoleMessage(MESSAGE, 42, "T", role_ids=[1]))
    world["roles"]["myfab"].permissions = Permissions(kick_members=True)
    member = make_member(7, world["roles"]["member"])
    interaction = _click_interaction(world["guild"], member)
    await world["cog"].handle_button(interaction, 1)
    member.add_roles.assert_not_awaited()


async def test_the_expiry_loop_takes_the_role_back(world: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """A role whose end is past is taken back and the change is recorded as expired."""
    member = make_member(7, world["roles"]["member"], world["roles"]["num"])
    world["guild"].members.append(member)
    world["bot"].get_guild = MagicMock(return_value=world["guild"])
    monkeypatch.setattr(self_role_management, "get_or_fetch_member", AsyncMock(return_value=member))
    self_roles.set_expiry(GUILD, 7, 2, datetime.now(PARIS_TZ) - timedelta(minutes=1))

    await world["cog"]._expiration_loop.coro(world["cog"])

    member.remove_roles.assert_awaited_once()
    assert [e.action for e in self_roles.events(GUILD)] == [SelfRoleAction.EXPIRE]


# endregion Clicks
