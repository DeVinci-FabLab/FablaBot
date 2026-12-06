"""The arrival flow: a newcomer fills in a form, the staff answers the card, and only an approval gives the member roles."""

from __future__ import annotations

from datetime import UTC, datetime
import logging
from typing import Any
from unittest.mock import AsyncMock, MagicMock

from conftest import fill_text_input, make_guild, make_interaction, make_member, make_role
from discord import Embed, Forbidden, Permissions, TextChannel
import pytest

from fablabot.cogs import welcome_management
from fablabot.cogs.welcome_management import WelcomeManagement, setup_error
from fablabot.helpers.constants import PARIS_TZ, RoleNames
from fablabot.helpers.utils import escape_md
from fablabot.ui.arrival import (
    ApproveButton,
    ArrivalAnswers,
    ArrivalFormButton,
    ArrivalModal,
    RefuseButton,
    build_arrival_message,
    build_review_card,
    email_error,
    is_institutional,
)

GUILD = 1234
REVIEW = 900
NEWCOMER = 7
EMAIL = "secret.person@edu.devinci.fr"
ANSWERS = ArrivalAnswers(EMAIL, "Nantes", "IIM", "Étranger")


@pytest.fixture
def world() -> dict[str, Any]:
    """Build a server with the member roles, a Bureau reviewer, a newcomer, a review channel and a served cog."""
    roles = {
        "verified": make_role(RoleNames.MEMBER_VERIFIED, role_id=1, position=2),
        "nantes": make_role("Membre Nantes", role_id=2, position=2),
        "paris": make_role("Membre Paris", role_id=3, position=2),
        "bureau": make_role(RoleNames.BUREAU, role_id=4, position=10),
        "low": make_role(RoleNames.BUREAU, role_id=5, position=1),
    }
    newcomer = make_member(NEWCOMER)
    newcomer.created_at = datetime(2024, 1, 2, tzinfo=UTC)
    newcomer.send = AsyncMock()
    reviewer = make_member(50, roles["bureau"])
    review = MagicMock(spec=TextChannel)
    review.id = REVIEW
    review.send = AsyncMock()
    guild = make_guild(GUILD, list(roles.values()), [newcomer, reviewer], channel=review)
    guild.owner_id = 1
    guild.name = "FabLab"
    for member in (newcomer, reviewer):
        member.guild = guild
    bot = MagicMock()
    bot.guild_access.is_served = MagicMock(return_value=True)
    return {"roles": roles, "guild": guild, "newcomer": newcomer, "reviewer": reviewer, "review": review, "bot": bot}


def _cog(world: dict[str, Any]) -> WelcomeManagement:
    return WelcomeManagement(world["bot"])


def _interaction(world: dict[str, Any], user: Any, *, card: bool = False) -> MagicMock:
    """Build an interaction by ``user``, on the review card when ``card``."""
    interaction = make_interaction(guild_id=GUILD)
    interaction.guild = world["guild"]
    interaction.user = user
    if card:
        embed, _view = build_review_card(world["newcomer"], ANSWERS, datetime.now(PARIS_TZ))
        interaction.message = MagicMock(embeds=[embed])
    return interaction


def _reply(interaction: MagicMock) -> str:
    """Return the private answer an interaction got."""
    return interaction.response.send_message.call_args.args[0]


def _closed_card(interaction: MagicMock) -> Embed:
    """Return the card the interaction put back, checking its buttons are gone."""
    kwargs = interaction.response.edit_message.call_args.kwargs
    assert kwargs["view"] is None
    return kwargs["embed"]


# region ====== Form ======


@pytest.mark.parametrize(
    ("email", "valid"),
    [(EMAIL, True), ("prenom@gmail.com", True), ("not-an-address", False), ("a@b", False), ("x" * 250 + "@a.fr", False)],
)
def test_an_address_is_checked_before_it_is_sent(email: str, *, valid: bool) -> None:
    """A malformed or overlong address is refused with a reason; any well-formed one goes on."""
    assert (email_error(email) is None) is valid


def test_only_the_school_domain_counts_as_institutional() -> None:
    """The card flags an address outside `@edu.devinci.fr`, whatever its case."""
    assert is_institutional("A.B@EDU.DEVINCI.FR")
    assert not is_institutional("a.b@devinci.fr")


def test_the_form_reads_the_address_and_the_three_lists() -> None:
    """The form trims the address and reads one value per list."""
    modal = ArrivalModal(REVIEW)
    fill_text_input(modal.email, f"  {EMAIL} ")
    modal.city._values = ["Nantes"]
    modal.school._values = ["IIM"]
    modal.year._values = ["Étranger"]
    assert modal.answers() == ANSWERS


def test_the_arrival_button_carries_the_review_channel() -> None:
    """The public message's button rebuilds after a restart with the channel the forms go to."""
    _embed, view = build_arrival_message(REVIEW)
    [button] = view.children
    assert isinstance(button, ArrivalFormButton)
    assert button.item.custom_id == f"fablabot:arrival:form:{REVIEW}"


async def test_a_click_opens_the_form(world: dict[str, Any]) -> None:
    """A newcomer gets the form, bound to the review channel."""
    interaction = _interaction(world, world["newcomer"])
    await _cog(world).open_form(interaction, REVIEW)
    modal = interaction.response.send_modal.call_args.args[0]
    assert isinstance(modal, ArrivalModal)
    assert modal.review_channel_id == REVIEW


async def test_a_member_already_verified_has_nothing_to_fill(world: dict[str, Any]) -> None:
    """A member with Membre ✓ is told so and gets no form."""
    member = make_member(8, world["roles"]["verified"])
    member.guild = world["guild"]
    interaction = _interaction(world, member)
    await _cog(world).open_form(interaction, REVIEW)
    interaction.response.send_modal.assert_not_awaited()
    assert "déjà membre" in _reply(interaction)


async def test_a_server_not_served_opens_no_form(world: dict[str, Any]) -> None:
    """The allow-list applies to the arrival button as it does to commands."""
    world["bot"].guild_access.is_served.return_value = False
    interaction = _interaction(world, world["newcomer"])
    await _cog(world).open_form(interaction, REVIEW)
    interaction.response.send_modal.assert_not_awaited()


async def test_a_sent_form_reaches_the_review_channel_and_logs_ids_only(
    world: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    """The card holds the answers and both buttons; the newcomer is told privately; no log line holds the address."""
    interaction = _interaction(world, world["newcomer"])
    with caplog.at_level(logging.DEBUG):
        await _cog(world).submit_form(interaction, REVIEW, ANSWERS)

    sent = world["review"].send.call_args.kwargs
    values = {field.name: field.value for field in sent["embed"].fields}
    assert values["Adresse e-mail"] == escape_md(EMAIL)
    assert (values["Ville"], values["École"], values["Année"]) == ("Nantes", "IIM", "Étranger")
    assert [item.custom_id for item in sent["view"].children] == [
        f"fablabot:arrival:ok:{NEWCOMER}:1",
        f"fablabot:arrival:no:{NEWCOMER}",
    ]
    assert interaction.response.send_message.call_args.kwargs["ephemeral"] is True
    assert "envoyé" in _reply(interaction)
    assert EMAIL not in caplog.text


async def test_a_second_form_waits_for_the_cooldown(world: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """Right after a form, the button answers with the wait instead of a new form."""
    monkeypatch.setattr(welcome_management.time, "monotonic", lambda: 1000.0)
    cog = _cog(world)
    await cog.submit_form(_interaction(world, world["newcomer"]), REVIEW, ANSWERS)
    again = _interaction(world, world["newcomer"])
    await cog.open_form(again, REVIEW)
    again.response.send_modal.assert_not_awaited()
    assert "déjà été envoyé" in _reply(again)


async def test_an_invalid_address_or_a_missing_choice_sends_nothing(world: dict[str, Any]) -> None:
    """Nothing reaches the staff until the answers are complete and the address reads as one."""
    for answers in (ArrivalAnswers("nope", "Paris", "ESILV", "1"), ArrivalAnswers(EMAIL, "", "ESILV", "1")):
        await _cog(world).submit_form(_interaction(world, world["newcomer"]), REVIEW, answers)
    world["review"].send.assert_not_awaited()


async def test_a_vanished_review_channel_is_told_to_the_newcomer(world: dict[str, Any]) -> None:
    """When the review channel is gone, the newcomer is asked to reach the Bureau directly."""
    world["guild"].get_channel.return_value = None
    interaction = _interaction(world, world["newcomer"])
    await _cog(world).submit_form(interaction, REVIEW, ANSWERS)
    assert "Bureau" in _reply(interaction)


# endregion Form

# region ====== Review ======


async def test_approving_gives_the_city_and_membre_verified_and_closes_the_card(world: dict[str, Any]) -> None:
    """The newcomer gets `Membre <city>` and `Membre ✓`, the card names the reviewer, and the newcomer is told."""
    interaction = _interaction(world, world["reviewer"], card=True)
    await _cog(world).approve(interaction, NEWCOMER, 1)

    world["newcomer"].add_roles.assert_awaited_once()
    assert world["newcomer"].add_roles.call_args.args == (world["roles"]["nantes"], world["roles"]["verified"])
    assert "Validé par <@50>" in str(_closed_card(interaction).fields[-1].value)
    assert "validée" in world["newcomer"].send.call_args.args[0]


async def test_a_member_without_a_review_role_cannot_approve(world: dict[str, Any]) -> None:
    """Only the admin roles and Bureau answer a card."""
    stranger = make_member(60, world["roles"]["verified"])
    stranger.guild = world["guild"]
    interaction = _interaction(world, stranger, card=True)
    await _cog(world).approve(interaction, NEWCOMER, 1)
    world["newcomer"].add_roles.assert_not_awaited()
    assert RoleNames.BUREAU in _reply(interaction)


async def test_a_reviewer_not_above_the_member_roles_cannot_approve(world: dict[str, Any]) -> None:
    """As for /user add_role, the reviewer's highest role must sit above the roles given."""
    low = make_member(61, world["roles"]["low"])
    low.guild = world["guild"]
    interaction = _interaction(world, low, card=True)
    await _cog(world).approve(interaction, NEWCOMER, 1)
    world["newcomer"].add_roles.assert_not_awaited()
    interaction.response.edit_message.assert_not_awaited()


async def test_a_newcomer_who_left_closes_the_card_without_roles(
    world: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """When the newcomer is gone, the card says so and loses its buttons."""
    monkeypatch.setattr(welcome_management, "get_or_fetch_member", AsyncMock(return_value=None))
    interaction = _interaction(world, world["reviewer"], card=True)
    await _cog(world).approve(interaction, NEWCOMER, 1)
    assert "quitté" in str(_closed_card(interaction).fields[-1].value)


async def test_a_missing_city_role_is_named_and_gives_nothing(world: dict[str, Any]) -> None:
    """Approving a city whose role does not exist names it and leaves the card open."""
    world["guild"].roles = [r for r in world["guild"].roles if r.name != "Membre Nantes"]
    interaction = _interaction(world, world["reviewer"], card=True)
    await _cog(world).approve(interaction, NEWCOMER, 1)
    world["newcomer"].add_roles.assert_not_awaited()
    assert "Membre Nantes" in _reply(interaction)


async def test_refusing_closes_the_card_and_tells_the_reason(world: dict[str, Any]) -> None:
    """The refusal form closes the card with the reason, gives no role, and sends the reason to the newcomer."""
    cog = _cog(world)
    click = _interaction(world, world["reviewer"], card=True)
    await cog.open_refusal(click, NEWCOMER)
    modal = click.response.send_modal.call_args.args[0]

    submit = _interaction(world, world["reviewer"])
    await cog.refuse(submit, NEWCOMER, modal.card, "Adresse illisible")

    assert "Refusé par <@50>" in str(_closed_card(submit).fields[-1].value)
    assert "Adresse illisible" in world["newcomer"].send.call_args.args[0]
    world["newcomer"].add_roles.assert_not_awaited()


async def test_a_closed_private_inbox_does_not_stop_the_approval(world: dict[str, Any]) -> None:
    """A newcomer who refuses private messages is approved all the same."""
    world["newcomer"].send.side_effect = Forbidden(MagicMock(status=403), "closed")
    interaction = _interaction(world, world["reviewer"], card=True)
    await _cog(world).approve(interaction, NEWCOMER, 1)
    world["newcomer"].add_roles.assert_awaited_once()


def test_the_review_buttons_rebuild_with_the_member_and_the_city() -> None:
    """The card's buttons keep their member and city after a restart."""
    assert ApproveButton(NEWCOMER, 2).item.custom_id == f"fablabot:arrival:ok:{NEWCOMER}:2"
    assert RefuseButton(NEWCOMER).item.custom_id == f"fablabot:arrival:no:{NEWCOMER}"


# endregion Review

# region ====== Setup ======


def _channel(channel_id: int, guild: Any, *, public: bool, bot_can_post: bool = True) -> MagicMock:
    """Build a channel of ``guild`` everyone can or cannot see, where the bot can or cannot post."""
    channel = MagicMock(spec=TextChannel)
    channel.id = channel_id
    channel.mention = f"<#{channel_id}>"
    channel.guild = guild

    def rights(target: Any) -> Permissions:
        if target is guild.me:
            return Permissions(view_channel=True, send_messages=True, embed_links=True) if bot_can_post else Permissions.none()
        return Permissions(view_channel=public)

    channel.permissions_for = rights
    return channel


def test_a_review_channel_everyone_can_see_is_refused() -> None:
    """The addresses would be public, so setup refuses before posting anything."""
    guild = MagicMock()
    error = setup_error(_channel(1, guild, public=True), _channel(2, guild, public=True))
    assert error is not None
    assert "visible par tout le monde" in error


def test_the_same_channel_twice_is_refused() -> None:
    """The arrival and review channels must differ."""
    channel = _channel(1, MagicMock(), public=False)
    assert setup_error(channel, channel) is not None


def test_a_channel_the_bot_cannot_post_in_is_refused() -> None:
    """The bot must see, post and embed in both channels."""
    guild = MagicMock()
    review = _channel(2, guild, public=False)
    arrival = _channel(1, guild, public=True, bot_can_post=False)
    error = setup_error(arrival, review)
    assert error is not None
    assert "Le bot doit pouvoir" in error


def test_a_hidden_review_channel_and_a_public_arrival_channel_fit() -> None:
    """A review channel only the staff sees and an arrival channel everyone sees pass."""
    guild = MagicMock()
    review = _channel(2, guild, public=False)
    arrival = _channel(1, guild, public=True)
    assert setup_error(arrival, review) is None


# endregion Setup
