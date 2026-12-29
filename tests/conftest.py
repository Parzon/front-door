"""A whole door on a free port, with a clock that the test moves and a stand-in for the service behind it."""

import importlib.util
import os
import sys
from pathlib import Path

if importlib.util.find_spec("fido2") is None and not os.environ.get("GITHUB_ACTIONS"):
    sys.stderr.write("fido2 is not here, so only the pure parts are tested. The whole check needs uv.\n")
    PURE = {"test_head.py", "test_limits.py", "test_settings.py", "test_visitor.py"}
    collect_ignore = [file.name for file in Path(__file__).parent.glob("test_*.py") if file.name not in PURE]
else:
    import pytest
    from door import Running, Standin

    from front_door import password

    @pytest.fixture(autouse=True)
    def cheap_hash(monkeypatch):
        """The real hash takes a third of a second on purpose."""
        monkeypatch.setattr(password, "_N", 16)
        monkeypatch.setattr(password, "_NOBODY", password._NOBODY.replace(b"$131072$", b"$16$"))

    @pytest.fixture
    def standin():
        service = Standin()
        yield service
        service.close()

    @pytest.fixture
    def door(tmp_path, standin):
        running = Running(tmp_path / "data", standin.port)
        yield running
        running.close()
