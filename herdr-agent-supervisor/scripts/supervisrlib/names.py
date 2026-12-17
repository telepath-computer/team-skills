"""Rotating first-name suggestions; selection does not reserve a name."""
from __future__ import annotations

import fcntl
from typing import Callable, Iterable

from . import state

NAME_POOL = (
    "alice", "bob", "carol", "dave", "frank", "grace", "helen", "iris",
    "jack", "kate", "liam", "mary", "nina", "owen", "paul", "rose",
    "sam", "tom", "charlie", "ed", "bill", "adam", "mike", "kyle",
    "john", "ivy", "rachel", "ronnie", "allison", "amy", "andrew",
)
# Vera is reserved and must not be added to the pool.


def next_name(taken_names: Callable[[], Iterable[str]]) -> str:
    """Advance a shared pointer under lock, skipping names in the selected server."""
    root = state.STATE_ROOT
    root.mkdir(parents=True, exist_ok=True)
    pointer = root / "name-pointer"
    # Keep the lock inode separate from the atomically replaced pointer file.
    with (root / "name-pointer.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        start = int(pointer.read_text()) % len(NAME_POOL) if pointer.exists() else 0
        taken = set(taken_names())
        for offset in range(len(NAME_POOL)):
            index = (start + offset) % len(NAME_POOL)
            name = NAME_POOL[index]
            if name not in taken:
                state._atomic_write(pointer, str((index + 1) % len(NAME_POOL)) + "\n")
                return name
        raise ValueError(f"all {len(NAME_POOL)} names are in use in this Herdr session")
