"""Models for FablaBot."""

from fablabot.models.attendance import AlertAction, Appel, Registrant, Validation
from fablabot.models.catalogue import TemplateFields, TrainingTemplate
from fablabot.models.common import ReactionAction, ReactionEvent
from fablabot.models.formation import FmCommand, FmMessageDraft, Formation, PublishedMessage
from fablabot.models.message import (
    ANONYMOUS_ICON_URL,
    EASTER_EGGS,
    SUGGESTION_OPTIONS,
    MessageDraft,
    MsgCommand,
    MsgReactionEvent,
    TrackedMessage,
)
from fablabot.models.self_role import RoleExpiration, SelfRoleEvent, SelfRoleMessage, SelfRoleMode
from fablabot.models.user import OpExpiry

__all__ = [
    "ANONYMOUS_ICON_URL",
    "EASTER_EGGS",
    "SUGGESTION_OPTIONS",
    "AlertAction",
    "Appel",
    "FmCommand",
    "FmMessageDraft",
    "Formation",
    "MessageDraft",
    "MsgCommand",
    "MsgReactionEvent",
    "OpExpiry",
    "PublishedMessage",
    "ReactionAction",
    "ReactionEvent",
    "Registrant",
    "RoleExpiration",
    "SelfRoleEvent",
    "SelfRoleMessage",
    "SelfRoleMode",
    "TemplateFields",
    "TrackedMessage",
    "TrainingTemplate",
    "Validation",
]
