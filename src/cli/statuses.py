"""A command's exit statuses (the command line's table, proposed on 2026-12-01). `tureen daemon` has statuses of its
own, some with the same numbers; they are another program's."""

# Done.
OK = 0
# The request failed: the host, the model, a tool that raised, a reply that does not fit its schema (a `tool` run's
# ending `error`).
FAILED = 1
# Bad arguments, found by the command or by the daemon before a run starts (`invalid`).
USAGE = 2
# Refused: by the policy, by an answer, by nobody being there to ask, or because the command was started by an agent
# (`refused`, `nobody`, `rejected`, `unanswered`).
REFUSED = 3
# A limit was reached (`limit`).
LIMIT = 4
# The background service could not be reached, started or taken over: no runtime folder, another version busy, a
# start that failed.
NO_SERVICE = 5
# Stopped with Ctrl+C. A run stopped by another signal ends with 128 and its number: 143 for SIGTERM (`runner`).
INTERRUPTED = 130
