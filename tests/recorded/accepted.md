# Accepted differences

What a recorded run does is not to change while the source is moved and divided: `tools/recorded.sh compare` ends in
`RECORDINGS AGREE`. A fault of Tureen's that is mended meanwhile may change a request, an answer, an event or a row. It is the one
reason for a recording that is another, and each such mend has an entry here.

**The base** is the commit that ends WP-560. Its source is that of `ed37dfff`, the last commit of step 25's first part, which has no
recorder; the base has both. Its hash is entered here once it is known: *not yet*.

**How an entry is made:**

1. The mend is a commit of its own, with nothing else in it.
2. The recording is made on a copy of the base, with the mends of the list below, in their order, and the new one: so nothing that
   the move of a file changed by mistake comes into the recording with it, and no mend before is lost. The mends change `src/` alone.
   `tests/recorded/reach.py` stays as the base has it, for it names the files as they stood there; scenes that were added since may be
   brought in. Then `tools/recorded.sh record FOLDER` in that copy.
3. `tools/recorded.sh compare FOLDER` says what the mend changes. It is read line by line: each is the mend's, or it is a fault.
4. The new recording takes the place of the one in `recording/`, in the same commit as its entry: the mend's commit, the scenes, and
   what it changes, in a sentence or two.

The data folder (`folder.tar.xz`) is the base's and is not made again.

Whatever else differs is a fault of the work at hand.

## The list

None yet.
