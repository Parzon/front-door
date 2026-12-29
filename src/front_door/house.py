"""Everything that the service and the command line share: the file, and what is kept in it."""

from front_door.owner import Owner
from front_door.passkeys import Passkeys, forget_passkeys
from front_door.record import Record
from front_door.sessions import Sessions
from front_door.settings import Settings
from front_door.store import Store
from front_door.tries import Tries


class House:
    """The door's memory, opened for one public name."""

    def __init__(self, settings: Settings, now: float) -> None:
        """Open it. When the name in the settings is another one than before, all sessions end and the passkeys go:
        they belong to the old name. The password stays. Raises StoreError."""
        self.settings = settings
        self.store = Store(settings.data)
        self.record = Record(self.store)
        self.owner = Owner(self.store)
        self.sessions = Sessions(self.store)
        self.tries = Tries(self.store, self.record)
        with self.store.change():
            before = self.owner.name()
            if before != settings.origin:
                self.owner.set_name(settings.origin)
                if before:
                    self.sessions.end_all()
                    forget_passkeys(self.store)
                    self.record.add("renamed", now)
            self.passkeys = Passkeys(
                self.store, settings.origin, settings.name, self.owner.secret(), self.owner.handle()
            )

    def begin_set_up(self, now: float) -> str:
        """Begin anew: nobody is inside any more, no password and no key counts, and the code that is returned opens
        the set-up for half an hour, once."""
        with self.store.change():
            self.sessions.end_all()
            forget_passkeys(self.store)
            self.owner.forget_password()
            self.record.add("set-up-begun", now)
            return self.owner.begin_set_up(now)

    def close(self) -> None:
        """Close the file."""
        self.store.close()
