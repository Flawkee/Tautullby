import os
import sys
import time

# Pin timezone before anything else touches it.
os.environ["TZ"] = "UTC"
if hasattr(time, "tzset"):
    time.tzset()
elif sys.platform == "win32":
    # Windows has no time.tzset. The C runtime reads TZ again in _tzset.
    import ctypes
    ctypes.cdll.ucrtbase._tzset()

import pytest

import tautullby
import tautullby.config
import tautullby.database
import tautullby.logger
import tautullby.session


@pytest.fixture(scope="session", autouse=True)
def quiet_logger():
    # initLogger() calls initHooks(), which replaces sys.excepthook and wraps
    # threading.Thread.__init__ process-wide. Calling it more than once stacks
    # the wrapper, so this must run exactly once per test session.
    tautullby.logger.initLogger(console=False, log_dir=False, verbose=False)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    import socket

    def blocked_connect(*args, **kwargs):
        raise RuntimeError("network access blocked in tests")

    monkeypatch.setattr(socket.socket, "connect", blocked_connect)


@pytest.fixture(autouse=True)
def tautullby_globals():
    config = tautullby.CONFIG
    data_dir = tautullby.DATA_DIR
    db_file = tautullby.DB_FILE
    try:
        yield
    finally:
        tautullby.CONFIG = config
        tautullby.DATA_DIR = data_dir
        tautullby.DB_FILE = db_file


@pytest.fixture
def app_config(tmp_path, monkeypatch):
    config = tautullby.config.Config(str(tmp_path / "config.ini"))
    monkeypatch.setattr(tautullby, "CONFIG", config)
    yield config


@pytest.fixture
def app_db(tmp_path, app_config, monkeypatch):
    monkeypatch.setattr(tautullby, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(tautullby, "DB_FILE", str(tmp_path / "tautullby.db"))
    monkeypatch.setattr(tautullby.database, "FILENAME", "tautullby.db")
    monkeypatch.setattr(tautullby.session, "get_session_user_id", lambda: None)
    monkeypatch.setattr(tautullby.session, "friendly_name_to_username", lambda list_of_dicts: list_of_dicts)

    # The cached section types belong to the previous test's database.
    from tautullby import libraries
    monkeypatch.setitem(libraries._LIBRARY_TYPES_CACHE, "types", None)

    # The cached history totals belong to the previous test's database.
    tautullby.database.bump_history_version()

    tautullby.dbcheck()

    yield tautullby.database.MonitorDatabase()
