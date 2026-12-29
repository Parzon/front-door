"""How many tries, how long a pause, how many requests in a while. Pure: the time comes from outside."""

from collections import OrderedDict

TRIES_BEFORE_PAUSE = 5
FIRST_PAUSE_SECONDS = 15 * 60
LONGEST_PAUSE_SECONDS = 7 * 24 * 3600
TRIES_OF_ALL_PER_HOUR = 30
CLOSED_SECONDS = 3600


def pause_seconds(pauses_before: int) -> int:
    """The pause after five wrong tries: 15 minutes, 1 hour, 4 hours, 16 hours, 64 hours, then a week."""
    return min(FIRST_PAUSE_SECONDS * 4 ** min(pauses_before, 10), LONGEST_PAUSE_SECONDS)


class Allowance:
    """So many requests at once, and so many more in each second, for each key. In memory only: a restart fills it.

    It remembers `most_keys` and forgets the one that was quiet for the longest time first.
    """

    def __init__(self, at_once: int, per_second: float, most_keys: int = 10_000) -> None:
        self._at_once, self._per_second, self._most_keys = at_once, per_second, most_keys
        self._left: OrderedDict[str, tuple[float, float]] = OrderedDict()

    def take(self, key: str, now: float) -> bool:
        """Whether `key` may make one more request at `now`."""
        left, since = self._left.pop(key, (float(self._at_once), now))
        left = min(self._at_once, left + max(0.0, now - since) * self._per_second)
        allowed = left >= 1
        self._left[key] = (left - 1 if allowed else left, now)
        if len(self._left) > self._most_keys:
            self._left.popitem(last=False)
        return allowed
