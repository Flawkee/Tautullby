import pytest

import tautullby
from tautullby import common, versioncheck


@pytest.fixture
def updates(app_config, monkeypatch, tmp_path):
    app_config.CACHE_DIR = str(tmp_path)
    monkeypatch.setattr(tautullby, 'CURRENT_VERSION', 'installed')
    monkeypatch.setattr(tautullby, 'INSTALL_TYPE', 'git')
    monkeypatch.setattr(common, 'RELEASE', '2026.1129.1600')
    monkeypatch.setattr(versioncheck, 'checked_out_branch', lambda: app_config.GIT_BRANCH)
    for flag in ('DOCKER', 'SNAP', 'FLATPAK', 'FROZEN'):
        monkeypatch.setattr(tautullby, flag, False)
    calls = []
    releases = [
        {'tag_name': '2026.1130.2201-nightly', 'target_commitish': 'nightly', 'prerelease': True},
        {'tag_name': '2026.1130.2150', 'target_commitish': 'main', 'prerelease': False},
    ]

    def request_json(url, **kwargs):
        calls.append(url)
        if '/commits/' in url:
            return {'sha': url.rsplit('/', 1)[-1] + '-commit'}
        if '/compare/' in url:
            return {'status': 'ahead', 'ahead_by': 1}
        if url.endswith('/releases'):
            return releases
        raise AssertionError(url)

    monkeypatch.setattr(versioncheck.request, 'request_json', request_json)
    return calls, releases


def test_manual_checks_follow_the_selected_branch_and_its_release(app_config, updates):
    calls, _ = updates
    assert app_config.GIT_BRANCH == 'main'
    versioncheck.check_update(use_cache=True)
    assert tautullby.LATEST_RELEASE == '2026.1130.2150'
    assert tautullby.UPDATE_AVAILABLE == 'release'

    app_config.GIT_BRANCH = 'nightly'
    versioncheck.check_update(use_cache=True)
    assert tautullby.LATEST_RELEASE == '2026.1130.2201-nightly'
    assert tautullby.UPDATE_AVAILABLE == 'release'
    assert [url.rsplit('/', 1)[-1] for url in calls if '/commits/' in url] == ['main', 'nightly']


def test_automatic_update_uses_branch_commits_before_a_release(app_config, updates, monkeypatch):
    _, releases = updates
    releases.clear()
    app_config.TAUTULLBY_AUTO_UPDATE = 1
    shutdowns = []
    monkeypatch.setattr(tautullby, 'shutdown', lambda **kwargs: shutdowns.append(kwargs))
    versioncheck.check_update(scheduler=True)
    assert tautullby.UPDATE_AVAILABLE == 'commit'
    assert shutdowns == [{'restart': True, 'update': True}]

    shutdowns.clear()
    monkeypatch.setattr(versioncheck, 'checked_out_branch', lambda: 'nightly')
    versioncheck.check_update(scheduler=True)
    assert shutdowns == []
