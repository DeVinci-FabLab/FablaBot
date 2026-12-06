"""Welcomes newcomers through a shared arrival channel and a review card only the staff sees."""

from __future__ import annotations

from datetime import datetime
import logging
import time
from typing import TYPE_CHECKING
from warnings import deprecated

from discord import Forbidden, HTTPException, Interaction, Member, TextChannel, app_commands
from discord.ext import commands
from discord.utils import get

from fablabot.guild_config import set_welcome_verify_enabled
from fablabot.helpers.access import AnyRole, access
from fablabot.helpers.constants import (
    ADMIN_ROLES,
    ARRIVAL_CITIES,
    ARRIVAL_SCHOOLS,
    ARRIVAL_YEARS,
    PARIS_TZ,
    WELCOME_REVIEW_ROLES,
    ErrorMessages,
    RoleNames,
    staff_default_permissions,
)
from fablabot.helpers.safe_discord_operations import safe_add_roles
from fablabot.helpers.utils import RefusalKind, ensure_command_context, escape_md, get_or_fetch_member, log_refusal, outranks
from fablabot.ui.arrival import (
    ApproveButton,
    ArrivalFormButton,
    ArrivalModal,
    RefusalModal,
    RefuseButton,
    build_arrival_message,
    build_review_card,
    decided_card,
    email_error,
)

if TYPE_CHECKING:
    from discord import Embed, Message, Role

    from fablabot.main import Fablabot
    from fablabot.ui.arrival import ArrivalAnswers

logger = logging.getLogger(__name__)

_ACCESS = AnyRole(ADMIN_ROLES)
FORM_COOLDOWN_SECONDS = 120.0
"""How long a newcomer waits between two sent forms."""
_ROLE_NOT_BELOW_REFUSED = (
    "L'un des rôles à donner est au même rang que votre rôle le plus haut, ou au-dessus : "
    "demandez à un membre dont le rôle le plus haut est au-dessus des rôles de membre."
)
_ALREADY_MEMBER = "Tu es déjà membre du serveur, tu n'as rien à remplir 🙂"
_REVIEW_GONE = "Le formulaire n'a pas pu être transmis au Bureau. Préviens un membre du Bureau directement."


class WelcomeManagement(commands.Cog):
    """Welcomes newcomers through a shared arrival channel and a review card only the staff sees.

    Commands:
        - /welcome setup: Publish the arrival message and choose where filled forms go.

    Components:
        - "Me présenter": Opens the arrival form (address, city, school, year).
        - "Valider" / "Refuser": Answer a newcomer from their card in the review channel.

    Attributes:
        welcome_group (app_commands.Group): Command group for welcome-related commands.
    """

    def __init__(self, bot: Fablabot) -> None:
        """Initialize the Welcome cog.

        Args:
            bot (Fablabot): The bot instance.
        """
        self.bot = bot
        self._last_form: dict[tuple[int, int], float] = {}
        logger.info("Welcome cog initialized")

    async def cog_load(self) -> None:
        """Register the persistent buttons of the arrival message and the review cards."""
        self.bot.add_dynamic_items(ArrivalFormButton, ApproveButton, RefuseButton)

    async def cog_unload(self) -> None:
        """Unregister the persistent buttons."""
        self.bot.remove_dynamic_items(ArrivalFormButton, ApproveButton, RefuseButton)

    # region ====== Welcome Slash Commands Group ======

    welcome_group = app_commands.Group(
        name="welcome",
        description="Gestion des messages de bienvenue et des fonctionnalités associées.",
        default_permissions=staff_default_permissions(),
    )

    @welcome_group.command(
        name="setup",
        extras=access(_ACCESS),
        description="Publie le message d'arrivée et choisit le salon où le Bureau reçoit les formulaires.",
    )
    @app_commands.describe(
        arrival_channel="Salon d'arrivée, en lecture seule, où les nouveaux trouvent le bouton",
        review_channel="Salon réservé au Bureau, où arrivent les formulaires remplis",
    )
    async def welcome_setup(
        self, interaction: Interaction, *, arrival_channel: TextChannel, review_channel: TextChannel
    ) -> None:
        """Publish the arrival message and turn the arrival flow on for the server.

        Args:
            interaction (Interaction): The Discord interaction context.
            arrival_channel (TextChannel): Where newcomers find the button.
            review_channel (TextChannel): Where the filled forms go; it must be hidden from everyone.
        """
        if not await ensure_command_context(
            logger,
            "welcome.setup",
            interaction,
            log_details={"arrival_channel_id": arrival_channel.id, "review_channel_id": review_channel.id},
            required_roles=ADMIN_ROLES,
        ):
            return
        guild = arrival_channel.guild
        error = setup_error(arrival_channel, review_channel)
        if error is not None:
            await interaction.response.send_message(error, ephemeral=True)
            return

        embed, view = build_arrival_message(review_channel.id)
        try:
            sent = await arrival_channel.send(embed=embed, view=view)
        except (Forbidden, HTTPException):
            logger.exception(f"Arrival message not sent guild_id={guild.id} channel_id={arrival_channel.id}")
            await interaction.response.send_message(
                f"Impossible de publier dans {arrival_channel.mention} (permissions du bot ?).", ephemeral=True
            )
            return

        set_welcome_verify_enabled(guild.id, enabled=True)
        logger.info(
            f"[welcome] arrival message published guild_id={guild.id} message_id={sent.id} "
            f"review_channel_id={review_channel.id} user_id={interaction.user.id}"
        )
        reply = f"Message d'arrivée publié : {sent.jump_url}\nLes formulaires arriveront dans {review_channel.mention}."
        if arrival_channel.permissions_for(guild.default_role).send_messages:
            reply += f"\n⚠️ Tout le monde peut écrire dans {arrival_channel.mention} : pense à le passer en lecture seule."
        await interaction.response.send_message(reply, ephemeral=True)

    # endregion Welcome Slash Commands Group

    # region ====== Arrival form ======

    async def open_form(self, interaction: Interaction, review_channel_id: int) -> None:
        """Open the arrival form for a newcomer who clicked the button.

        Args:
            interaction (Interaction): The click.
            review_channel_id (int): Where the form goes.
        """
        if not await self._served(interaction, "welcome.form"):
            return
        member = interaction.user
        if not isinstance(member, Member):
            return
        if any(role.name == RoleNames.MEMBER_VERIFIED for role in member.roles):
            await interaction.response.send_message(_ALREADY_MEMBER, ephemeral=True)
            return
        wait = self._form_wait(member)
        if wait > 0:
            await interaction.response.send_message(
                f"Ton formulaire a déjà été envoyé au Bureau. Tu pourras le renvoyer dans {int(wait) + 1} s.",
                ephemeral=True,
            )
            return
        await interaction.response.send_modal(ArrivalModal(review_channel_id))

    async def submit_form(self, interaction: Interaction, review_channel_id: int, answers: ArrivalAnswers) -> None:
        """Check the answers and send the card to the review channel.

        Args:
            interaction (Interaction): The form submission.
            review_channel_id (int): Where the card goes.
            answers (ArrivalAnswers): What the newcomer answered.
        """
        if not await self._served(interaction, "welcome.form"):
            return
        member = interaction.user
        guild = interaction.guild
        if not isinstance(member, Member) or guild is None:
            return
        if answers.city not in ARRIVAL_CITIES or answers.school not in ARRIVAL_SCHOOLS or answers.year not in ARRIVAL_YEARS:
            await interaction.response.send_message("Choisis une ville, une école et une année.", ephemeral=True)
            return
        error = email_error(answers.email)
        if error is not None:
            await interaction.response.send_message(error, ephemeral=True)
            return
        review = guild.get_channel(review_channel_id)
        if not isinstance(review, TextChannel):
            logger.error(f"[welcome] review channel missing guild_id={guild.id} channel_id={review_channel_id}")
            await interaction.response.send_message(_REVIEW_GONE, ephemeral=True)
            return

        embed, view = build_review_card(member, answers, datetime.now(PARIS_TZ))
        try:
            await review.send(embed=embed, view=view)
        except (Forbidden, HTTPException):
            logger.exception(f"[welcome] review card not sent guild_id={guild.id} channel_id={review.id}")
            await interaction.response.send_message(_REVIEW_GONE, ephemeral=True)
            return
        self._last_form[guild.id, member.id] = time.monotonic()
        logger.info(f"[welcome] arrival form sent guild_id={guild.id} user_id={member.id}")
        await interaction.response.send_message(
            "C'est envoyé ! Le Bureau va vérifier tes informations, tu recevras le rôle Membre dès que c'est validé.",
            ephemeral=True,
        )

    # endregion Arrival form

    # region ====== Review card ======

    async def approve(self, interaction: Interaction, member_id: int, city_index: int) -> None:
        """Approve a newcomer from their card: give `Membre <city>` and `Membre ✓`.

        Args:
            interaction (Interaction): The click on the card.
            member_id (int): The newcomer.
            city_index (int): Their city, as an index in `ARRIVAL_CITIES`.
        """
        reviewer = await self._reviewer(interaction, "welcome.approve")
        if reviewer is None or interaction.guild is None or interaction.message is None:
            return
        guild = interaction.guild
        card = interaction.message.embeds[0] if interaction.message.embeds else None
        if not 0 <= city_index < len(ARRIVAL_CITIES) or card is None:
            await interaction.response.send_message(ErrorMessages.INCONSISTENT_PUBLISHED_DATA, ephemeral=True)
            return
        member = await get_or_fetch_member(guild, member_id)
        if member is None:
            await self._close(interaction, card, f"🚪 A quitté le serveur (constaté par {reviewer.mention})", approved=False)
            return

        roles: list[Role] = []
        for role_name in (f"Membre {ARRIVAL_CITIES[city_index]}", RoleNames.MEMBER_VERIFIED):
            role = get(guild.roles, name=role_name)
            if role is None:
                await interaction.response.send_message(
                    ErrorMessages.ROLE_NOT_FOUND.format(role_name=role_name), ephemeral=True
                )
                return
            roles.append(role)
        if not all(outranks(reviewer, role) for role in roles):
            log_refusal(logger, "welcome.approve", interaction, RefusalKind.ROLE_NOT_BELOW)
            await interaction.response.send_message(_ROLE_NOT_BELOW_REFUSED, ephemeral=True)
            return

        success, error = await safe_add_roles(logger, member, *roles, reason="Validation du nouveau membre")
        if not success:
            await interaction.response.send_message(error or ErrorMessages.ROLE_ADD_FAILED, ephemeral=True)
            return
        logger.info(f"[welcome] newcomer approved guild_id={guild.id} member_id={member.id} user_id={reviewer.id}")
        await self._close(interaction, card, f"✅ Validé par {reviewer.mention}", approved=True)
        await _tell(member, f"✅ Ton arrivée sur le serveur **{escape_md(guild.name)}** a été validée. Bienvenue !")

    async def open_refusal(self, interaction: Interaction, member_id: int) -> None:
        """Ask the reviewer for an optional reason before refusing.

        Args:
            interaction (Interaction): The click on the card.
            member_id (int): The newcomer.
        """
        if await self._reviewer(interaction, "welcome.refuse") is None:
            return
        await interaction.response.send_modal(RefusalModal(member_id, interaction.message))

    async def refuse(self, interaction: Interaction, member_id: int, card_message: Message | None, reason: str) -> None:
        """Refuse a newcomer: close their card and tell them, with the reason if any.

        Args:
            interaction (Interaction): The refusal form submission.
            member_id (int): The newcomer.
            card_message (Message | None): The card being answered.
            reason (str): The reason, empty when none was given.
        """
        reviewer = await self._reviewer(interaction, "welcome.refuse")
        if reviewer is None or interaction.guild is None:
            return
        card = card_message.embeds[0] if card_message is not None and card_message.embeds else None
        if card is None:
            await interaction.response.send_message(ErrorMessages.INCONSISTENT_PUBLISHED_DATA, ephemeral=True)
            return
        guild = interaction.guild
        text = f"✖️ Refusé par {reviewer.mention}" + (f"\nMotif : {escape_md(reason)}" if reason else "")
        logger.info(f"[welcome] newcomer refused guild_id={guild.id} member_id={member_id} user_id={reviewer.id}")
        await self._close(interaction, card, text, approved=False)
        member = await get_or_fetch_member(guild, member_id)
        if member is not None:
            message = f"Ta demande d'accès au serveur **{escape_md(guild.name)}** n'a pas été validée."
            if reason:
                message += f"\nMotif : {escape_md(reason)}"
            message += "\nTu peux corriger et renvoyer le formulaire depuis le salon d'arrivée."
            await _tell(member, message)

    # endregion Review card

    # region ====== Helpers ======

    async def _served(self, interaction: Interaction, name: str) -> bool:
        """Refuse quietly on a server the bot does not serve."""
        if interaction.guild_id is not None and self.bot.guild_access.is_served(interaction.guild_id):
            return True
        log_refusal(logger, name, interaction, RefusalKind.SERVER_NOT_SERVED)
        await interaction.response.send_message(ErrorMessages.GUILD_NOT_ALLOWED, ephemeral=True)
        return False

    async def _reviewer(self, interaction: Interaction, name: str) -> Member | None:
        """Return the member answering a card, or refuse them when they hold none of the review roles."""
        if not await self._served(interaction, name):
            return None
        user = interaction.user
        if isinstance(user, Member) and any(role.name in WELCOME_REVIEW_ROLES for role in user.roles):
            return user
        log_refusal(logger, name, interaction, RefusalKind.MISSING_RIGHT)
        await interaction.response.send_message(
            ErrorMessages.ROLE_REQUIRED.format(roles=", ".join(sorted(WELCOME_REVIEW_ROLES))), ephemeral=True
        )
        return None

    def _form_wait(self, member: Member) -> float:
        """Seconds left before the member may send another form."""
        sent = self._last_form.get((member.guild.id, member.id))
        return 0.0 if sent is None else FORM_COOLDOWN_SECONDS - (time.monotonic() - sent)

    @staticmethod
    async def _close(interaction: Interaction, card: Embed, text: str, *, approved: bool) -> None:
        """Put the card back with the decision and without its buttons."""
        await interaction.response.edit_message(embed=decided_card(card, text, approved=approved), view=None)

    # endregion Helpers


def setup_error(arrival: TextChannel, review: TextChannel) -> str | None:
    """Tell what keeps the arrival flow from being set up in these channels.

    Args:
        arrival (TextChannel): Where newcomers find the button.
        review (TextChannel): Where the filled forms go.

    Returns:
        str | None: The refusal, or None when both channels fit.
    """
    if arrival.id == review.id:
        return "Le salon d'arrivée et le salon de validation doivent être différents."
    guild = review.guild
    if review.permissions_for(guild.default_role).view_channel:
        return (
            f"{review.mention} est visible par tout le monde : les adresses e-mail y seraient publiques. "
            "Réserve-le au Bureau, puis relance la commande."
        )
    for channel in (arrival, review):
        rights = channel.permissions_for(guild.me)
        if not (rights.view_channel and rights.send_messages and rights.embed_links):
            return f"Le bot doit pouvoir voir {channel.mention}, y écrire et y intégrer des liens."
    return None


async def _tell(member: Member, text: str) -> None:
    """Send a private message, accepting that the member may have closed them."""
    try:
        await member.send(text)
    except (Forbidden, HTTPException):
        logger.info(f"[welcome] private message not delivered member_id={member.id}")


@deprecated("Load the cog using `bot.add_cog()` instead.")
async def setup(bot: Fablabot) -> None:
    """Sets up the Welcome cog.

    Args:
        bot (Fablabot): The bot instance.
    """
    await bot.add_cog(WelcomeManagement(bot))
