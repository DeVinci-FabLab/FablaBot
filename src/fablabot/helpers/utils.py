"""Utility functions for cogs."""

from __future__ import annotations

from enum import StrEnum
import re
from typing import TYPE_CHECKING, Any, overload
import unicodedata

from discord import (
    Embed,
    Forbidden,
    Guild,
    HTTPException,
    Interaction,
    Member,
    Message,
    Role,
    TextChannel,
    User,
    VoiceChannel,
    ui,
)
from discord.utils import get
from emoji import EMOJI_DATA

from fablabot.guild_config import get_commands_channel_id, set_commands_channel_id
from fablabot.helpers.constants import ErrorMessages, RoleNames

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from logging import Logger
    from types import CoroutineType

COMMANDS_CHANNEL_NAME = "commandes_bot"
_DISCORD_EMOJI_RE = re.compile(r"^<a?:\w+:\d+>$")
_REGIONAL_INDICATOR_START = 0x1F1E6
_REGIONAL_INDICATOR_END = 0x1F1FF
RIGHT_LOST_MESSAGE = "Vous n'avez plus les droits pour cette action. Rien n'a été modifié."


class RefusalKind(StrEnum):
    """Why a command refused its caller, as written in the refusal log line."""

    MISSING_RIGHT = "missing_right"
    SELF_TARGET = "self_target"
    TEMP_ROLE_OUTSIDE_OP = "temp_role_outside_op"
    ROLE_NOT_BELOW = "role_not_below"
    TEMP_ROLE_OUTSIDE_DEOP = "temp_role_outside_deop"
    RIGHT_LOST = "right_lost_before_confirm"
    APPEL_UNKNOWN = "appel_unknown"
    SERVER_NOT_SERVED = "server_not_served"
    TEMPLATE_UNKNOWN = "template_unknown"
    TEMPLATE_CHANGED = "template_changed"
    SESSION_CHANGED = "session_changed"
    DRAFT_NOT_READY = "draft_not_ready"
    CHANNEL_UNKNOWN = "channel_unknown"
    APPEL_CLOSED = "appel_closed"
    APPEL_CANCELLED = "appel_cancelled"
    APPEL_ANSWERED = "appel_answered"
    APPEL_RELAUNCHING = "appel_relaunching"
    ANNOUNCEMENT_CHANGED = "announcement_changed"
    ANNOUNCEMENT_GONE = "announcement_gone"
    UPDATE_STORAGE_FAILED = "update_storage_failed"
    DISCORD_UNREADABLE = "discord_unreadable"


def log_refusal(
    logger: Logger,
    command_name: str,
    interaction: Interaction,
    kind: RefusalKind,
    *,
    log_identity: bool = True,
) -> None:
    """Log a refused command by kind, with Discord IDs only and never a name.

    Args:
        logger (Logger): The logger of the cog.
        command_name (str): The name of the command.
        interaction (Interaction): The Discord interaction context of the command invocation.
        kind (RefusalKind): Why the command was refused.
        log_identity (bool): Whether to log the caller's ID. Disable it for commands that promise anonymity.
    """
    who = f" user_id={interaction.user.id}" if log_identity else ""
    logger.warning(f"[{command_name}] refused kind={kind} guild_id={interaction.guild_id}{who}")


def right_check(
    logger: Logger, command_name: str, roles: set[str]
) -> Callable[[Any, Interaction], CoroutineType[Any, Any, bool]]:
    """Build the ``interaction_check`` of a staff view or modal, which asks for the roles of its command again.

    A view that outlives its command, or a modal submitted after it, may be used by a member who has lost the role
    since. Assign the result to ``interaction_check`` in the class body.

    Args:
        logger (Logger): The logger of the view's module.
        command_name (str): The command that opened the view, for the refusal line.
        roles (set[str]): The role names of that command, the very constant it checks.

    Returns:
        Callable[[Any, Interaction], CoroutineType[Any, Any, bool]]: A check that refuses privately and lets nothing
            run when the member holds none of the roles.
    """

    async def check(_view: Any, interaction: Interaction) -> bool:
        user = interaction.user
        if isinstance(user, Member) and any(role.name in roles for role in user.roles):
            return True
        log_refusal(logger, command_name, interaction, RefusalKind.RIGHT_LOST)
        await interaction.response.send_message(RIGHT_LOST_MESSAGE, ephemeral=True)
        return False

    return check


def outranks(actor: Member, role: Role) -> bool:
    """Tell whether ``actor`` may hand ``role`` out by rank: their highest role sits strictly above it, or they own the server.

    The temporary admin role does not count toward the actor's rank.

    Args:
        actor (Member): The member acting, with their current roles.
        role (Role): The role to give or take, as the guild holds it now.

    Returns:
        bool: True when the rank allows it.
    """
    if actor.id == actor.guild.owner_id:
        return True
    rank = max((r.position for r in actor.roles if r.name != RoleNames.ADMIN_TEMP), default=0)
    return role.position < rank


def _log_value(key: str, value: Any) -> str:
    """Render one log keyword, naming Discord members and messages by ID only.

    Args:
        key (str): The keyword name.
        value (Any): The keyword value.

    Returns:
        str: ``key_id=<id>`` for a member, user or message, ``key=<value>`` otherwise.
    """
    if isinstance(value, Member | User | Message):
        return f"{key}_id={value.id}"
    return f"{key}={value}"


def log_request(
    logger: Logger,
    command_name: str,
    interaction: Interaction,
    *,
    log_identity: bool = True,
    **kwargs: Any,
) -> None:
    """Logs a request made to a command.

    Args:
        logger (Logger): The logger of the cog.
        command_name (str): The name of the command.
        interaction (Interaction): The Discord interaction context of the command invocation.
        log_identity (bool): Whether to log the invoking user. Disable it for commands that promise anonymity.
        **kwargs (Any): Additional details to log.
    """
    details = " ".join(_log_value(k, v) for k, v in kwargs.items())
    if log_identity:
        logger.info(f"[{command_name}]: user_id={interaction.user.id} {details}")
    else:
        logger.info(f"[{command_name}]: guild_id={interaction.guild_id} {details}")


def find_commands_channel(guild: Guild) -> TextChannel | None:
    """Find the commands channel of a guild the way a command does, without storing or fetching anything.

    Args:
        guild (Guild): The guild to look in.

    Returns:
        TextChannel | None: The stored channel when it is a cached text channel, else the text channel named
            ``commandes_bot``, else None.
    """
    stored_id = get_commands_channel_id(guild.id)
    if stored_id is not None:
        stored = guild.get_channel(stored_id)
        if isinstance(stored, TextChannel):
            return stored
    named = get(guild.channels, name=COMMANDS_CHANNEL_NAME)
    return named if isinstance(named, TextChannel) else None


async def _is_in_allowed_channel(
    logger: Logger, interaction: Interaction, *, wrong_channel_text: Callable[[str], str] | None = None
) -> bool:
    """Check if the interaction was made in the allowed commands channel.

    Args:
        logger (Logger): The logger of the cog.
        interaction (Interaction): The Discord interaction context of the command invocation.
        wrong_channel_text (Callable[[str], str] | None): Builds the refusal from the channel mention, for a command
            with its own way out; the shared refusal when None.

    Returns:
        bool: ``True`` if the interaction was made in the allowed commands channel,
            ``False`` otherwise.
    """
    assert interaction.guild is not None
    if not isinstance(interaction.channel, TextChannel):
        logger.warning(f"Attempt to use command in a non-text channel: {interaction.channel} ({type(interaction.channel)})")
        await interaction.response.send_message(
            "Vous ne pouvez pas utiliser de commandes en dehors d'un salon textuel.",
            ephemeral=True,
        )
        return False

    stored_channel_id = get_commands_channel_id(interaction.guild.id)
    commands_channel: TextChannel | None = None

    if stored_channel_id is not None:
        try:
            maybe_channel: Any = interaction.guild.get_channel(stored_channel_id) or await interaction.guild.fetch_channel(
                stored_channel_id,
            )
        except Exception:
            logger.warning(
                f"Stored commands channel id {stored_channel_id} could not be fetched for guild {interaction.guild.id}",
            )
            set_commands_channel_id(interaction.guild.id, None)
        else:
            if isinstance(maybe_channel, TextChannel):
                commands_channel = maybe_channel
            elif maybe_channel is not None:
                logger.warning(
                    f"Stored commands channel id {stored_channel_id} is not a TextChannel for guild {interaction.guild.id}",
                )
                set_commands_channel_id(interaction.guild.id, None)

    if commands_channel is None:
        maybe_channel = get(interaction.guild.channels, name=COMMANDS_CHANNEL_NAME)
        if isinstance(maybe_channel, TextChannel):
            commands_channel = maybe_channel
            set_commands_channel_id(interaction.guild.id, maybe_channel.id)

    if commands_channel is None:
        logger.warning(f"Commands channel not configured for guild {interaction.guild.id}")
        await interaction.response.send_message(
            "Le salon de commandes du bot n'est pas configuré sur ce serveur.",
            ephemeral=True,
        )
        return False

    if interaction.channel != commands_channel:
        logger.warning(
            f"Attempt to use command in a different channel than {COMMANDS_CHANNEL_NAME}: {interaction.channel.name}",
        )
        await interaction.response.send_message(
            wrong_channel_text(commands_channel.mention)
            if wrong_channel_text
            else ErrorMessages.WRONG_COMMANDS_CHANNEL.format(channel=commands_channel.mention),
            ephemeral=True,
        )
        return False
    return True


async def _check_has_role(
    logger: Logger,
    command_name: str,
    interaction: Interaction,
    roles: set[str],
    *,
    log_identity: bool = True,
) -> bool:
    """Check if the interaction user has any of the specified roles.

    Args:
        logger (Logger): The logger of the cog.
        command_name (str): The name of the command, for the refusal line.
        interaction (Interaction): The Discord interaction context of the command invocation.
        roles (set[str]): The set of role names to check.
        log_identity (bool): Whether the refusal line names the user.

    Returns:
        bool: True if the user has any of the roles, False otherwise.
    """
    assert interaction.guild is not None
    guild_role_names = {role.name for role in interaction.guild.roles}
    missing_roles = roles - guild_role_names
    if missing_roles:
        logger.warning(f"Missing roles {', '.join(sorted(missing_roles))} for guild {interaction.guild.id}")

    assert isinstance(interaction.user, Member)
    member_role_names = {role.name for role in interaction.user.roles}
    if not member_role_names & roles:
        log_refusal(logger, command_name, interaction, RefusalKind.MISSING_RIGHT, log_identity=log_identity)
        await interaction.response.send_message(
            ErrorMessages.ROLE_REQUIRED.format(roles=", ".join(sorted(roles))),
            ephemeral=True,
        )
        return False
    return True


async def ensure_command_context(  # noqa: PLR0913 - keyword-only switches; group them past eight
    logger: Logger,
    command_name: str,
    interaction: Interaction,
    *,
    log_details: Mapping[str, Any] | None = None,
    required_roles: set[str] | None = None,
    enforce_commands_channel: bool = True,
    log_identity: bool = True,
    wrong_channel_text: Callable[[str], str] | None = None,
) -> bool:
    """Log a command execution and run shared context checks.

    Args:
        logger (Logger): Logger for diagnostics.
        command_name (str): Name of the invoked command for logging.
        interaction (Interaction): Discord interaction context.
        log_details (Mapping[str, Any] | None): Optional contextual details to log.
        required_roles (set[str] | None): Required role names; skipped when None.
        enforce_commands_channel (bool): Whether to enforce the configured commands channel.
        log_identity (bool): Whether the logs name the invoking user. Disable it for anonymous flows.
        wrong_channel_text (Callable[[str], str] | None): Builds the refusal from the channel mention; the shared
            refusal when None.

    Returns:
        bool: ``True`` when all checks pass, ``False`` otherwise.
    """
    log_request(logger, command_name, interaction, log_identity=log_identity, **(log_details or {}))

    if required_roles is not None and not await _check_has_role(
        logger,
        command_name,
        interaction,
        required_roles,
        log_identity=log_identity,
    ):
        return False

    return not enforce_commands_channel or await _is_in_allowed_channel(
        logger, interaction, wrong_channel_text=wrong_channel_text
    )


def normalize_role_name(name: str) -> str:
    """Normalize a role name for tolerant comparisons (case, accents and spacing are ignored).

    Args:
        name (str): The role name.

    Returns:
        str: The normalized name.
    """
    decomposed = unicodedata.normalize("NFKD", name)
    stripped = "".join(c for c in decomposed if not unicodedata.combining(c))
    return " ".join(stripped.casefold().split())


def is_valid_emoji(emoji: str) -> bool:
    """Check if an emoji is valid.

    Args:
        emoji (str): The emoji to check.

    Returns:
        bool: True if valid, False otherwise.
    """
    emoji_clean = emoji.strip()
    try:
        return emoji_clean is not None and (
            emoji_clean in EMOJI_DATA
            or _DISCORD_EMOJI_RE.match(emoji_clean) is not None
            or _REGIONAL_INDICATOR_START <= ord(emoji_clean) <= _REGIONAL_INDICATOR_END
        )
    except Exception:
        return False


async def _can_dm_user(user: Member) -> bool:
    """Check if the bot can send a DM to the user.

    Args:
        user (Member): The user to check.

    Returns:
        bool: True if the bot can send a DM to the user, False otherwise.
    """
    try:
        await user.send()
    except Forbidden:
        return False
    except HTTPException:
        return True
    return True


async def send_dm_to_member(  # noqa: PLR0913 - keyword-only options; group them past eight
    logger: Logger,
    guild: Guild,
    member: Member,
    message_content: str | None,
    *,
    embed: Embed | None = None,
    view: ui.View | None = None,
    dm_type: str,
) -> Message | None:
    """Send a direct message to a guild member.

    Args:
        logger (Logger): The logger of the cog.
        guild (Guild): The guild where the user is located.
        member (Member): The member to notify.
        message_content (str | None): The message content to send.
        embed (Embed | None): The embed to send. Defaults to None.
        view (ui.View | None): The components to send. Defaults to None.
        dm_type (str): The type of DM being sent (for logging purposes).

    Returns:
        Message | None: The message sent, or None when nothing was sent.
    """
    logger.debug(f"Preparing {dm_type} DM for guild {guild.id} user {member.id}.")

    if member.bot:
        return None

    if not await _can_dm_user(member):
        logger.error(f"Cannot DM user {member.id} in guild {guild.id}; skipping {dm_type} DM.")
        return None

    logger.debug(f"Resolved member {member.id} for {dm_type} DM in guild {guild.id}.")

    options: dict[str, Any] = {}
    if embed is not None:
        options["embed"] = embed
    if view is not None:
        options["view"] = view
    try:
        sent = await member.send(message_content, **options)
    except Exception:
        logger.exception(f"Failed to send {dm_type} DM to user {member.id} in guild {guild.id}.")
        return None

    logger.info(f"Sent {dm_type} DM to user {member.id} in guild {guild.id}.")
    return sent


async def get_or_fetch_member(guild: Guild, member_id: int) -> Member | None:
    """Get a member from cache or fetch from API if not cached.

    Args:
        guild (Guild): The guild to search in.
        member_id (int): The ID of the member to retrieve.

    Returns:
        Member | None: The member if found, None otherwise.
    """
    member = guild.get_member(member_id)
    if member is not None:
        return member

    try:
        return await guild.fetch_member(member_id)
    except Exception:
        return None


@overload
def get_members_by_role(logger: Logger, guild: Guild, *, role: str) -> set[Member]: ...
@overload
def get_members_by_role(*, role: Role) -> set[Member]: ...


def get_members_by_role(
    logger: Logger | None = None,
    guild: Guild | None = None,
    *,
    role: Role | str,
) -> set[Member]:
    """Get all members in a guild that have a specific role.

    Args:
        logger (Logger | None): The logger of the cog. Defaults to None.
        guild (Guild | None): The guild to search in. Defaults to None.
        role (Role | str): The role to filter members by.

    Returns:
        set[Member]: Set of members that have the specified role.
    """
    if isinstance(role, Role):
        return set(role.members)

    assert logger is not None
    assert guild is not None

    role_obj = get(guild.roles, name=role)
    if role_obj is None:
        logger.error(f"Role '{role}' not found in guild {guild.id}; returning empty member set.")
        return set()
    return set(role_obj.members)


# region ====== Formatting Helpers ======


def escape_md(text: str) -> str:
    """Escape markdown characters in a string.

    Args:
        text (str): The text to escape.

    Returns:
        str: The escaped text.
    """
    return f"`{text}`"


def counted(count: int, one: str, many: str, *, zero_singular: bool = True) -> str:
    """Write a count with its noun in the right number: ``1 action``, ``3 actions``, ``0 action``.

    Args:
        count (int): The count.
        one (str): The words for one, singular.
        many (str): The words for several, plural.
        zero_singular (bool): French reads 0 in the singular; English (the logs) passes False to read ``0 actions``.

    Returns:
        str: The count followed by the matching words.
    """
    singular = abs(count) <= 1 if zero_singular else abs(count) == 1
    return f"{count} {one if singular else many}"


def format_member_mention(member: Member) -> str:
    """Format a member mention with escaped name.

    Args:
        member (Member): The member to format.

    Returns:
        str: Formatted string like "{mention} (`name`)".
    """
    return f"{member.mention} ({escape_md(member.name)})"


def format_role_mention(role: Role) -> str:
    """Format a role mention with escaped name.

    Args:
        role (Role): The role to format.

    Returns:
        str: Formatted string like "{mention} (`name`)".
    """
    return f"{role.mention} ({escape_md(role.name)})"


def format_channel_mention(channel: TextChannel | VoiceChannel) -> str:
    """Format a channel mention with escaped name.

    Args:
        channel (TextChannel | VoiceChannel): The channel to format.

    Returns:
        str: Formatted string like "{mention} (`name`)".
    """
    return f"{channel.mention} ({escape_md(channel.name)})"


def format_preview_content(content: str, char_limit: int) -> str:
    """Format a short, display-ready preview of a formation content.

    Args:
        content (str): The content to format.
        char_limit (int): The maximum number of characters for the preview.
    """
    trimmed = content.strip() or "_(vide)_"
    if len(trimmed) > char_limit:
        trimmed = trimmed[: char_limit - 3] + "..."
    return f">>> {trimmed}"


# endregion Formatting Helpers
