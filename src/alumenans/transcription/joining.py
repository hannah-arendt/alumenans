"""Joining the tables of two chunks that overlap.

Two neighboring chunks have both heard their overlap, so the speech model
gives two tables for it. The table of the recording takes the frames of the
overlap from the earlier chunk up to one place and from the later chunk
after it. `switch` finds that place.

The two tables cannot be compared frame by frame at the same time. Near an
edge of its input the model writes its pieces toward the inside of the
input, so in an overlap the earlier chunk writes a word some frames before
the later chunk does. A switch at one frame of the recording could then
write a word twice, or not at all. So the frames of the two tables are
aligned first, like in Dynamic Time Warping, and the switch is made at a
place where the two tables are at the same point of what they write.

The rule uses nothing but the two tables: no reading of them, no words and
nothing of the language. So the table of a recording does not depend on how
it is read afterwards.
"""

from __future__ import annotations

import numpy as np

# A frame counts as blank if its table gives the blank at least this
# probability.
SURE_BLANK = 0.9
# How much more than the best alignment of the overlap an alignment that
# passes through the place of the switch may cost.
SLACK = 0.25
# The switch is made near this share of the overlap. It is past the
# middle because the start of a chunk is its worse end: the model has not
# heard what came before it.
TARGET = 2 / 3


def switch(earlier: np.ndarray, later: np.ndarray, blank: int, band: int) -> tuple[int, int]:
    """Finds where to pass from the table of one chunk to the table of the
    next. `earlier` and `later` are the rows that the two tables have for
    the frames of the overlap, with a column of log-probabilities for
    every piece, and `blank` is the column of the blank. Two frames are
    paired only if they are at most `band` frames apart.

    Returns two rows. The earlier table is kept up to the first, not
    including it, and the later table is kept from the second. The second
    is the same row or a later one, and the frames between them are blank
    in the table of the recording.

    A place is good if what the earlier table has before it and what the
    later table has before it align as cheaply as in the best alignment of
    the whole overlap, and what the two have after it does too. Where the
    tables meet, the last frame that is kept of the earlier one or the
    first that is kept of the later one has to be blank: a piece that both
    tables hold for several frames aligns well when it is cut in two, and
    the table of the recording would then write it twice. Of the good
    places, the one nearest to TARGET is taken, and the middle of the
    overlap if there is none."""

    size = len(earlier)
    ours = np.exp(earlier.astype(np.float64))
    theirs = np.exp(later.astype(np.float64))
    # Leaving a frame out costs the probability that it is not blank, so a
    # blank frame costs nothing and the two tables may write the same
    # pieces some frames apart.
    skip_ours, skip_theirs = 1 - ours[:, blank], 1 - theirs[:, blank]
    # Two frames are alike by the cosine of their probabilities, and
    # pairing them costs one minus that.
    ours /= np.linalg.norm(ours, axis=1, keepdims=True)
    theirs /= np.linalg.norm(theirs, axis=1, keepdims=True)
    pair = 1 - ours @ theirs.T
    before = _aligned(pair.tolist(), skip_ours.tolist(), skip_theirs.tolist(), band)
    after = _aligned(pair[::-1, ::-1].tolist(), skip_ours[::-1].tolist(), skip_theirs[::-1].tolist(), band)
    best = before[size][size]
    places = [
        (abs(enter - TARGET * size), enter - leave, leave, enter)
        for leave in range(1, size)
        for enter in range(leave, min(size - 1, leave + band) + 1)
        if (skip_theirs[enter] <= 1 - SURE_BLANK or skip_ours[leave - 1] <= 1 - SURE_BLANK)
        and before[leave][enter] + after[size - leave][size - enter] <= best + SLACK
    ]
    if not places:
        return size // 2, size // 2
    _, _, leave, enter = min(places)
    return leave, enter


def _aligned(pair: list[list[float]], skip_ours: list[float], skip_theirs: list[float], band: int) -> list[list[float]]:
    """Returns what the cheapest alignment of the first `i` frames of one
    table with the first `j` frames of the other costs, for every `i` and
    `j` that are at most `band` apart.

    A step of an alignment takes one frame of each table and pairs them,
    or it takes one frame of one table. That frame is then left out, or it
    is paired with the last frame of the other table, which is how a piece
    that one table holds for longer is paired. `pair[i][j]` is the cost of
    pairing two frames, and the two other lists have the cost of leaving a
    frame out."""

    size, infinite = len(pair), float("inf")
    total = [[infinite] * (size + 1) for _ in range(size + 1)]
    total[0][0] = 0.0
    for i in range(size + 1):
        row, above = total[i], total[i - 1] if i else None
        for j in range(max(0, i - band), min(size, i + band) + 1):
            if i == 0 and j == 0:
                continue
            paired = pair[i - 1][j - 1] if i and j else infinite
            row[j] = min(
                above[j - 1] + paired if i and j else infinite,
                above[j] + min(skip_ours[i - 1], paired) if i else infinite,
                row[j - 1] + min(skip_theirs[j - 1], paired) if j else infinite,
            )
    return total
