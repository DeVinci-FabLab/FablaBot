-- A message whose buttons let members take roles themselves (/roles). It holds no member.
CREATE TABLE self_role_message (
    message_id INTEGER PRIMARY KEY,
    guild_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    title TEXT NOT NULL CHECK (length(title) BETWEEN 1 AND 256),
    description TEXT CHECK (description IS NULL OR length(description) <= 2000),
    mode TEXT NOT NULL CHECK (mode IN ('normal', 'unique')),
    duration_days INTEGER CHECK (duration_days IS NULL OR duration_days BETWEEN 1 AND 365)
) STRICT;

CREATE INDEX self_role_message_guild ON self_role_message (guild_id);

-- The roles a message offers, one button each, in display order.
CREATE TABLE self_role_option (
    message_id INTEGER NOT NULL REFERENCES self_role_message (message_id) ON DELETE CASCADE,
    position INTEGER NOT NULL CHECK (position >= 0),
    role_id INTEGER NOT NULL,
    PRIMARY KEY (message_id, position),
    UNIQUE (message_id, role_id)
) STRICT;

-- Roles taken for a limited time, to take back once expires_at is past.
CREATE TABLE self_role_expiry (
    guild_id INTEGER NOT NULL,
    member_id INTEGER NOT NULL,
    role_id INTEGER NOT NULL,
    expires_at TEXT NOT NULL,
    PRIMARY KEY (guild_id, member_id, role_id)
) STRICT;

-- History of the roles taken and dropped through /roles, by ID only: no name or pseudo.
CREATE TABLE self_role_event (
    id INTEGER PRIMARY KEY,
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    role_id INTEGER NOT NULL,
    action TEXT NOT NULL CHECK (action IN ('add', 'remove', 'replace', 'expire')),
    ts_iso TEXT NOT NULL
) STRICT;

CREATE INDEX self_role_event_member ON self_role_event (guild_id, user_id);
