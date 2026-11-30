"""The token check flags a server key that Emby rejects."""

import queue

import pytest
import requests

import tautullby
from tautullby import http_handler
from tautullby import emby_accounts
from tautullby import webserve

BAD = "bad-token"


class Reply:
    def __init__(self, status_code=200):
        self.status_code = status_code
        self.content = b'{"Id": "server"}'
        self.headers = {}

    def json(self):
        return {'Id': 'server'}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.exceptions.HTTPError("%s Client Error" % self.status_code)


@pytest.fixture
def env(app_config, monkeypatch):
    app_config.PMS_TOKEN = BAD
    monkeypatch.setattr(tautullby, "EMBY_ACCOUNTS_BAD_TOKEN", None)
    monkeypatch.setattr(tautullby.session, "get_session_user_id", lambda: None)
    notify_queue = queue.Queue()
    monkeypatch.setattr(tautullby, "NOTIFY_QUEUE", notify_queue)
    sent = []

    def fake_request(method, url, **kwargs):
        sent.append((url, kwargs["headers"].get("X-Emby-Token")))
        return Reply(env.status)

    env.status = 200
    monkeypatch.setattr(http_handler._session, "request", fake_request)
    env.sent = sent
    env.queue = notify_queue
    return env


def flag(token=BAD):
    tautullby.EMBY_ACCOUNTS_BAD_TOKEN = token


def set_ping(monkeypatch, result):
    monkeypatch.setattr(emby_accounts.EmbyAccounts, "check_token", lambda self: result)


def test_false_sets_flag_and_queues_notification(env, monkeypatch):
    set_ping(monkeypatch, False)
    emby_accounts.notify_token_expired()
    assert tautullby.EMBY_ACCOUNTS_BAD_TOKEN == BAD
    assert tautullby.emby_accounts_token_is_bad()
    assert env.queue.get_nowait() == {"notify_action": "on_tokenexpired"}


def test_true_clears_flag_and_queues_nothing(env, monkeypatch):
    flag()
    set_ping(monkeypatch, True)
    emby_accounts.notify_token_expired()
    assert tautullby.EMBY_ACCOUNTS_BAD_TOKEN is None
    assert env.queue.empty()


def test_none_leaves_flag_as_it_is(env, monkeypatch):
    flag()
    set_ping(monkeypatch, None)
    emby_accounts.notify_token_expired()
    assert tautullby.EMBY_ACCOUNTS_BAD_TOKEN == BAD
    assert env.queue.empty()
    tautullby.EMBY_ACCOUNTS_BAD_TOKEN = None
    emby_accounts.notify_token_expired()
    assert tautullby.EMBY_ACCOUNTS_BAD_TOKEN is None


def test_ping_401_flags_the_token_that_was_checked(env):
    env.status = 401
    tautullby.CONFIG.PMS_TOKEN = BAD
    emby_accounts.notify_token_expired()
    assert tautullby.EMBY_ACCOUNTS_BAD_TOKEN == BAD


def test_new_token_clears_flag(env, app_config):
    flag()
    assert tautullby.emby_accounts_token_is_bad()
    app_config.PMS_TOKEN = "new-token"
    assert not tautullby.emby_accounts_token_is_bad()


def test_empty_token_is_never_flagged(env, app_config):
    app_config.PMS_TOKEN = ""
    flag("")
    assert not tautullby.emby_accounts_token_is_bad()


def test_check_token_clears_flag_after_a_good_ping(env):
    flag()
    emby_accounts.notify_token_expired()
    assert tautullby.EMBY_ACCOUNTS_BAD_TOKEN is None


def test_check_pms_token_answers_401_for_a_bad_token(env, monkeypatch):
    import cherrypy
    env.status = 401
    monkeypatch.setattr(cherrypy.response, "status", 200, raising=False)
    webserve.WebInterface().check_pms_token()
    assert cherrypy.response.status == 401
    assert tautullby.EMBY_ACCOUNTS_BAD_TOKEN == BAD
