"""User interface components for self-assignable roles (`/roles`)."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, override

from discord import ButtonStyle, Color, Embed, Interaction, Member, SelectOption, TextStyle, ui

from fablabot.helpers.constants import ADMIN_ROLES, SELF_ASSIGNABLE_ROLES, SELF_ROLE_REQUIRED_ROLE, ErrorMessages
from fablabot.helpers.utils import RIGHT_LOST_MESSAGE, RefusalKind, log_refusal, normalize_role_name
from fablabot.models.self_role import SelfRoleMessage, SelfRoleMode

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    import re

    from discord import Guild, Role, TextChannel

logger = logging.getLogger(__name__)

SELF_ROLE_COG_NAME = "SelfRoleManagement"
DEFAULT_TITLE = "Choisis tes rôles"
MAX_DURATION_DAYS = 365

_MODE_LABELS: dict[SelfRoleMode, str] = {
    SelfRoleMode.NORMAL: "Clique sur un bouton pour prendre le rôle, reclique pour le retirer.",
    SelfRoleMode.UNIQUE: "Un seul rôle à la fois : en choisir un nouveau retire le précédent.",
}


def role_emoji(role: Role) -> str | None:
    """Return the button emoji configured for an allowed role.

    Args:
        role (Role): The role.

    Returns:
        str | None: The emoji, if configured.
    """
    key = normalize_role_name(role.name)
    return next((e for name, e in SELF_ASSIGNABLE_ROLES.items() if normalize_role_name(name) == key), None)


def build_embed(guild: Guild, config: SelfRoleMessage) -> Embed:
    """Build the public embed of a self-role message.

    Args:
        guild (Guild): The guild the message lives in.
        config (SelfRoleMessage): The message configuration.

    Returns:
        Embed: The embed.
    """
    lines: list[str] = []
    for role_id in config.role_ids:
        role = guild.get_role(role_id)
        if role is None:
            lines.append("*rôle supprimé*")
            continue
        emoji = role_emoji(role)
        lines.append(f"{emoji} {role.mention}" if emoji else role.mention)
    body = "\n".join(lines) or "*(aucun rôle)*"
    description = f"{config.description}\n\n{body}" if config.description else body
    embed = Embed(title=config.title, description=description[:4096], color=Color.blurple())

    footer = [_MODE_LABELS[config.mode], f"Réservé aux membres ayant le rôle {SELF_ROLE_REQUIRED_ROLE}."]
    if config.duration_days:
        footer.append(f"Les rôles sont retirés automatiquement après {config.duration_days} jour(s).")
    embed.set_footer(text="\n".join(footer))
    return embed


def build_role_view(guild: Guild, config: SelfRoleMessage) -> ui.View:
    """Build the persistent button view of a self-role message.

    Args:
        guild (Guild): The guild the message lives in.
        config (SelfRoleMessage): The message configuration.

    Returns:
        ui.View: The view (no timeout, buttons handled through :class:`SelfRoleButton`).
    """
    view = ui.View(timeout=None)
    for role_id in config.role_ids:
        role = guild.get_role(role_id)
        if role is None:
            continue
        view.add_item(SelfRoleButton(role_id, label=role.name[:80], emoji=role_emoji(role)))
    return view


class SelfRoleButton(ui.DynamicItem[ui.Button[ui.View]], template=r"fablabot:selfrole:(?P<role_id>[0-9]+)"):
    """Persistent button toggling a role; keeps working after a bot restart."""

    def __init__(self, role_id: int, *, label: str | None = None, emoji: Any = None) -> None:
        """Initialize the button.

        Args:
            role_id (int): The role toggled by this button.
            label (str | None): The button label.
            emoji (Any): The button emoji.
        """
        super().__init__(
            ui.Button(
                label=label,
                emoji=emoji,
                style=ButtonStyle.secondary,
                custom_id=f"fablabot:selfrole:{role_id}",
            ),
        )
        self.role_id = role_id

    @classmethod
    @override
    async def from_custom_id(cls, interaction: Interaction, item: ui.Item[Any], match: re.Match[str], /) -> SelfRoleButton:
        """Rebuild the button from its custom id.

        Args:
            interaction (Interaction): The interaction.
            item (ui.Item[Any]): The raw button.
            match (re.Match[str]): The template match.

        Returns:
            SelfRoleButton: The rebuilt button.
        """
        if isinstance(item, ui.Button):
            return cls(int(match["role_id"]), label=item.label, emoji=item.emoji)
        return cls(int(match["role_id"]))

    @override
    async def callback(self, interaction: Interaction) -> None:
        """Delegate the click to the cog.

        Args:
            interaction (Interaction): The interaction.
        """
        cog: Any = interaction.client.get_cog(SELF_ROLE_COG_NAME)  # type: ignore[attr-defined]
        if cog is None:
            await interaction.response.send_message(ErrorMessages.SELF_ROLE_INACTIVE, ephemeral=True)
            return
        await cog.handle_button(interaction, self.role_id)


class SelfRoleTextModal(ui.Modal, title="Texte du message de rôles"):
    """Modal editing the title, description and duration of a self-role message."""

    def __init__(self, setup: SelfRoleSetupView) -> None:
        """Initialize the modal with the current draft values.

        Args:
            setup (SelfRoleSetupView): The setup view to update on submit.
        """
        super().__init__()
        self.setup = setup
        draft = setup.draft
        self.title_input: ui.TextInput = ui.TextInput(label="Titre", default=draft.title, max_length=256)
        self.description_input: ui.TextInput = ui.TextInput(
            label="Description (optionnelle)",
            default=draft.description or "",
            style=TextStyle.paragraph,
            required=False,
            max_length=2000,
        )
        self.duration_input: ui.TextInput = ui.TextInput(
            label="Durée des rôles en jours (vide = permanent)",
            default=str(draft.duration_days or ""),
            required=False,
            max_length=3,
        )
        self.add_item(self.title_input)
        self.add_item(self.description_input)
        self.add_item(self.duration_input)

    @override
    async def on_submit(self, interaction: Interaction) -> None:
        """Apply the values to the draft.

        Args:
            interaction (Interaction): The modal interaction.
        """
        raw_duration = self.duration_input.value.strip()
        duration: int | None = None
        if raw_duration:
            if not raw_duration.isdigit() or not 1 <= int(raw_duration) <= MAX_DURATION_DAYS:
                await interaction.response.send_message(
                    f"Durée invalide : entier entre 1 et {MAX_DURATION_DAYS} jours, ou vide pour permanent.",
                    ephemeral=True,
                )
                return
            duration = int(raw_duration)

        draft = self.setup.draft
        draft.title = self.title_input.value.strip() or DEFAULT_TITLE
        draft.description = self.description_input.value.strip() or None
        draft.duration_days = duration
        await interaction.response.edit_message(content=self.setup.render(), view=self.setup)


class SelfRoleSetupView(ui.View):
    """Guided, ephemeral setup of a self-role message (creation or edition)."""

    def __init__(  # noqa: PLR0913
        self,
        *,
        author: Member,
        channel: TextChannel,
        draft: SelfRoleMessage,
        candidates: list[Role],
        on_publish: Callable[[SelfRoleMessage], Awaitable[tuple[bool, str]]],
        editing: bool = False,
    ) -> None:
        """Initialize the setup view.

        Args:
            author (Member): The member running the setup (only they can use it).
            channel (TextChannel): The channel the message is (or will be) published in.
            draft (SelfRoleMessage): The configuration being edited.
            candidates (list[Role]): The roles that may be offered.
            on_publish (Callable[[SelfRoleMessage], Awaitable[tuple[bool, str]]]): Called on publish;
                returns (success, message to display).
            editing (bool): Whether an existing message is being edited.
        """
        super().__init__(timeout=900)
        self.author = author
        self.channel = channel
        self.draft = draft
        self.candidates = candidates
        self.on_publish = on_publish
        self.editing = editing

        self.role_select: ui.Select = ui.Select(
            placeholder="Rôles proposés…",
            min_values=1,
            max_values=len(candidates),
            options=[
                SelectOption(
                    label=role.name[:100],
                    value=str(role.id),
                    emoji=role_emoji(role),
                    default=role.id in draft.role_ids,
                )
                for role in candidates
            ],
            row=0,
        )
        self.role_select.callback = self._on_roles  # type: ignore[method-assign]
        self.add_item(self.role_select)

        self.mode_select: ui.Select = ui.Select(
            placeholder="Mode…",
            options=[
                SelectOption(
                    label="Normal : plusieurs rôles possibles",
                    value=SelfRoleMode.NORMAL.value,
                    default=draft.mode is SelfRoleMode.NORMAL,
                ),
                SelectOption(
                    label="Unique : un seul rôle à la fois",
                    value=SelfRoleMode.UNIQUE.value,
                    default=draft.mode is SelfRoleMode.UNIQUE,
                ),
            ],
            row=1,
        )
        self.mode_select.callback = self._on_mode  # type: ignore[method-assign]
        self.add_item(self.mode_select)
        self.publish_button.label = "Mettre à jour" if editing else "Publier"

    def render(self) -> str:
        """Render the setup summary.

        Returns:
            str: The summary shown above the components.
        """
        guild = self.channel.guild
        roles = [r.mention for rid in self.draft.role_ids if (r := guild.get_role(rid)) is not None]
        duration = f"{self.draft.duration_days} jour(s)" if self.draft.duration_days else "permanent"
        action = "Modification" if self.editing else "Création"
        return (
            f"**{action} d'un message de rôles dans {self.channel.mention}**\n"
            f"- Titre : {self.draft.title}\n"
            f"- Description : {self.draft.description or '*(aucune)*'}\n"
            f"- Rôles : {', '.join(roles) or '*(aucun, choisis-en dans le menu)*'}\n"
            f"- Mode : `{self.draft.mode.value}`\n"
            f"- Durée : {duration}\n"
            f"- Rôle requis : {SELF_ROLE_REQUIRED_ROLE}\n\n"
            "Utilise les menus ci-dessous, puis « Texte & durée » pour personnaliser le message."
        )

    @override
    async def interaction_check(self, interaction: Interaction) -> bool:
        """Only the author may drive the setup, and only while they still hold an admin role.

        Args:
            interaction (Interaction): The interaction.

        Returns:
            bool: True when the author, still an admin, is the one interacting.
        """
        if interaction.user.id != self.author.id:
            await interaction.response.send_message("Seul l'auteur de la commande peut utiliser ce menu.", ephemeral=True)
            return False
        user = interaction.user
        if not isinstance(user, Member) or not any(role.name in ADMIN_ROLES for role in user.roles):
            log_refusal(logger, "roles.setup", interaction, RefusalKind.RIGHT_LOST)
            await interaction.response.send_message(RIGHT_LOST_MESSAGE, ephemeral=True)
            return False
        return True

    async def _on_roles(self, interaction: Interaction) -> None:
        selected = {int(v) for v in self.role_select.values}
        self.draft.role_ids = [r.id for r in self.candidates if r.id in selected]
        for option in self.role_select.options:
            option.default = int(option.value) in selected
        await interaction.response.edit_message(content=self.render(), view=self)

    async def _on_mode(self, interaction: Interaction) -> None:
        self.draft.mode = SelfRoleMode(self.mode_select.values[0])
        for option in self.mode_select.options:
            option.default = option.value == self.draft.mode.value
        await interaction.response.edit_message(content=self.render(), view=self)

    @ui.button(label="Texte & durée", style=ButtonStyle.secondary, row=2)
    async def text_button(self, interaction: Interaction, _button: ui.Button) -> None:
        """Open the text modal.

        Args:
            interaction (Interaction): The interaction.
            _button (ui.Button): The button.
        """
        await interaction.response.send_modal(SelfRoleTextModal(self))

    @ui.button(label="Publier", style=ButtonStyle.success, row=2)
    async def publish_button(self, interaction: Interaction, _button: ui.Button) -> None:
        """Validate and publish the message.

        Args:
            interaction (Interaction): The interaction.
            _button (ui.Button): The button.
        """
        await interaction.response.defer()
        success, message = await self.on_publish(self.draft)
        if success:
            self.stop()
            await interaction.edit_original_response(content=message, view=None)
        else:
            await interaction.followup.send(message, ephemeral=True)

    @ui.button(label="Annuler", style=ButtonStyle.danger, row=2)
    async def cancel_button(self, interaction: Interaction, _button: ui.Button) -> None:
        """Cancel the setup.

        Args:
            interaction (Interaction): The interaction.
            _button (ui.Button): The button.
        """
        self.stop()
        await interaction.response.edit_message(content="Configuration annulée.", view=None)
