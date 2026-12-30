"""Why a WebSocket of a run on a ChatGPT plan opens or closes, as the daemon's log says it and nothing else does
(`chatgpt_lines`). Apart, and without an import, since the sign-ins and the provider give a reason too and are below the
connections. English, and not translated."""

# Why one opens, and why the one before it closes.
NEW, FOUND_CLOSED, AGED, RENEWED = 'new', 'found closed', 'past 55 minutes', 'token renewed'
REFUSED_AGE = 'refused as past its 60 minutes'
# What ended with it.
RUN_ENDED, AGENT_ENDED, SESSION_DELETED = 'the run ended', 'the sub-agent ended', 'the session was deleted'
STOP, LEFT, ENDING = 'Stop', 'its window or command has gone', 'Tureen ends'
SIGNED_IN, SIGNED_OUT = 'the sign-in changed', 'Sign Out'
HOST_CHANGED, HOST_DELETED = 'the host changed', 'the host was deleted'
# Of one reply.
CANCELLED, UNREAD, SILENT = 'the reply was stopped', 'the reply was not read to its end', 'no answer in time'
CROWDED, HTTP = 'too many at rest', 'the run goes on over HTTP'
# Of one at rest.
RESTED, REPLACED = 'its rest is over', 'a later run of the session left another'
