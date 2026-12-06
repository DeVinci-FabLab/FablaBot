"""Constants used across multiple cogs."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Final
from zoneinfo import ZoneInfo

from discord import Permissions

PARIS_TZ = ZoneInfo("Europe/Paris")
MAX_MSG_CHARS = 1900
ANNOUNCEMENT_MAX_CHARS: Final = 2000
"""Discord's limit for one message; the announcement is one message because sign-ups read one."""
SESSION_EMOJIS: Final = (
    "\N{ORANGE HEART}",
    "\N{YELLOW HEART}",
    "\N{GREEN HEART}",
    "\N{BLUE HEART}",
    "\N{PURPLE HEART}",
    "\N{BROWN HEART}",
    "\N{BLACK HEART}",
    "\N{WHITE HEART}",
    "\N{LARGE RED CIRCLE}",
    "\N{LARGE ORANGE CIRCLE}",
    "\N{LARGE YELLOW CIRCLE}",
    "\N{LARGE GREEN CIRCLE}",
    "\N{LARGE BLUE CIRCLE}",
    "\N{LARGE PURPLE CIRCLE}",
    "\N{LARGE BROWN CIRCLE}",
    "\N{LARGE RED SQUARE}",
    "\N{LARGE ORANGE SQUARE}",
    "\N{LARGE YELLOW SQUARE}",
    "\N{LARGE GREEN SQUARE}",
    "\N{LARGE BLUE SQUARE}",
)
"""The emojis the bot gives the sessions it adds, in the order it takes them; one code point each, so a reaction matches."""
MAX_SESSIONS: Final = len(SESSION_EMOJIS)
# Discord takes 20 reactions on a message, and each session is announced by the reaction of its emoji.
RETENTION_YEARS = 3
"""How many calendar years the bot keeps personal data: registrations, attendance, reaction history, log files and copies."""


ANONYMOUS_MIN_REGISTERED = 3
"""The fewest registered members for which a training keeps its present and absent counts; below, they could name a person."""
APPEL_EDIT_WINDOW = timedelta(days=7)
"""How long after its start an attendance check can still be made or corrected."""
MAX_TRACKED_OPTIONS = 25
EMBED_PREVIEW_MAX_CHARS = 900
EMBED_TOTAL_FIELD_CHAR_BUDGET = 5800
EMBED_PREVIEW_MIN_CHARS = 80
BRAND_COLOUR = 0xEA5B25
"""Accent colour of the bot's embeds, the FabLab orange, the shipped default."""


def retention_cutoff(now: datetime) -> datetime:
    """Return the oldest instant personal data is kept: the same instant ``RETENTION_YEARS`` years earlier.

    Args:
        now (datetime): The current time, timezone-aware.

    Returns:
        datetime: ``now`` in the same zone, three calendar years back; 29 February reads 28 February.
    """
    day = 28 if (now.month, now.day) == (2, 29) else now.day
    return now.replace(year=now.year - RETENTION_YEARS, day=day)


class RoleNames:
    """Standard role names used in the guild."""

    CODIR = "CoDir"
    """Comité Directeur role."""

    ADMIN = "Administrateur"
    """Permanent administrator role."""

    ADMIN_TEMP = "Admin -temp-"
    """Temporary administrator role."""

    PRESIDENT = "Président"
    """President role."""

    VICE_PRESIDENT = "Vice-Président"
    """Vice-president role."""

    SECRETARY = "Secrétaire Général"
    """General secretary role."""

    COMMUNICATION_MANAGER = "Respo Communication"
    """Communications manager role."""

    EVENTS_MANAGER = "Respo Event"
    """Events manager role."""

    TRAININGS_MANAGER = "Respo Formation"
    """Training manager role."""

    DIGITAL_MANAGER = "Respo Numérique"
    """IT manager role."""

    PARTNERSHIPS_MANAGER = "Respo Partenariat"
    """Partnerships manager role."""

    PROJECTS_MANAGER = "Respo Projet"
    """Project manager role."""

    BUREAU = "Bureau"
    """Office/Bureau role."""

    DIGITAL_POLE = "Pôle Numérique"
    """Digital Pole role."""

    EVENTS_POLE = "Pôle Event"
    """Events Pole role."""

    PARTNERSHIPS_POLE = "Pôle Partenariat"
    """Partnerships Pole role."""

    COMMUNICATION_POLE = "Pôle Communication"
    """Communication Pole role."""

    TRAININGS_POLE = "Pôle Formation"
    """Trainings Pole role."""

    SBIRE_BUREAU = "Sbire Bureau"
    """Office assistant role."""

    AGENTS_MYFAB = "agent MyFab"
    """MyFab agents role."""

    MEMBER_VERIFIED = "Membre ✓"
    """Verified member role."""


# The temporary role is left out on purpose: it opens only the commands that name it (today /fm).
ADMIN_ROLES = {
    RoleNames.ADMIN,
    RoleNames.PRESIDENT,
    RoleNames.VICE_PRESIDENT,
    RoleNames.SECRETARY,
}

SELF_ASSIGNABLE_ROLES: dict[str, str] = {
    RoleNames.AGENTS_MYFAB: "🧰",
    RoleNames.DIGITAL_POLE: "💻",
    RoleNames.EVENTS_POLE: "🎉",
    RoleNames.PARTNERSHIPS_POLE: "🤝",
    RoleNames.COMMUNICATION_POLE: "📣",
    RoleNames.TRAININGS_POLE: "🎓",
}
"""Roles members may pick themselves through `/roles` messages (role name -> button emoji).

Names are matched case- and accent-insensitively against the guild roles.
"""

SELF_ROLE_REQUIRED_ROLE = RoleNames.MEMBER_VERIFIED
"""Role a member must hold to use `/roles` buttons."""

ARRIVAL_CITIES = ("Paris", "Nantes")
"""Cities a newcomer picks in the arrival form; approving gives the role `Membre <city>`."""

ARRIVAL_SCHOOLS = ("ESILV", "EMLV", "IIM")
"""Schools a newcomer picks in the arrival form."""

ARRIVAL_YEARS = ("1", "2", "3", "4", "5", "Étranger", "Autres")
"""Years a newcomer picks in the arrival form."""

# Who may run each family of staff commands. The cogs check them on the command, the views and modals again on each click.
MESSAGE_ROLES = ADMIN_ROLES | {RoleNames.BUREAU}
# Who may approve or refuse a newcomer from the review card of the arrival form.
WELCOME_REVIEW_ROLES = ADMIN_ROLES | {RoleNames.BUREAU}
MESSAGE_DM_ROLES = {RoleNames.BUREAU}
# Who may take any attendance check besides its trainer. Unlike /fm, the temporary role stays out: five minutes of admin
# rights do not rewrite a training's attendance.
APPEL_ROLES = ADMIN_ROLES | {RoleNames.TRAININGS_MANAGER}
# The roles that already see `/fm`, since Integrations work per command.
APPEL_COMMAND_ROLES = {RoleNames.TRAININGS_MANAGER, RoleNames.ADMIN}
FORMATION_ROLES = {RoleNames.TRAININGS_MANAGER, RoleNames.ADMIN_TEMP, RoleNames.ADMIN, RoleNames.CODIR}
# Who may change the shared templates. A temporary role never reconfigures; its own constant though it equals
# APPEL_COMMAND_ROLES, so one can move without the other.
TEMPLATE_ROLES: Final = {RoleNames.TRAININGS_MANAGER, RoleNames.ADMIN}
# Who may read how the bot and their server stand (`/info`): the people who keep the bot running, and the admin roles.
INFO_ROLES: Final = ADMIN_ROLES | {RoleNames.DIGITAL_MANAGER}


def staff_default_permissions() -> Permissions:
    """Return the default permissions of a staff command group, which hide it from members.

    An empty set means only server administrators see the group until one of them allows a role on it in
    Server Settings > Integrations. It only hides commands in the slash menu: the role check of each command
    still decides who may run it.

    Returns:
        Permissions: An empty permission set.
    """
    return Permissions.none()


class ErrorMessages:
    """Standard error messages."""

    GUILD_NOT_ALLOWED = "Ce bot n'est pas disponible ici."
    """Command used from a server outside the allow-list, or from a DM."""

    # Permission errors
    INSUFFICIENT_PERMISSIONS = "Permissions insuffisantes."
    """User lacks required permissions."""

    NO_PERMISSION_MANAGE_MESSAGES = "Vous n'avez pas la permission de gérer les messages dans ce salon."
    """User lacks permission to manage messages in channel."""

    NO_PERMISSION_ADD_ROLE = "Vous n'avez pas la permission d'ajouter ce rôle."
    """User lacks permission to add role."""

    NO_PERMISSION_REMOVE_ROLE = "Vous n'avez pas la permission de retirer ce rôle."
    """User lacks permission to remove role."""

    # Role/Member operation errors
    ROLE_ADD_FAILED = "Impossible d'ajouter le rôle."
    """Failed to add role to user."""

    ROLE_REMOVE_FAILED = "Impossible de retirer le rôle."
    """Failed to remove role from user."""

    ROLE_NOT_FOUND = "Rôle introuvable sur ce serveur : {role_name}."
    """Role not found on server."""

    ROLE_REQUIRED = (
        "Cette commande est réservée aux membres ayant l'un des rôles suivants : {roles}. "
        "Demandez ce rôle au staff (Bureau) du serveur."
    )
    """Refusal for a member without the required role, with the next step."""

    WRONG_COMMANDS_CHANNEL = (
        "Vous ne pouvez pas utiliser de commandes en dehors du salon {channel}. "
        "Rendez-vous dans ce salon, ou demandez au staff de changer le salon de commandes."
    )
    """Refusal for a command used outside the commands channel, with the next step."""

    MEMBER_NOT_FOUND = "Impossible de trouver le membre avec le nom {member_name}."
    """Member not found by name."""

    # Channel operation errors
    CHANNEL_CREATE_FAILED = "Erreur lors de la création du {channel_type}."
    """Failed to create channel."""

    CHANNEL_DELETE_FAILED = "Erreur lors de la suppression du {channel_type}."
    """Failed to delete channel."""

    CHANNEL_EDIT_FAILED = "Erreur lors du renommage du {channel_type}."
    """Failed to edit/rename channel."""

    CHANNEL_CLEAR_FAILED = "Erreur lors du nettoyage de ce salon."
    """Failed to clear channel messages."""

    # Formation management errors
    INVALID_EMOJI = "Émoji invalide. Utilise un émoji standard ou custom."
    """Invalid emoji provided."""

    EMOJI_ALREADY_USED = "Cet émoji est déjà utilisé par une autre formation."
    """Emoji already in use by another formation."""

    DRAFT_FULL = (
        "Le brouillon compte déjà 20 sessions : Discord n'accepte pas plus de 20 réactions sur un message. "
        "Retire une session dans `/fm brouillon` avec **Retirer**, ou garde-la pour l'annonce suivante."
    )
    """The draft holds as many sessions as an announcement can carry reactions for (``MAX_SESSIONS``)."""

    INVALID_DATETIME = "Date/heure invalides. Format attendu: `DD/MM/YYYY HH:MM` (ex: `15/12/2024 18:30`)."
    """Invalid date and time provided."""

    PAST_DATETIME = "Date/heure dans le passé. La formation doit commencer dans le futur."
    """Start date and time already passed."""

    INVALID_DURATION_SEATS_FORMAT = "Durée/Places invalides. Format attendu: `durée - places` (ex: `2h - 10`)."
    """Invalid duration and seats provided."""

    INVALID_MESSAGE_ID = "ID ou lien de message invalide."
    """Invalid message id or link provided."""

    INVALID_DURATION = "Durée invalide. Format attendu: durée en string (ex: `2h30`, `15 minutes`, ...)."
    """Invalid duration format provided."""

    INVALID_SEATS = "Nombre de places invalide. Veuillez fournir un entier positif compris entre 1 et 500."
    """Invalid seats number provided."""

    DRAFT_EMPTY = "Le brouillon ne contient aucune formation. Utilise `/fm add` pour en ajouter une."
    """Draft contains no formations."""

    MSG_NO_DRAFT = "Aucun brouillon n'est enregistré."
    """No message draft present."""

    MSG_DRAFT_EMPTY = "Aucun brouillon ou contenu vide."
    """Draft is empty or missing content."""

    MSG_NO_TRACKED = "Aucun suivi trouvé pour ce message."
    """Tracked message not found."""

    MSG_NO_REACTIONS_SOURCE = "Aucune réaction préliée trouvée sur le message source fourni."
    """No reactions found to copy from source message."""

    MSG_NO_TRACKED_AVAILABLE = "Aucun message suivi trouvé."
    """No tracked message available."""

    MSG_NO_REACTION_HISTORY = "Aucune réaction enregistrée pour ce message."
    """No reaction history for message."""

    MSG_NO_ACTION_FOR_EMOJI = "Aucune action trouvée pour cet émoji et type."
    """No action matched for emoji and action type."""

    NO_PUBLISHED_MESSAGE = "Aucun message publié enregistré et aucun ID fourni."
    """No published message recorded and no ID provided."""

    INCONSISTENT_PUBLISHED_DATA = "Données de message publié incohérentes."
    """Published message data is inconsistent."""

    # Self-role errors
    SELF_ROLE_NOT_TRACKED = "Ce message n'est pas un message de rôles. Utilise `/roles list` pour les retrouver."
    """Message is not a self-role message."""

    SELF_ROLE_MESSAGE_GONE = "Le message de rôles est introuvable (supprimé ou salon inaccessible)."
    """Self-role message could not be fetched."""

    SELF_ROLE_INACTIVE = "Ce message de rôles n'est plus actif."
    """Button clicked on a message that is no longer managed."""

    # Generic errors
    EXPIRED_VIEW_MESSAGE = "Cette vue n'est plus valide. Merci de relancer la commande."
    """Expired view message."""

    GENERIC_ERROR = "Une erreur est survenue lors de {operation}."
    """Generic error message."""

    PUBLISH_NOT_SAVED = (
        "Publication annulée : l'enregistrement a échoué et le message a été retiré du salon. "
        "Le brouillon est intact, réessaie plus tard."
    )
    """The database refused a post: it was deleted."""

    PUBLISH_NOT_SAVED_STILL_UP = (
        "L'enregistrement a échoué et le message n'a pas pu être retiré du salon : supprime-le à la main, "
        "ses réactions ne comptent pas. Le brouillon est intact, réessaie plus tard."
    )
    """The database refused a post and Discord refused to delete it."""

    HTTP_ERROR = "Erreur HTTP lors de {operation}."
    """HTTP error during operation."""
