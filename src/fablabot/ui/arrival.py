"""The arrival form: its public message, the form a newcomer fills in, and the review card the staff answers."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import TYPE_CHECKING, Any, override

from discord import ButtonStyle, Color, Embed, Interaction, SelectOption, TextStyle, ui

from fablabot.helpers.constants import ARRIVAL_CITIES, ARRIVAL_SCHOOLS, ARRIVAL_YEARS
from fablabot.helpers.utils import escape_md

if TYPE_CHECKING:
    from datetime import datetime

    from discord import Member

WELCOME_COG_NAME = "WelcomeManagement"
INSTITUTIONAL_DOMAIN = "@edu.devinci.fr"
EMAIL_MAX_LENGTH = 254
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_INACTIVE = "L'accueil n'est pas disponible pour le moment. Réessaie plus tard ou préviens le Bureau."


@dataclass(frozen=True)
class ArrivalAnswers:
    """What a newcomer answered in the arrival form.

    Attributes:
        email (str): The address they typed, trimmed.
        city (str): One of `ARRIVAL_CITIES`.
        school (str): One of `ARRIVAL_SCHOOLS`.
        year (str): One of `ARRIVAL_YEARS`.
    """

    email: str
    """The address they typed, trimmed."""
    city: str
    """One of `ARRIVAL_CITIES`."""
    school: str
    """One of `ARRIVAL_SCHOOLS`."""
    year: str
    """One of `ARRIVAL_YEARS`."""


def email_error(email: str) -> str | None:
    """Tell what is wrong with a typed address.

    Args:
        email (str): The address, trimmed.

    Returns:
        str | None: The answer to show the newcomer, or None when the address reads as one.
    """
    if len(email) > EMAIL_MAX_LENGTH or not _EMAIL_RE.match(email):
        return (
            f"« {escape_md(email[:100])} » n'est pas une adresse e-mail valide. "
            f"Réessaie avec ton adresse `~{INSTITUTIONAL_DOMAIN}`."
        )
    return None


def is_institutional(email: str) -> bool:
    """Tell whether an address belongs to the school's domain.

    Args:
        email (str): The address.

    Returns:
        bool: True for an `@edu.devinci.fr` address.
    """
    return email.casefold().endswith(INSTITUTIONAL_DOMAIN)


async def _cog(interaction: Interaction) -> Any | None:
    """Return the welcome cog, or answer that the flow is unavailable."""
    cog: Any = interaction.client.get_cog(WELCOME_COG_NAME)  # type: ignore[attr-defined]
    if cog is None:
        await interaction.response.send_message(_INACTIVE, ephemeral=True)
    return cog


# region ====== Public arrival message ======


def build_arrival_message(review_channel_id: int) -> tuple[Embed, ui.View]:
    """Build the read-only message newcomers see, with its button.

    Args:
        review_channel_id (int): The staff channel the filled forms go to.

    Returns:
        tuple[Embed, ui.View]: The embed and its persistent view.
    """
    embed = Embed(
        title="👋 Bienvenue au De Vinci FabLab !",
        description=(
            "Pour accéder au serveur, clique sur **Me présenter** et remplis le formulaire : "
            f"ton adresse `~{INSTITUTIONAL_DOMAIN}`, ta ville, ton école et ton année.\n\n"
            "Tes réponses ne sont visibles que par le Bureau, qui valide ton arrivée. "
            "Tu recevras alors le rôle Membre et l'accès au reste du serveur.\n\n"
            "Pense à envoyer ton règlement intérieur signé sur le formulaire !\n"
            "Tu es un ancien ? Choisis **Autres** comme année."
        ),
        color=Color.blurple(),
    )
    view = ui.View(timeout=None)
    view.add_item(ArrivalFormButton(review_channel_id))
    return embed, view


class ArrivalFormButton(ui.DynamicItem[ui.Button[ui.View]], template=r"fablabot:arrival:form:(?P<review>[0-9]+)"):
    """Persistent button that opens the arrival form; the review channel rides in its custom ID."""

    def __init__(self, review_channel_id: int) -> None:
        """Initialize the button.

        Args:
            review_channel_id (int): The staff channel the form goes to.
        """
        super().__init__(
            ui.Button(
                label="Me présenter",
                emoji="📝",
                style=ButtonStyle.primary,
                custom_id=f"fablabot:arrival:form:{review_channel_id}",
            ),
        )
        self.review_channel_id = review_channel_id

    @classmethod
    @override
    async def from_custom_id(cls, interaction: Interaction, item: ui.Item[Any], match: re.Match[str], /) -> ArrivalFormButton:
        """Rebuild the button from its custom ID.

        Args:
            interaction (Interaction): The interaction.
            item (ui.Item[Any]): The raw button.
            match (re.Match[str]): The template match.

        Returns:
            ArrivalFormButton: The rebuilt button.
        """
        return cls(int(match["review"]))

    @override
    async def callback(self, interaction: Interaction) -> None:
        """Hand the click to the cog.

        Args:
            interaction (Interaction): The interaction.
        """
        cog = await _cog(interaction)
        if cog is not None:
            await cog.open_form(interaction, self.review_channel_id)


def _choices(values: tuple[str, ...]) -> list[SelectOption]:
    """One option per value."""
    return [SelectOption(label=value, value=value) for value in values]


class ArrivalModal(ui.Modal, title="Me présenter"):
    """The form a newcomer fills in: an address and three lists."""

    def __init__(self, review_channel_id: int) -> None:
        """Initialize the form.

        Args:
            review_channel_id (int): The staff channel the answers go to.
        """
        super().__init__(timeout=900)
        self.review_channel_id = review_channel_id
        self.email: ui.TextInput[ArrivalModal] = ui.TextInput(
            placeholder=f"prenom.nom{INSTITUTIONAL_DOMAIN}", max_length=EMAIL_MAX_LENGTH, style=TextStyle.short
        )
        self.city: ui.Select[ArrivalModal] = ui.Select(placeholder="Ta ville", options=_choices(ARRIVAL_CITIES))
        self.school: ui.Select[ArrivalModal] = ui.Select(placeholder="Ton école", options=_choices(ARRIVAL_SCHOOLS))
        self.year: ui.Select[ArrivalModal] = ui.Select(placeholder="Ton année", options=_choices(ARRIVAL_YEARS))
        self.add_item(ui.Label(text="Adresse e-mail", component=self.email))
        self.add_item(ui.Label(text="Ville", component=self.city))
        self.add_item(ui.Label(text="École", component=self.school))
        self.add_item(ui.Label(text="Année", component=self.year))

    def answers(self) -> ArrivalAnswers:
        """Read the answers as typed and picked.

        Returns:
            ArrivalAnswers: The answers.
        """
        return ArrivalAnswers(
            email=self.email.value.strip(),
            city=self.city.values[0] if self.city.values else "",
            school=self.school.values[0] if self.school.values else "",
            year=self.year.values[0] if self.year.values else "",
        )

    @override
    async def on_submit(self, interaction: Interaction) -> None:
        """Hand the answers to the cog.

        Args:
            interaction (Interaction): The interaction.
        """
        cog = await _cog(interaction)
        if cog is not None:
            await cog.submit_form(interaction, self.review_channel_id, self.answers())


# endregion Public arrival message

# region ====== Review card ======


def build_review_card(member: Member, answers: ArrivalAnswers, now: datetime) -> tuple[Embed, ui.View]:
    """Build the card the staff sees for one filled form, with its two buttons.

    Args:
        member (Member): The newcomer.
        answers (ArrivalAnswers): Their answers.
        now (datetime): When the form was sent, timezone-aware.

    Returns:
        tuple[Embed, ui.View]: The card and its persistent view.
    """
    embed = Embed(title="📝 Nouvelle arrivée", color=Color.gold(), timestamp=now)
    embed.add_field(name="Membre", value=f"{member.mention}\n`{member.id}`", inline=False)
    mail = escape_md(answers.email)
    if not is_institutional(answers.email):
        mail += f"\n⚠️ Pas une adresse `{INSTITUTIONAL_DOMAIN}`"
    embed.add_field(name="Adresse e-mail", value=mail, inline=False)
    embed.add_field(name="Ville", value=answers.city)
    embed.add_field(name="École", value=answers.school)
    embed.add_field(name="Année", value=answers.year)
    embed.add_field(name="Compte Discord créé", value=f"<t:{int(member.created_at.timestamp())}:D>", inline=False)
    view = ui.View(timeout=None)
    view.add_item(ApproveButton(member.id, ARRIVAL_CITIES.index(answers.city)))
    view.add_item(RefuseButton(member.id))
    return embed, view


def decided_card(embed: Embed, text: str, *, approved: bool) -> Embed:
    """Mark a card as answered: its color and a closing field.

    Args:
        embed (Embed): The card as it stands.
        text (str): Who decided and how, for the closing field.
        approved (bool): Whether the newcomer was approved.

    Returns:
        Embed: The card to put back, without buttons.
    """
    embed.color = Color.green() if approved else Color.red()
    embed.add_field(name="Décision", value=text[:1024], inline=False)
    return embed


class ApproveButton(ui.DynamicItem[ui.Button[ui.View]], template=r"fablabot:arrival:ok:(?P<member>[0-9]+):(?P<city>[0-9]+)"):
    """Persistent button approving a newcomer; the member and the city ride in its custom ID."""

    def __init__(self, member_id: int, city_index: int) -> None:
        """Initialize the button.

        Args:
            member_id (int): The newcomer.
            city_index (int): Their city, as an index in `ARRIVAL_CITIES`.
        """
        super().__init__(
            ui.Button(
                label="Valider",
                emoji="✅",
                style=ButtonStyle.success,
                custom_id=f"fablabot:arrival:ok:{member_id}:{city_index}",
            ),
        )
        self.member_id = member_id
        self.city_index = city_index

    @classmethod
    @override
    async def from_custom_id(cls, interaction: Interaction, item: ui.Item[Any], match: re.Match[str], /) -> ApproveButton:
        """Rebuild the button from its custom ID.

        Args:
            interaction (Interaction): The interaction.
            item (ui.Item[Any]): The raw button.
            match (re.Match[str]): The template match.

        Returns:
            ApproveButton: The rebuilt button.
        """
        return cls(int(match["member"]), int(match["city"]))

    @override
    async def callback(self, interaction: Interaction) -> None:
        """Hand the click to the cog.

        Args:
            interaction (Interaction): The interaction.
        """
        cog = await _cog(interaction)
        if cog is not None:
            await cog.approve(interaction, self.member_id, self.city_index)


class RefuseButton(ui.DynamicItem[ui.Button[ui.View]], template=r"fablabot:arrival:no:(?P<member>[0-9]+)"):
    """Persistent button refusing a newcomer, after an optional reason."""

    def __init__(self, member_id: int) -> None:
        """Initialize the button.

        Args:
            member_id (int): The newcomer.
        """
        super().__init__(
            ui.Button(
                label="Refuser",
                emoji="✖️",
                style=ButtonStyle.danger,
                custom_id=f"fablabot:arrival:no:{member_id}",
            ),
        )
        self.member_id = member_id

    @classmethod
    @override
    async def from_custom_id(cls, interaction: Interaction, item: ui.Item[Any], match: re.Match[str], /) -> RefuseButton:
        """Rebuild the button from its custom ID.

        Args:
            interaction (Interaction): The interaction.
            item (ui.Item[Any]): The raw button.
            match (re.Match[str]): The template match.

        Returns:
            RefuseButton: The rebuilt button.
        """
        return cls(int(match["member"]))

    @override
    async def callback(self, interaction: Interaction) -> None:
        """Hand the click to the cog.

        Args:
            interaction (Interaction): The interaction.
        """
        cog = await _cog(interaction)
        if cog is not None:
            await cog.open_refusal(interaction, self.member_id)


class RefusalModal(ui.Modal, title="Refuser cette arrivée"):
    """The optional reason sent to the newcomer with a refusal."""

    reason: ui.TextInput[RefusalModal] = ui.TextInput(
        label="Motif (envoyé au membre, facultatif)",
        style=TextStyle.paragraph,
        required=False,
        max_length=500,
    )

    def __init__(self, member_id: int, card: Any) -> None:
        """Initialize the form.

        Args:
            member_id (int): The newcomer.
            card (Any): The review card message the refusal closes.
        """
        super().__init__(timeout=600)
        self.member_id = member_id
        self.card = card

    @override
    async def on_submit(self, interaction: Interaction) -> None:
        """Hand the refusal to the cog.

        Args:
            interaction (Interaction): The interaction.
        """
        cog = await _cog(interaction)
        if cog is not None:
            await cog.refuse(interaction, self.member_id, self.card, self.reason.value.strip())


# endregion Review card
