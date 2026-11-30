"""The disable setting refuses the username and password path in check_credentials."""

import pytest
from hashing_passwords import make_hash

from tautullby import config, webauth


@pytest.fixture
def cfg(app_config, monkeypatch):
    app_config.HTTP_USERNAME = "admin"
    app_config.HTTP_PASSWORD = make_hash("secret")
    app_config.ALLOW_TAUTULLBY_LOGIN = 0
    app_config.HTTP_EMBY_ADMIN = 1
    app_config.FIRST_RUN_COMPLETE = 1
    app_config.ALLOW_GUEST_ACCESS = 0
    monkeypatch.setattr(webauth, "emby_user_login", lambda username, password:
                        ({"user_id": 1, "username": username}, "admin") if password == "good" else None)
    return app_config


@pytest.mark.parametrize("admin_login", ["0", "1"])
def test_password_refused_when_setting_takes_effect(cfg, admin_login):
    assert webauth.check_credentials("admin", "secret", admin_login=admin_login) == (False, None, None)


@pytest.mark.parametrize("key, value", [("HTTP_EMBY_ADMIN", 0), ("FIRST_RUN_COMPLETE", 0), ("ALLOW_TAUTULLBY_LOGIN", 1)])
def test_password_accepted_when_a_part_of_the_condition_fails(cfg, key, value):
    setattr(cfg, key, value)
    valid, _, group = webauth.check_credentials("admin", "secret", admin_login="1")
    assert valid and group == "admin"


def test_emby_server_password_still_works(cfg):
    valid, details, group = webauth.check_credentials(username="emby", password="good", emby_login="1")
    assert valid and details["username"] == "emby" and group == "admin"
    assert webauth.check_credentials(username="emby", password="bad", emby_login="1") == (False, None, None)


def test_setting_is_on_by_default_and_a_checked_setting(tmp_path):
    cfg = config.Config(str(tmp_path / "config.ini"))
    assert cfg.ALLOW_TAUTULLBY_LOGIN == 1
    assert "ALLOW_TAUTULLBY_LOGIN" in config.CHECKED_SETTINGS
