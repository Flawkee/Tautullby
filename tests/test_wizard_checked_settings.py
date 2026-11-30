import re
from pathlib import Path

import pytest

import tautullby
from tautullby import activity_pinger, config, logger, emby_accounts, webserve, webstart

WELCOME = Path(__file__).resolve().parent.parent / "data/interfaces/default/welcome.html"

UNSHOWN_KEYS = sorted(config.CHECKED_SETTINGS)


@pytest.fixture
def web(app_config, monkeypatch):
    class Quiet:
        def __init__(self, *args, **kwargs):
            pass

        def start(self):
            pass

    monkeypatch.setattr(logger, "initLogger", lambda **kw: None)
    monkeypatch.setattr(tautullby, "initialize_scheduler", lambda: None)
    monkeypatch.setattr(webstart, "restart", lambda: None)
    monkeypatch.setattr(activity_pinger, "connect_server", lambda **kw: None)
    monkeypatch.setattr(emby_accounts, "get_server_resources", lambda **kw: None)
    monkeypatch.setattr(webserve.threading, "Thread", Quiet)
    return webserve.WebInterface()


def test_wizard_renders_only_the_assumed_checkboxes():
    html = WELCOME.read_text()
    names = set(re.findall(r'<input[^>]*name="(\w+)"', html))
    assert not {k.lower() for k in UNSHOWN_KEYS} & names


def test_first_run_keeps_unshown_checked_settings(web, app_config):
    before = {k: getattr(app_config, k) for k in UNSHOWN_KEYS}
    assert any(before.values())

    web.configUpdate(first_run="1", http_username="admin", http_password="pw", pms_port="32400")

    assert {k: getattr(app_config, k) for k in UNSHOWN_KEYS} == before
    assert app_config.FIRST_RUN_COMPLETE == 1
    assert app_config.NOTIFY_UPLOAD_POSTERS == 2


def test_first_run_saves_public_newsletter_settings(web, app_config):
    web.configUpdate(first_run='1', http_username='admin', http_password='pw',
                     http_base_url=' https://reports.example.org/reports ', notify_upload_posters='4',
                     pms_web_url='https://emby.example.org/web/index.html')
    assert app_config.HTTP_BASE_URL == 'https://reports.example.org/reports'
    assert app_config.PMS_WEB_URL == 'https://emby.example.org/web/index.html'
    assert app_config.NOTIFY_UPLOAD_POSTERS == 4


def test_first_run_rejects_invalid_public_url(web, app_config):
    result = web.configUpdate(first_run='1', http_username='admin', http_password='pw',
                              http_base_url='https://reports.example.org:bad/')
    assert result['result'] == 'error'
    assert not app_config.FIRST_RUN_COMPLETE


def test_normal_save_zeroes_missing_checked_settings(web, app_config):
    assert app_config.API_ENABLED == 1

    web.configUpdate(http_port="8181")

    assert all(getattr(app_config, k) == 0 for k in config.CHECKED_SETTINGS)


def test_normal_save_without_the_login_ip_box_turns_it_off(web, app_config):
    app_config.LOG_LOGIN_IP = 1

    web.configUpdate(http_port="8181")

    assert app_config.LOG_LOGIN_IP == 0
