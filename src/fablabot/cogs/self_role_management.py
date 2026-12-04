"""Self-assignable roles: members pick their roles by clicking buttons on a bot message (`/roles`)."""

from __future__ import annotations

import asyncio
import contextlib
import csv
from datetime import datetime, timedelta
import io
import logging
from pathlib import Path
import re
import time
from typing import Any
from warnings import deprecated

from discord import (
    AllowedMentions,
    File,
    Forbidden,
    Guild,
    HTTPException,
    Interaction,
    Member,
    Message,
    NotFound,
    Permissions,
    RawBulkMessageDeleteEvent,
    RawMessageDeleteEvent,
    Role,
    TextChannel,
    app_commands,
)
from discord.ext import commands, tasks

from fablabot.guild_config import get_log_channel_id
from fablabot.helpers.constants import (
    ADMIN_ROLES,
    PARIS_TZ,
    SELF_ASSIGNABLE_ROLES,
    SELF_ROLE_REQUIRED_ROLE,
    ErrorMessages,
)
from fablabot.helpers.help_messages import build_help_message
from fablabot.helpers.safe_discord_operations import safe_add_roles, safe_remove_roles
from fablabot.helpers.state_store import JsonStateStore
from fablabot.helpers.utils import ensure_command_context, get_or_fetch_member, normalize_role_name
from fablabot.models.self_role import RoleExpiration, SelfRoleAction, SelfRoleEvent, SelfRoleMessage, SelfRoleMode
from fablabot.ui.self_role import (
    DEFAULT_TITLE,
    SELF_ROLE_COG_NAME,
    SelfRoleButton,
    SelfRoleSetupView,
    build_embed,
    build_role_view,
)

logger = logging.getLogger(__name__)

SELF_ROLES_STATE_FILE = Path("data/self_roles_state.json")
EXPIRATION_CHECK_MINUTES = 5
HISTORY_MAX_ENTRIES = 5000
HISTORY_RETENTION_DAYS = 365
HISTORY_DISPLAY_LIMIT = 20

CLICK_COOLDOWN_SECONDS = 3.0

_DANGEROUS_PERMISSIONS = Permissions(
    administrator=True,
    kick_members=True,
    ban_members=True,
    moderate_members=True,
    manage_guild=True,
    manage_roles=True,
    manage_channels=True,
    manage_messages=True,
    manage_threads=True,
    manage_webhooks=True,
    manage_expressions=True,
    manage_events=True,
    manage_nicknames=True,
    view_audit_log=True,
    mention_everyone=True,
)
"""Permissions a self-assignable role must never grant."""
_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", chr(9), chr(13))
_MESSAGE_ID_RE = re.compile(r"(\d{15,25})")
_ACTION_LOG: dict[SelfRoleAction, tuple[str, str]] = {
    SelfRoleAction.ADD: ("🟢", "a pris"),
    SelfRoleAction.REMOVE: ("🔴", "a retiré"),
    SelfRoleAction.REPLACE: ("🔁", "a perdu (remplacé)"),
    SelfRoleAction.EXPIRE: ("⏳", "a perdu (expiré)"),
}


def _empty_guild_state() -> dict[str, Any]:
    return {"messages": {}, "expirations": [], "history": []}


class SelfRoleManagement(commands.Cog, name=SELF_ROLE_COG_NAME):
    """Self-assignable roles through persistent buttons.

    Commands:
        - /roles help: Display help.
        - /roles create: Guided creation of a role message in a channel.
        - /roles edit: Edit an existing role message (roles, text, mode, duration).
        - /roles list: List the role messages of the server.
        - /roles delete: Stop managing a role message (optionally deleting it).
        - /roles history: Show the latest role changes (optionally for one member).
        - /roles export: Export the full role history as CSV.

    Listeners:
        - on_raw_message_delete / on_raw_bulk_message_delete: Forget deleted messages.
        - on_guild_role_delete: Drop a deleted role from messages and pending expirations.

    Background tasks:
        - Startup resync: drop messages deleted while offline and refresh the others.
        - Expiration loop: remove temporary roles once their duration elapsed.

    Attributes:
        roles_group (app_commands.Group): Command group for self-role commands.
    """

    def __init__(self, bot: commands.Bot) -> None:
        """Initialize the cog and load the persisted state.

        Args:
            bot (commands.Bot): The bot instance.
        """
        self.bot = bot
        self._store = JsonStateStore(logger, SELF_ROLES_STATE_FILE, guild_default_factory=_empty_guild_state)
        self._resync_task: asyncio.Task[None] | None = None
        self._last_click: dict[int, float] = {}
        logger.info("SelfRoleManagement initialized")

    async def cog_load(self) -> None:
        """Register the persistent buttons and start background work."""
        self.bot.add_dynamic_items(SelfRoleButton)
        self._expiration_loop.start()
        self._resync_task = asyncio.create_task(self._startup_resync())

    async def cog_unload(self) -> None:
        """Unregister the persistent buttons and stop background work."""
        self.bot.remove_dynamic_items(SelfRoleButton)
        self._expiration_loop.cancel()
        if self._resync_task is not None:
            self._resync_task.cancel()

    # region ====== State helpers ======

    def _guild_state(self, guild_id: int) -> dict[str, Any]:
        state = self._store.ensure_guild(guild_id)
        for key, value in _empty_guild_state().items():
            state.setdefault(key, value)
        return state

    def _messages(self, guild_id: int) -> list[SelfRoleMessage]:
        raw = self._store.state.get(str(guild_id), {}).get("messages", {})
        return [SelfRoleMessage.from_dict(m) for m in raw.values() if isinstance(m, dict)]

    def _get(self, guild_id: int, message_id: int) -> SelfRoleMessage | None:
        raw = self._store.state.get(str(guild_id), {}).get("messages", {}).get(str(message_id))
        return SelfRoleMessage.from_dict(raw) if isinstance(raw, dict) else None

    def _save_message(self, guild_id: int, config: SelfRoleMessage) -> None:
        self._guild_state(guild_id)["messages"][str(config.message_id)] = config.to_dict()
        self._store.save()

    def _forget(self, guild_id: int, message_id: int) -> bool:
        messages = self._store.state.get(str(guild_id), {}).get("messages")
        if not isinstance(messages, dict) or messages.pop(str(message_id), None) is None:
            return False
        self._store.save()
        return True

    def _set_expiration(self, guild_id: int, user_id: int, role_id: int, expires_at: datetime | None) -> None:
        state = self._guild_state(guild_id)
        state["expirations"] = [
            e for e in state["expirations"] if not (e.get("user_id") == user_id and e.get("role_id") == role_id)
        ]
        if expires_at is not None:
            state["expirations"].append(RoleExpiration(user_id, role_id, expires_at.isoformat()).to_dict())
        self._store.save()

    def _history(self, guild_id: int) -> list[SelfRoleEvent]:
        raw = self._store.state.get(str(guild_id), {}).get("history", [])
        return [SelfRoleEvent.from_dict(e) for e in raw if isinstance(e, dict)]

    async def _record(self, guild: Guild, member: Member, role: Role, action: SelfRoleAction, detail: str = "") -> None:
        """Append a history entry and post it to the log channel."""
        now = datetime.now(PARIS_TZ)
        state = self._guild_state(guild.id)
        cutoff = now - timedelta(days=HISTORY_RETENTION_DAYS)
        history = [e for e in state["history"] if _parse_ts(e.get("ts_iso")) >= cutoff]
        history.append(
            SelfRoleEvent(now.isoformat(), member.id, member.display_name, role.id, role.name, action).to_dict(),
        )
        state["history"] = history[-HISTORY_MAX_ENTRIES:]
        self._store.save()
        logger.info(f"[roles] {member} ({member.id}) {action.value} {role} ({role.id}) {detail}".rstrip())

        channel = self.bot.get_channel(get_log_channel_id() or 0)
        if not isinstance(channel, TextChannel) or channel.guild.id != guild.id:
            return
        icon, verb = _ACTION_LOG[action]
        text = f"{icon} {member.mention} {verb} le rôle {role.mention}{f' {detail}' if detail else ''}"
        with contextlib.suppress(HTTPException):
            await channel.send(text, allowed_mentions=AllowedMentions.none())

    # endregion State helpers

    # region ====== Slash commands ======

    roles_group = app_commands.Group(name="roles", description="Messages permettant aux membres de choisir leurs rôles")

    @roles_group.command(name="help", description="Affiche l'aide pour les commandes de rôles.")
    @app_commands.describe(show="Afficher l'aide publiquement ou non")
    async def roles_help(self, interaction: Interaction, *, show: bool = False) -> None:
        """Display help for self-role commands.

        Args:
            interaction (Interaction): The Discord interaction object.
            show (bool): Whether to show the help publicly or not.
        """
        allowed = ", ".join(SELF_ASSIGNABLE_ROLES)
        help_message = build_help_message(
            "Commandes de choix de rôles",
            "roles",
            [
                ("create <channel>", "Créer pas à pas un message de rôles (boutons) dans un salon"),
                ("edit <message>", "Modifier un message de rôles existant (rôles, texte, mode, durée)"),
                ("list", "Lister les messages de rôles du serveur"),
                ("delete <message> [delete_message]", "Arrêter la gestion d'un message (et le supprimer si demandé)"),
                ("history [member]", "Afficher les derniers changements de rôles"),
                ("export", "Exporter tout l'historique des changements de rôles en CSV"),
            ],
            footer=f"Rôles proposables : {allowed}. Seuls les membres avec le rôle {SELF_ROLE_REQUIRED_ROLE} peuvent cliquer",
        )
        await interaction.response.send_message(help_message, ephemeral=not show)

    @roles_group.command(name="create", description="Crée pas à pas un message de choix de rôles.")
    @app_commands.describe(channel="Salon où publier le message")
    async def roles_create(self, interaction: Interaction, channel: TextChannel) -> None:
        """Open the guided creation of a self-role message.

        Args:
            interaction (Interaction): The Discord interaction context.
            channel (TextChannel): The channel to publish the message in.
        """
        if not await ensure_command_context(
            logger,
            "roles.create",
            interaction,
            log_details={"channel": channel.id},
            required_roles=ADMIN_ROLES,
        ):
            return
        draft = SelfRoleMessage(message_id=0, channel_id=channel.id, title=DEFAULT_TITLE)
        await self._open_setup(interaction, channel, draft, editing=False)

    @roles_group.command(name="edit", description="Modifie un message de choix de rôles existant.")
    @app_commands.describe(message="ID ou lien du message")
    async def roles_edit(self, interaction: Interaction, message: str) -> None:
        """Open the guided edition of an existing self-role message.

        Args:
            interaction (Interaction): The Discord interaction context.
            message (str): The message ID or link.
        """
        if not await ensure_command_context(
            logger,
            "roles.edit",
            interaction,
            log_details={"message": message},
            required_roles=ADMIN_ROLES,
        ):
            return
        assert interaction.guild is not None
        config = await self._resolve_tracked(interaction, message)
        if config is None:
            return
        channel = interaction.guild.get_channel(config.channel_id)
        if not isinstance(channel, TextChannel):
            await interaction.response.send_message(ErrorMessages.SELF_ROLE_MESSAGE_GONE, ephemeral=True)
            return
        await self._open_setup(interaction, channel, config, editing=True)

    @roles_group.command(name="list", description="Liste les messages de choix de rôles du serveur.")
    async def roles_list(self, interaction: Interaction) -> None:
        """List self-role messages of the guild.

        Args:
            interaction (Interaction): The Discord interaction context.
        """
        if not await ensure_command_context(logger, "roles.list", interaction, required_roles=ADMIN_ROLES):
            return
        assert interaction.guild is not None

        configs = self._messages(interaction.guild.id)
        if not configs:
            await interaction.response.send_message("Aucun message de rôles sur ce serveur.", ephemeral=True)
            return

        lines = []
        for config in configs:
            link = f"https://discord.com/channels/{interaction.guild.id}/{config.channel_id}/{config.message_id}"
            roles = ", ".join(f"<@&{r}>" for r in config.role_ids) or "*(aucun)*"
            duration = f" · {config.duration_days} j" if config.duration_days else ""
            lines.append(f"- [{config.title}]({link}) · `{config.mode.value}`{duration} : {roles}")
        await interaction.response.send_message("\n".join(lines)[:2000], ephemeral=True)

    @roles_group.command(name="delete", description="Arrête la gestion d'un message de choix de rôles.")
    @app_commands.describe(message="ID ou lien du message", delete_message="Supprimer également le message Discord")
    async def roles_delete(self, interaction: Interaction, message: str, *, delete_message: bool = False) -> None:
        """Stop managing a self-role message.

        Args:
            interaction (Interaction): The Discord interaction context.
            message (str): The message ID or link.
            delete_message (bool): Whether to delete the Discord message too.
        """
        if not await ensure_command_context(
            logger,
            "roles.delete",
            interaction,
            log_details={"message": message, "delete_message": delete_message},
            required_roles=ADMIN_ROLES,
        ):
            return
        assert interaction.guild is not None
        config = await self._resolve_tracked(interaction, message)
        if config is None:
            return

        self._forget(interaction.guild.id, config.message_id)
        discord_message = await self._fetch_message(interaction.guild, config)
        if discord_message is not None:
            with contextlib.suppress(HTTPException):
                if delete_message:
                    await discord_message.delete()
                else:
                    await discord_message.edit(view=None)

        await interaction.response.send_message(
            "Message supprimé." if delete_message else "Ce message ne permet plus de choisir de rôles (boutons retirés).",
            ephemeral=True,
        )

    @roles_group.command(name="history", description="Affiche les derniers changements de rôles.")
    @app_commands.describe(member="Limiter l'historique à un membre")
    async def roles_history(self, interaction: Interaction, member: Member | None = None) -> None:
        """Show the latest self-role changes.

        Args:
            interaction (Interaction): The Discord interaction context.
            member (Member | None): Optional member filter.
        """
        if not await ensure_command_context(
            logger,
            "roles.history",
            interaction,
            log_details={"member": member.id if member else None},
            required_roles=ADMIN_ROLES,
        ):
            return
        assert interaction.guild is not None

        events = self._history(interaction.guild.id)
        if member is not None:
            events = [e for e in events if e.user_id == member.id]
        if not events:
            await interaction.response.send_message("Aucun changement de rôle enregistré.", ephemeral=True)
            return

        lines = []
        for event in reversed(events[-HISTORY_DISPLAY_LIMIT:]):
            icon, verb = _ACTION_LOG[event.action]
            ts = int(_parse_ts(event.ts_iso).timestamp())
            lines.append(f"<t:{ts}:g> {icon} <@{event.user_id}> {verb} <@&{event.role_id}>")
        await interaction.response.send_message(
            "\n".join(lines)[:2000],
            ephemeral=True,
            allowed_mentions=AllowedMentions.none(),
        )

    @roles_group.command(name="export", description="Exporte l'historique des changements de rôles (CSV).")
    async def roles_export(self, interaction: Interaction) -> None:
        """Export the self-role history as CSV.

        Args:
            interaction (Interaction): The Discord interaction context.
        """
        if not await ensure_command_context(logger, "roles.export", interaction, required_roles=ADMIN_ROLES):
            return
        assert interaction.guild is not None

        events = self._history(interaction.guild.id)
        if not events:
            await interaction.response.send_message("Aucun changement de rôle enregistré.", ephemeral=True)
            return

        buffer = io.StringIO()
        writer = csv.writer(buffer, delimiter=";")
        writer.writerow(["date", "user_id", "user_name", "role_id", "role_name", "action"])
        for e in events:
            writer.writerow(
                [e.ts_iso, e.user_id, _csv_safe(e.user_name), e.role_id, _csv_safe(e.role_name), e.action.value],
            )
        data = io.BytesIO(buffer.getvalue().encode("utf-8-sig"))
        await interaction.response.send_message(
            f"Historique des rôles ({len(events)} entrées) :",
            file=File(data, filename="historique_roles.csv"),
            ephemeral=True,
        )

    # endregion Slash commands

    # region ====== Setup & publication ======

    async def _open_setup(
        self,
        interaction: Interaction,
        channel: TextChannel,
        draft: SelfRoleMessage,
        *,
        editing: bool,
    ) -> None:
        assert interaction.guild is not None
        assert isinstance(interaction.user, Member)
        candidates = self.allowed_roles(interaction.guild)
        if not candidates:
            await interaction.response.send_message(
                ErrorMessages.ROLE_NOT_FOUND.format(role_name=", ".join(SELF_ASSIGNABLE_ROLES)),
                ephemeral=True,
            )
            return
        author = interaction.user

        async def on_publish(config: SelfRoleMessage) -> tuple[bool, str]:
            return await self._publish(channel, author, config, editing=editing)

        view = SelfRoleSetupView(
            author=author,
            channel=channel,
            draft=draft,
            candidates=candidates,
            on_publish=on_publish,
            editing=editing,
        )
        await interaction.response.send_message(view.render(), view=view, ephemeral=True)

    async def _publish(
        self,
        channel: TextChannel,
        author: Member,
        config: SelfRoleMessage,
        *,
        editing: bool,
    ) -> tuple[bool, str]:
        """Validate and publish (or update) a self-role message.

        Returns:
            tuple[bool, str]: Success flag and the message to display to the author.
        """
        guild = channel.guild
        error = self.validate(guild, author, config)
        if error is not None:
            return False, error

        embed = build_embed(guild, config)
        view = build_role_view(guild, config)
        try:
            if editing:
                message = channel.get_partial_message(config.message_id)
                await message.edit(embed=embed, view=view)
                jump_url = message.jump_url
            else:
                sent = await channel.send(embed=embed, view=view)
                config.message_id = sent.id
                jump_url = sent.jump_url
        except NotFound:
            self._forget(guild.id, config.message_id)
            return False, ErrorMessages.SELF_ROLE_MESSAGE_GONE
        except (Forbidden, HTTPException):
            logger.exception(f"Failed to publish self-role message in {channel}")
            return False, f"Impossible de publier le message dans {channel.mention} (permissions du bot ?)."

        self._save_message(guild.id, config)
        logger.info(f"Self-role message {'updated' if editing else 'published'} by {author}: {config.to_dict()}")
        return True, f"Message de rôles {'mis à jour' if editing else 'publié'} : {jump_url}"

    @staticmethod
    def allowed_roles(guild: Guild) -> list[Role]:
        """Return the guild roles matching the self-assignable role list, in the configured order.

        Args:
            guild (Guild): The guild.

        Returns:
            list[Role]: The matching roles.
        """
        by_name = {normalize_role_name(r.name): r for r in guild.roles}
        return [role for name in SELF_ASSIGNABLE_ROLES if (role := by_name.get(normalize_role_name(name))) is not None]

    @classmethod
    def validate(cls, guild: Guild, author: Member, config: SelfRoleMessage) -> str | None:
        """Validate a self-role message configuration.

        Args:
            guild (Guild): The guild.
            author (Member): The member publishing the message.
            config (SelfRoleMessage): The configuration.

        Returns:
            str | None: An error message, or None when valid.
        """
        if not config.role_ids:
            return "Choisis au moins un rôle."
        if not guild.me.guild_permissions.manage_roles:
            return "Le bot n'a pas la permission `Gérer les rôles`."
        allowed_ids = {r.id for r in cls.allowed_roles(guild)}
        for role_id in config.role_ids:
            role = guild.get_role(role_id)
            if role is None or role.id not in allowed_ids:
                return f"Le rôle <@&{role_id}> ne fait pas partie des rôles proposables."
            error = cls._role_safety_error(role, author)
            if error is not None:
                return error
        return None

    @staticmethod
    def _role_safety_error(role: Role, author: Member | None) -> str | None:
        perms = role.permissions
        if role.is_default() or role.managed:
            return f"Le rôle {role.mention} ne peut pas être attribué (rôle géré ou @everyone)."
        if perms.value & _DANGEROUS_PERMISSIONS.value:
            return f"Le rôle {role.mention} a des permissions de modération/administration : refusé par sécurité."
        if not role.is_assignable():
            return f"Le rôle {role.mention} est au-dessus du rôle du bot : déplacez le rôle du bot plus haut."
        if author is not None and author != role.guild.owner and role >= author.top_role:
            return f"Vous ne pouvez pas proposer {role.mention} : il est au-dessus de votre rôle le plus haut."
        return None

    # endregion Setup & publication

    # region ====== Button handling ======

    async def handle_button(self, interaction: Interaction, role_id: int) -> None:
        """Toggle a role when a member clicks a self-role button.

        Args:
            interaction (Interaction): The button interaction.
            role_id (int): The role bound to the button.
        """
        guild = interaction.guild
        member = interaction.user
        if guild is None or not isinstance(member, Member) or interaction.message is None:
            return
        config = self._get(guild.id, interaction.message.id)
        role = guild.get_role(role_id)
        if config is None or role is None or role_id not in config.role_ids:
            await interaction.response.send_message(ErrorMessages.SELF_ROLE_INACTIVE, ephemeral=True)
            return

        if not any(normalize_role_name(r.name) == normalize_role_name(SELF_ROLE_REQUIRED_ROLE) for r in member.roles):
            await interaction.response.send_message(
                f"Tu dois avoir le rôle **{SELF_ROLE_REQUIRED_ROLE}** pour choisir un rôle. "
                "Termine ta validation sur le serveur puis réessaie.",
                ephemeral=True,
            )
            return
        if role.id not in {r.id for r in self.allowed_roles(guild)} or self._role_safety_error(role, None):
            await interaction.response.send_message(ErrorMessages.SELF_ROLE_INACTIVE, ephemeral=True)
            return

        now = time.monotonic()
        if now - self._last_click.get(member.id, 0.0) < CLICK_COOLDOWN_SECONDS:
            await interaction.response.send_message("Doucement ! Attends quelques secondes avant de recliquer.", ephemeral=True)
            return
        self._last_click = {uid: t for uid, t in self._last_click.items() if now - t < CLICK_COOLDOWN_SECONDS}
        self._last_click[member.id] = now

        await interaction.response.defer(ephemeral=True, thinking=True)
        if role in member.roles:
            reply = await self._drop_role(guild, member, role)
        else:
            reply = await self._take_role(guild, member, role, config)
        await interaction.followup.send(reply, ephemeral=True)

    async def _drop_role(self, guild: Guild, member: Member, role: Role) -> str:
        success, error = await safe_remove_roles(logger, member, role, reason="Rôle retiré via /roles")
        if not success:
            return error or ErrorMessages.ROLE_REMOVE_FAILED
        self._set_expiration(guild.id, member.id, role.id, None)
        await self._record(guild, member, role, SelfRoleAction.REMOVE)
        return f"Rôle {role.mention} retiré."

    async def _take_role(self, guild: Guild, member: Member, role: Role, config: SelfRoleMessage) -> str:
        replaced: list[Role] = []
        if config.mode is SelfRoleMode.UNIQUE:
            replaced = [r for rid in config.role_ids if rid != role.id and (r := guild.get_role(rid)) in member.roles]
            if replaced:
                success, error = await safe_remove_roles(logger, member, *replaced, reason="Rôle remplacé via /roles")
                if not success:
                    return error or ErrorMessages.ROLE_REMOVE_FAILED

        success, error = await safe_add_roles(logger, member, role, reason="Rôle choisi via /roles")
        if not success:
            return error or ErrorMessages.ROLE_ADD_FAILED

        for old in replaced:
            self._set_expiration(guild.id, member.id, old.id, None)
            await self._record(guild, member, old, SelfRoleAction.REPLACE, f"par {role.mention}")

        expires_at = datetime.now(PARIS_TZ) + timedelta(days=config.duration_days) if config.duration_days else None
        self._set_expiration(guild.id, member.id, role.id, expires_at)
        detail = f"jusqu'au <t:{int(expires_at.timestamp())}:D>" if expires_at else ""
        await self._record(guild, member, role, SelfRoleAction.ADD, detail)

        reply = f"Rôle {role.mention} ajouté"
        if expires_at:
            reply += f" jusqu'au <t:{int(expires_at.timestamp())}:D>"
        if replaced:
            reply += f" (remplace {', '.join(r.mention for r in replaced)})"
        return reply + "."

    # endregion Button handling

    # region ====== Background tasks ======

    @tasks.loop(minutes=EXPIRATION_CHECK_MINUTES)
    async def _expiration_loop(self) -> None:
        """Remove temporary roles whose duration elapsed (including those missed while offline)."""
        now = datetime.now(PARIS_TZ)
        for guild_key, state in list(self._store.guild_items()):
            if not isinstance(state, dict) or not state.get("expirations"):
                continue
            guild = self.bot.get_guild(int(guild_key))
            if guild is None:
                continue
            pending = [RoleExpiration.from_dict(e) for e in state["expirations"]]
            due = [e for e in pending if e.is_due(now)]
            if not due:
                continue
            state["expirations"] = [e.to_dict() for e in pending if not e.is_due(now)]
            self._store.save()
            for expiration in due:
                await self._expire(guild, expiration)

    @_expiration_loop.before_loop
    async def _before_expiration_loop(self) -> None:
        await self.bot.wait_until_ready()

    async def _expire(self, guild: Guild, expiration: RoleExpiration) -> None:
        role = guild.get_role(expiration.role_id)
        member = await get_or_fetch_member(guild, expiration.user_id)
        if role is None or member is None or role not in member.roles:
            return
        success, _ = await safe_remove_roles(logger, member, role, reason="Rôle temporaire expiré (/roles)")
        if success:
            await self._record(guild, member, role, SelfRoleAction.EXPIRE)

    async def _startup_resync(self) -> None:
        """Forget messages deleted while the bot was offline and refresh the remaining ones."""
        await self.bot.wait_until_ready()
        for guild_key, state in list(self._store.guild_items()):
            guild = self.bot.get_guild(int(guild_key))
            if guild is None or not isinstance(state, dict):
                continue
            for config in self._messages(guild.id):
                channel = guild.get_channel(config.channel_id)
                if not isinstance(channel, TextChannel):
                    self._forget(guild.id, config.message_id)
                    continue
                try:
                    await channel.get_partial_message(config.message_id).edit(
                        embed=build_embed(guild, config),
                        view=build_role_view(guild, config),
                    )
                except NotFound:
                    logger.info(f"Self-role message {config.message_id} deleted while offline; forgotten.")
                    self._forget(guild.id, config.message_id)
                except HTTPException:
                    logger.warning(f"Could not refresh self-role message {config.message_id}")
        logger.info("Self-role messages resynchronized.")

    # endregion Background tasks

    # region ====== Listeners ======

    @commands.Cog.listener()
    async def on_raw_message_delete(self, payload: RawMessageDeleteEvent) -> None:
        """Forget a self-role message when it is deleted.

        Args:
            payload (RawMessageDeleteEvent): The raw delete event.
        """
        if payload.guild_id is not None and self._forget(payload.guild_id, payload.message_id):
            logger.info(f"Self-role message {payload.message_id} deleted; forgotten.")

    @commands.Cog.listener()
    async def on_raw_bulk_message_delete(self, payload: RawBulkMessageDeleteEvent) -> None:
        """Forget self-role messages removed by a bulk delete.

        Args:
            payload (RawBulkMessageDeleteEvent): The raw bulk delete event.
        """
        if payload.guild_id is None:
            return
        for message_id in payload.message_ids:
            self._forget(payload.guild_id, message_id)

    @commands.Cog.listener()
    async def on_guild_role_delete(self, role: Role) -> None:
        """Drop a deleted role from messages and pending expirations, then refresh the messages.

        Args:
            role (Role): The deleted role.
        """
        guild = role.guild
        state = self._store.state.get(str(guild.id))
        if not isinstance(state, dict):
            return
        state["expirations"] = [e for e in state.get("expirations", []) if e.get("role_id") != role.id]
        touched = [c for c in self._messages(guild.id) if role.id in c.role_ids]
        for config in touched:
            config.role_ids.remove(role.id)
            state["messages"][str(config.message_id)] = config.to_dict()
        self._store.save()
        for config in touched:
            message = await self._fetch_message(guild, config)
            if message is not None:
                with contextlib.suppress(HTTPException):
                    await message.edit(embed=build_embed(guild, config), view=build_role_view(guild, config))

    # endregion Listeners

    # region ====== Helpers ======

    async def _resolve_tracked(self, interaction: Interaction, raw: str) -> SelfRoleMessage | None:
        """Parse a message ID/link and return the tracked message, replying with an error otherwise."""
        assert interaction.guild is not None
        match = _MESSAGE_ID_RE.findall(raw)
        if not match:
            await interaction.response.send_message(ErrorMessages.INVALID_MESSAGE_ID, ephemeral=True)
            return None
        config = self._get(interaction.guild.id, int(match[-1]))
        if config is None:
            await interaction.response.send_message(ErrorMessages.SELF_ROLE_NOT_TRACKED, ephemeral=True)
        return config

    @staticmethod
    async def _fetch_message(guild: Guild, config: SelfRoleMessage) -> Message | None:
        channel = guild.get_channel(config.channel_id)
        if not isinstance(channel, TextChannel):
            return None
        try:
            return await channel.fetch_message(config.message_id)
        except (NotFound, Forbidden, HTTPException):
            return None

    # endregion Helpers


def _csv_safe(value: str) -> str:
    """Neutralize spreadsheet formulas in user-controlled CSV cells (CSV injection)."""
    return f"'{value}" if value.startswith(_CSV_FORMULA_PREFIXES) else value


def _parse_ts(value: Any) -> datetime:
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return datetime.min.replace(tzinfo=PARIS_TZ)


@deprecated("Load the cog using `bot.add_cog()` instead.")
async def setup(bot: commands.Bot) -> None:
    """Sets up the SelfRoleManagement cog.

    Args:
        bot (commands.Bot): The bot instance.
    """
    await bot.add_cog(SelfRoleManagement(bot))
