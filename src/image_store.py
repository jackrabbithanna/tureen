"""What is particular to images in storage: the table version 15 made, and how a session is named.

An image session's runs, prompts, references and images are in the run store; `image_runs` is written no more,
and is kept, unread, until the upgrade that removes the old tables (WP-40).
"""

# Version 15: Image runs; the session is a chat of kind 'image'.
# Its `messages` is today's, which version 17 renames to `legacy_messages`.
MIGRATION = '''
CREATE TABLE image_runs(
    id TEXT PRIMARY KEY REFERENCES messages(uid) ON DELETE CASCADE,
    session_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
    position INTEGER NOT NULL, output_id TEXT REFERENCES messages(uid) ON DELETE SET NULL,
    options TEXT NOT NULL, target TEXT NOT NULL, status TEXT NOT NULL,
    result TEXT, error TEXT, created_at REAL NOT NULL, finished_at REAL,
    UNIQUE(session_id, position));
CREATE INDEX image_runs_output ON image_runs(output_id);
'''


def session_title(prompt):
    """The first line of the first prompt."""
    return next(iter(prompt.strip().splitlines()), '')[:60] or 'Image'
