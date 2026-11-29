"""What is particular to decisions in storage: the table version 14 made, and how a session is named.

A decision's sessions, runs, images and answers are in the run store; `decision_runs` is written no more,
and is kept, unread, until the upgrade that removes the old tables (WP-40).
"""

# Version 14: Decision runs; the session is a chat of kind 'decision'.
# Its `messages` is today's, which version 17 renames to `legacy_messages`.
MIGRATION = '''
CREATE TABLE decision_runs(
    id TEXT PRIMARY KEY REFERENCES messages(uid) ON DELETE CASCADE,
    session_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
    position INTEGER NOT NULL, state_mode TEXT NOT NULL DEFAULT 'text',
    questions TEXT NOT NULL, target TEXT NOT NULL, status TEXT NOT NULL,
    result TEXT, error TEXT, created_at REAL NOT NULL, finished_at REAL,
    UNIQUE(session_id, position));
'''


def session_title(state, mode, questions):
    """The first line of the state, or all of a JSON state on one line; the question names when there is none."""
    words = ' '.join(state.split()) if mode == 'json' else next(iter(state.strip().splitlines()), '')
    return (words or ', '.join(questions))[:60] or 'Decision'
