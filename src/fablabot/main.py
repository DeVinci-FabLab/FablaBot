"""Entry point for the FablaBot Discord bot."""

from __future__ import annotations

from datetime import datetime
from http import HTTPStatus
import logging
import os
from pathlib import Path
import sqlite3
import sys
import time
from typing import TYPE_CHECKING, override

from discord import Intents, Message
from discord.app_commands import AppCommandContext
from discord.ext import commands, tasks
from dotenv import load_dotenv

from fablabot import db
from fablabot.cogs import (
    AuditWatch,
    ChannelManagement,
    FormationManagement,
    GuildAccess,
    HelpManagement,
    InfoManagement,
    LogManagement,
    MessageManagement,
    SelfRoleManagement,
    UserManagement,
    WelcomeManagement,
)
from fablabot.healthcheck import HEARTBEAT_FILE, HEARTBEAT_INTERVAL_SECONDS
from fablabot.helpers.command_sync import (
    COMMAND_SYNC_STATE_FILE,
    DEV_GUILD_ID_ENV,
    parse_dev_guild_id,
    sync_commands_if_changed,
)
from fablabot.helpers.constants import PARIS_TZ
from fablabot.helpers.guild_access import GuildAccessPolicy, GuildAccessTree
from fablabot.helpers.i18n import CatalogTranslator, catalog
from fablabot.helpers.logging_setup import configure_logging
from fablabot.helpers.retention import apply_retention
from fablabot.helpers.startup_checks import TOKEN_FILE_ENV, StartupError, check_runtime_access
from fablabot.helpers.state_store import JsonStateStore

if TYPE_CHECKING:
    from fablabot.logging_handlers import DailyFileHandler, DiscordLogHandler

logger = logging.getLogger(__name__)
load_dotenv()


class DiscordGateway503Filter(logging.Filter):
    """Filter Discord gateway 503 warnings into a cleaner message."""

    def filter(self, record: logging.LogRecord) -> bool:
        """Replace a gateway 503 handshake error with one warning and drop the original record.

        Args:
            record (logging.LogRecord): The log record being filtered.

        Returns:
            bool: False for a gateway 503 record, True for any other.
        """
        if not record.exc_info:
            return True

        exception = record.exc_info[1]

        from aiohttp import WSServerHandshakeError

        if (
            isinstance(exception, WSServerHandshakeError)
            and getattr(exception, "status", None) == HTTPStatus.SERVICE_UNAVAILABLE
        ):
            retry_message = record.getMessage()

            logger.warning(
                "Discord Gateway indisponible (503). %s",
                retry_message,
            )

            return False

        return True


class Fablabot(commands.Bot):
    """Discord bot implementation for the DeVinci Fablab server."""

    def __init__(self) -> None:
        """Initialize the bot with the required intents.

        Intents required:
            - guilds: for guild-related events and commands
            - members: for member join/leave and member management
            - expressions: for custom emoji/sticker usage
            - voice_states: for voice channel management
            - guild_messages: for message handling in guilds
            - reactions: for handling message reactions
            - message_content: for reading message content
            - moderation: for the audit log entries of watched accounts
        """
        # Parsed before the base class so a malformed list or dev guild stops the process before login.
        policy = GuildAccessPolicy.from_env()
        dev_guild_id = parse_dev_guild_id(os.environ.get(DEV_GUILD_ID_ENV), allowed=policy.allowed)
        super().__init__(
            command_prefix=commands.when_mentioned,
            tree_cls=GuildAccessTree,
            allowed_contexts=AppCommandContext(guild=True, dm_channel=False),
            intents=Intents(
                guilds=True,
                members=True,
                expressions=True,
                voice_states=True,
                guild_messages=True,
                reactions=True,
                message_content=True,
                moderation=True,
            ),
        )
        self.guild_access: GuildAccessPolicy = policy
        self.dev_guild_id: int | None = dev_guild_id
        self.discord_log_handler: DiscordLogHandler | None = None
        self.file_log_handler: DailyFileHandler | None = None
        self.heartbeat_file: Path = HEARTBEAT_FILE
        self.started_at: float = time.monotonic()
        self.gateway_up: bool = False
        self._heartbeat_failed: bool = False
        logger.info("Bot initialized")

    @override
    async def setup_hook(self) -> None:
        """Load the bot extensions."""
        self.discord_log_handler, self.file_log_handler = configure_logging(self)

        self.tree.clear_commands(guild=None)
        for cog in (
            GuildAccess(self),
            ChannelManagement(self),
            FormationManagement(self),
            LogManagement(self),
            MessageManagement(self),
            SelfRoleManagement(self),
            UserManagement(self),
            WelcomeManagement(self),
            HelpManagement(self),
            InfoManagement(self),
            AuditWatch(self),
        ):
            await self.add_cog(cog)
            logger.info(f"Loaded cog {cog.__class__.__name__}.")

        await self.tree.set_translator(CatalogTranslator(catalog()))
        await sync_commands_if_changed(
            self.tree,
            JsonStateStore(logger, COMMAND_SYNC_STATE_FILE),
            application_id=self.application_id,
            dev_guild_id=self.dev_guild_id,
        )
        self.retention.start()

    @tasks.loop(hours=24)
    async def retention(self) -> None:
        """Apply the data retention at start, then once a day; a refused step waits for the next run."""
        log_dir = self.file_log_handler.log_dir if self.file_log_handler else Path("logs")
        try:
            apply_retention(datetime.now(PARIS_TZ), log_dir=log_dir, backups=db.DATABASE_FILE.parent / "backups")
        except sqlite3.Error:
            logger.exception("Retention stopped by a storage failure; the next run tries again.")
        except Exception:
            # A loop that raises ends for good: any other failure waits for the next run too.
            logger.exception("Retention stopped by an unexpected failure; the next run tries again.")

    @override
    async def close(self) -> None:
        """Stop the retention loop, then close the connection."""
        self.retention.cancel()
        await super().close()

    def write_heartbeat(self) -> bool:
        """Touch the heartbeat file while the gateway session is up.

        A failed write is logged once, until a write succeeds again.

        Returns:
            bool: True when the file was touched, False when disconnected, closed or unwritable.
        """
        if not self.gateway_up or self.is_closed():
            return False
        try:
            self.heartbeat_file.touch()
        except OSError:
            if not self._heartbeat_failed:
                logger.exception(f"Cannot write the heartbeat file {self.heartbeat_file}")
            self._heartbeat_failed = True
            return False
        self._heartbeat_failed = False
        return True

    @tasks.loop(seconds=HEARTBEAT_INTERVAL_SECONDS)
    async def heartbeat(self) -> None:
        """Touch the heartbeat file on a fixed interval."""
        self.write_heartbeat()

    async def on_ready(self) -> None:
        """Mark the gateway as up, beat at once and start the heartbeat loop once."""
        self.gateway_up = True
        self.write_heartbeat()
        if not self.heartbeat.is_running():
            self.heartbeat.start()

    async def on_resumed(self) -> None:
        """Mark the gateway as up after a resumed session."""
        self.gateway_up = True

    async def on_disconnect(self) -> None:
        """Mark the gateway as down."""
        self.gateway_up = False

    @override
    async def on_message(self, message: Message, /) -> None:
        """Ignore the message instead of looking for a prefix command.

        No prefix command exists. Looking for one made a mention followed by a word reply with an error and log part of
        the message, on any server, and the allow-list guards slash commands only. The cogs' ``on_message`` listeners
        are not affected.

        Args:
            message (Message): The message received.
        """


def main() -> None:
    """Check that the bot can start, open the database, then run it with the token from the environment."""
    try:
        token = check_runtime_access(os.environ.get(TOKEN_FILE_ENV))
        db.open_database()
    except StartupError as error:
        sys.exit("\n".join(f"Cannot start: {problem}" for problem in error.problems))
    except db.StorageError as error:
        sys.exit(f"Cannot start: {error}")

    discord_logger = logging.getLogger("discord.client")
    discord_logger.addFilter(DiscordGateway503Filter())

    logger.info("Starting FablaBot.")
    bot = Fablabot()
    logger.info("Running bot.")
    bot.run(token)


if __name__ == "__main__":
    main()
