"""set_startup writes the launch agent plist when tautullby.ARGS is None.

Tautullby leaves ARGS unset when it starts without command line arguments.
"""

import plistlib
import sys

import pytest

import tautullby
from tautullby import macos


@pytest.fixture
def launch_agent(app_config, tmp_path, monkeypatch):
    monkeypatch.setattr(tautullby, "MAC_SYS_TRAY_ICON", None)
    monkeypatch.setattr(tautullby, "INSTALL_TYPE", "source")
    monkeypatch.setattr(tautullby, "FROZEN", False)
    monkeypatch.setattr(tautullby, "FULL_PATH", "/opt/Tautullby/Tautullby.py")
    monkeypatch.setattr(macos.os.path, "expanduser", lambda path: str(tmp_path))
    app_config.LAUNCH_STARTUP = 1
    return tmp_path / "Library/LaunchAgents/com.Tautullby.Tautullby.plist"


@pytest.mark.parametrize("args, expected", [
    (None, []),
    (["--nolaunch", "--port", "8282"], ["--port", "8282"]),
])
def test_startup_plist_program_arguments(launch_agent, monkeypatch, args, expected):
    monkeypatch.setattr(tautullby, "ARGS", args)

    assert macos.set_startup() is True

    with open(launch_agent, "rb") as f:
        assert plistlib.load(f)["ProgramArguments"] == [sys.executable, "/opt/Tautullby/Tautullby.py"] + expected
