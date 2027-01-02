#!/bin/sh
# Play a fixed set of runs against a scripted host and write down all that came of them; compare two such recordings.
# usage: recorded.sh record FOLDER [SCENE…]     play the scenes, or those named, and write the recording into FOLDER
#        recorded.sh record kept                the same in place of the kept one, tests/recorded/recording: see accepted.md there
#        recorded.sh compare [NEW [OLD]]        NEW: a recording (default: one made now of this tree); OLD: default, the kept one
#        recorded.sh folder                     make the data folder anew: not done when a recording is made (tests/recorded/folder.py)
# compare says what differs, scene by scene, and ends in RECORDINGS AGREE (0) or RECORDINGS DIFFER (1).
# It records the tree it stands in, in the Flatpak build folder: the tree's own _flatpak, or the one TUREEN_FLATPAK names, for a copy
# of the tree without one. In there are no network but the sandbox's own loopback, no display, no session bus, and a /tmp that is
# empty: nothing of the person's is reached. Three sandboxes at once play the scenes, each scene in processes of its own.
# What is recorded, and what is not: tests/recorded/README.md.
ROOT=$(cd "$(dirname "$0")/.." && pwd)
SANDBOX=${TUREEN_FLATPAK:-$ROOT/_flatpak}
[ -d "$SANDBOX/files" ] || { echo "No Flatpak build folder at $SANDBOX: set TUREEN_FLATPAK to one"; exit 2; }
SANDBOX=$(cd "$SANDBOX" && pwd)
DEPS=$(dirname "$SANDBOX")/_build/step19/deps  # Python modules newer than the build folder's, where the tests use them
KEPT=$ROOT/tests/recorded/recording
WHAT=${1:-}; [ $# -gt 0 ] && shift
OUT=$(mktemp -d /var/tmp/tureen-recorded-XXXXXX) || exit 2
trap 'rm -rf "$OUT"' EXIT
trap 'exit 130' INT TERM

inside() {  # the recorder's command in a sandbox of its own, with a deadline
    timeout "${TUREEN_RUN_TIMEOUT:-1200}" flatpak build --unshare=network --filesystem="$ROOT" --filesystem="$OUT" "$@"
}
run() {
    inside --env=PYTHONPATH="$DEPS" --env=PYTHONDONTWRITEBYTECODE=1 --env=TZ=UTC --env=LC_ALL=C.UTF-8 --env=LANGUAGE=en \
        ${PYTHONHASHSEED:+--env=PYTHONHASHSEED="$PYTHONHASHSEED"} "$SANDBOX" sh -c '
        export HOME=/tmp/home XDG_RUNTIME_DIR=/tmp/run DBUS_SESSION_BUS_ADDRESS=unix:path=/nowhere
        export XDG_DATA_HOME=$HOME/data XDG_CONFIG_HOME=$HOME/config XDG_CACHE_HOME=$HOME/cache XDG_STATE_HOME=$HOME/state
        mkdir -p -m 700 "$HOME" "$XDG_RUNTIME_DIR"; cd / && exec python3 "$@"' sh "$ROOT/tests/recorded/recorded.py" "$@"
}
record() {  # into the folder $1, the scenes named after it, or all
    TO=$1; shift
    mkdir -p "$OUT/parts" "$TO" && TO=$(cd "$TO" && pwd) || return 2
    PIDS=
    for lane in 1 2 3; do
        run lane "$OUT/parts" "$@" & PIDS="$PIDS $!"
    done
    for pid in $PIDS; do wait "$pid"; done
    run gather "$OUT/parts" "$OUT/made" "$@" || return 1
    rm -f "$TO"/*.json && cp "$OUT"/made/*.json "$TO"/
}
folder() { case $1 in /*) echo "$1";; *) echo "$PWD/$1";; esac; }

case $WHAT in
record)
    [ -n "${1:-}" ] || { echo "Name the folder the recording goes to, or say kept to replace the kept one"; exit 2; }
    if [ "$1" = kept ]; then TO=$KEPT; else TO=$(folder "$1"); [ ! "$TO" -ef "$KEPT" ] || { echo "Say kept to replace the kept recording"; exit 2; }; fi; shift
    [ $# -eq 0 ] || [ "$TO" != "$KEPT" ] || { echo "The kept recording holds every scene: give some of them a folder of their own"; exit 2; }
    record "$TO" "$@";;
compare)
    OLD=$(folder "${2:-$KEPT}")
    if [ -n "${1:-}" ]; then NEW=$(folder "$1"); else NEW=$OUT/now; record "$NEW" || exit 2; fi
    for each in "$OLD" "$NEW"; do [ -f "$each/kept.json" ] || { echo "No recording in $each"; exit 2; }; done
    mkdir -p "$OUT/old" "$OUT/new" && cp "$OLD"/*.json "$OUT/old/" && cp "$NEW"/*.json "$OUT/new/" || exit 2
    run compare "$OUT/old" "$OUT/new";;
folder)
    run folder;;
*)
    sed -n '3,7p' "$0" | cut -c3-; exit 2;;
esac
