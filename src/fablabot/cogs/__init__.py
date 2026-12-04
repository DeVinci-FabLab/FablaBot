"""Initialization module for the fablabot.cogs package."""

from fablabot.cogs.audit_watch import AuditWatch
from fablabot.cogs.channel_management import ChannelManagement
from fablabot.cogs.formation_management import FormationManagement
from fablabot.cogs.guild_access import GuildAccess
from fablabot.cogs.help_management import HelpManagement
from fablabot.cogs.info_management import InfoManagement
from fablabot.cogs.log_management import LogManagement
from fablabot.cogs.message_management import MessageManagement
from fablabot.cogs.self_role_management import SelfRoleManagement
from fablabot.cogs.user_management import UserManagement
from fablabot.cogs.welcome_management import WelcomeManagement

__all__ = [
    "AuditWatch",
    "ChannelManagement",
    "FormationManagement",
    "GuildAccess",
    "HelpManagement",
    "InfoManagement",
    "LogManagement",
    "MessageManagement",
    "SelfRoleManagement",
    "UserManagement",
    "WelcomeManagement",
]
