"""API2 handlers borrowed from WebInterface run with an API2 instance as self.

helpers.addtoapi copies the handler onto API2. A self call to a helper that
only WebInterface has raised AttributeError, and /api/v2 answered 500.
"""

import ast
import inspect
import json
import textwrap

import cherrypy
import pytest

from tautullby import emby_accounts, pmsconnect
from tautullby import webserve  # noqa: F401  (registers the handlers on API2)
from tautullby.api2 import API2

URL = "http://img.invalid/avatar.png"


@pytest.fixture
def api(app_db, app_config, tmp_path):
    app_config.API_ENABLED = 1
    app_config.API_KEY = "a" * 32
    app_config.CACHE_DIR = str(tmp_path)
    app_config.CACHE_IMAGES = 0

    def run(**kwargs):
        out = API2()._api_run(apikey=app_config.API_KEY, **kwargs)
        return cherrypy.response.status, out
    return run


def test_image_proxy_serves_a_stored_http_image(api, app_db, monkeypatch):
    app_db.upsert("users", {"user_id": 1}, {"username": "u", "thumb": URL})
    monkeypatch.setattr(pmsconnect.PmsConnect, "get_image", lambda self, **kwargs: (b"image", "image/png"))

    assert api(cmd="pms_image_proxy", img=URL) == (200, b"image")


def test_image_proxy_serves_the_fallback_image(api, monkeypatch):
    requests = []

    def get_image(self, **kwargs):
        requests.append(kwargs)
        if kwargs["img"] == "/library/metadata/6/thumb":
            return b"fallback", "image/png"

    monkeypatch.setattr(pmsconnect.PmsConnect, "get_image", get_image)

    assert api(cmd="pms_image_proxy", img="/library/metadata/5/thumb", fallback="/library/metadata/6/thumb",
               width="300", img_format="jpg", refresh="1", clip="1") == (200, b"fallback")
    first, fallback = requests
    assert fallback == dict(first, img="/library/metadata/6/thumb")
    assert (fallback["width"], fallback["img_format"], fallback["refresh"], fallback["clip"]) == ("300", "jpg", True, True)


@pytest.mark.parametrize("return_hash", ["0", "false", "no"])
def test_image_proxy_with_return_hash_off_serves_the_image(api, monkeypatch, return_hash):
    monkeypatch.setattr(pmsconnect.PmsConnect, "get_image", lambda self, **kwargs: (b"image", "image/png"))

    assert api(cmd="pms_image_proxy", img="/library/metadata/5/thumb", return_hash=return_hash) == (200, b"image")


def test_image_proxy_with_return_hash_on_answers_the_hash(api):
    status, out = api(cmd="pms_image_proxy", img="/library/metadata/5/thumb", return_hash="true")

    assert status == 200
    assert json.loads(out)["response"]["data"]["img_hash"]


def test_get_server_id_returns_the_server_url(api, monkeypatch):
    from tautullby.emby import EmbyClient

    requests = []

    def get_info(client, path):
        requests.append((client.api_url, path, client.token))
        return {"Id": "abc"}

    monkeypatch.setattr(EmbyClient, "_get", get_info)
    status, out = api(cmd="get_server_id", hostname="1.2.3.4", port="8920", ssl="1", manual="0", get_url=1)

    assert status == 200
    assert json.loads(out)["response"]["data"] == {"identifier": "abc", "url": "https://1.2.3.4:8920", "ws": None}
    assert requests == [("https://1.2.3.4:8920/emby", "/System/Info/Public", "")]


@pytest.mark.parametrize("ssl, scheme", [("true", "https"), ("1", "https"), ("false", "http"), ("0", "http")])
def test_get_server_id_reads_ssl_as_a_bool(api, monkeypatch, ssl, scheme):
    from tautullby.emby import EmbyClient

    monkeypatch.setattr(EmbyClient, "_get", lambda self, path: {"Id": "abc"})
    status, out = api(cmd="get_server_id", hostname="1.2.3.4", port="8096", ssl=ssl, manual="0", get_url=1)
    assert status == 200
    assert json.loads(out)["response"]["data"]["url"] == scheme + "://1.2.3.4:8096"


def test_borrowed_handlers_use_only_api2_attributes():
    api = API2()
    missing = []
    for name in dir(API2):
        function = getattr(API2, name)
        if not inspect.isfunction(function) or function.__qualname__.startswith("API2."):
            continue
        tree = ast.parse(textwrap.dedent(inspect.getsource(function)))
        missing += ["%s: self.%s" % (name, node.attr) for node in ast.walk(tree)
                    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
                    and node.value.id == "self" and not hasattr(api, node.attr)]

    assert missing == []
