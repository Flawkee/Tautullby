import cherrypy
import pytest

import tautullby
import tautullby.config
from tautullby import versioncheck, webserve


@pytest.fixture
def flatpak(monkeypatch):
    for name, value in (('FLATPAK', True), ('DOCKER', False), ('SNAP', False), ('FROZEN', False)):
        monkeypatch.setattr(tautullby, name, value)
    monkeypatch.setattr(tautullby, 'INSTALL_TYPE', None)
    monkeypatch.setattr(tautullby, 'PROG_DIR', '/app')
    monkeypatch.setattr(versioncheck.os.path, 'isdir', lambda path: False)
    monkeypatch.setattr(versioncheck, 'get_version_from_file', lambda: ('abc123', 'nightly'))


def test_flatpak_install_type(flatpak, app_config):
    assert versioncheck.get_version() == ('abc123', 'origin', 'main')
    assert tautullby.INSTALL_TYPE == 'flatpak'


def test_flatpak_is_off_by_default():
    assert tautullby.FLATPAK is False


def test_flatpak_update_does_nothing(flatpak, monkeypatch):
    monkeypatch.setattr(tautullby, 'INSTALL_TYPE', 'flatpak')
    calls = []
    # Without the guard, update() would take the git branch and call runGit.
    monkeypatch.setattr(versioncheck, 'runGit', lambda *args: calls.append(args))
    monkeypatch.setattr(versioncheck, 'valid_git_refs', lambda: calls.append('refs') or True)
    monkeypatch.setattr(versioncheck, 'download_and_extract', lambda *a, **k: calls.append('dl'), raising=False)

    assert versioncheck.update() is None
    assert calls == []


@pytest.mark.parametrize('same_release, expected', [(False, 'release'), (True, False)])
def test_flatpak_update_is_a_release_never_a_commit(flatpak, monkeypatch, same_release, expected):
    monkeypatch.setattr(versioncheck, 'check_github', lambda **kwargs: None)
    monkeypatch.setattr(tautullby, 'CURRENT_VERSION', 'abc123')
    monkeypatch.setattr(tautullby, 'LATEST_VERSION', 'def456')
    monkeypatch.setattr(tautullby, 'COMMITS_BEHIND', 3)
    monkeypatch.setattr(tautullby, 'LATEST_RELEASE', 'v2.0.0' if same_release else 'v2.1.0')
    monkeypatch.setattr(tautullby.common, 'BRANCH', 'nightly')
    monkeypatch.setattr(tautullby.common, 'RELEASE', 'v2.0.0')
    monkeypatch.setattr(tautullby, 'WIN_SYS_TRAY_ICON', None)
    monkeypatch.setattr(tautullby, 'MAC_SYS_TRAY_ICON', None)

    versioncheck.check_update()

    assert tautullby.UPDATE_AVAILABLE == ('release' if not same_release else False)


@pytest.fixture
def github(flatpak, app_config, monkeypatch):
    commits = [{'sha': 'c1', 'commit': {'message': 'Fix a bug'}},
               {'sha': 'c2', 'commit': {'message': 'Bump version [skip ci]'}},
               {'sha': 'c3', 'commit': {'message': 'Update changelog [skip ci]'}}]
    data = {'version': {'sha': 'c3'}, 'commits': {'ahead_by': 3, 'commits': commits},
            'releases': [{'tag_name': 'v2.1.0', 'prerelease': False, 'target_commitish': 'x'}]}
    app_config.GIT_BRANCH = 'nightly'
    app_config.GIT_TOKEN = ''
    app_config.TAUTULLBY_AUTO_UPDATE = 1
    monkeypatch.setattr(versioncheck, 'github_cache',
                        lambda name, github_data=None, use_cache=True: data[name] if github_data is None else None)
    monkeypatch.setattr(tautullby, 'CURRENT_VERSION', 'abc123')
    shutdowns = []
    monkeypatch.setattr(tautullby, 'shutdown', lambda **kwargs: shutdowns.append(kwargs))
    return shutdowns


def test_flatpak_never_updates_itself(github):
    versioncheck.check_github(scheduler=True)

    assert tautullby.COMMITS_BEHIND > 0
    assert github == []


def test_flatpak_skips_ci_commits_on_nightly(github, caplog):
    with caplog.at_level('DEBUG', logger='tautullby'):
        versioncheck.check_github()

    assert tautullby.COMMITS_BEHIND == 1
    assert tautullby.LATEST_VERSION == 'c1'


@pytest.mark.parametrize('update_available, expected', [('release', 'flatpak'), (False, 'flatpak')])
def test_update_check_reports_flatpak(flatpak, app_config, monkeypatch, update_available, expected):
    monkeypatch.setattr(versioncheck, 'check_update', lambda: None)
    monkeypatch.setattr(tautullby, 'INSTALL_TYPE', 'flatpak')
    monkeypatch.setattr(tautullby, 'UPDATE_AVAILABLE', update_available)

    assert webserve.WebInterface().update_check()['install_type'] == expected


def test_update_endpoint_redirects_flatpak(flatpak, app_config, monkeypatch):
    state = []
    app_config.UPDATE_SHOW_CHANGELOG = 0
    monkeypatch.setattr(tautullby, 'HTTP_ROOT', '/')
    monkeypatch.setattr(webserve.WebInterface, 'do_state_change', lambda self, *a, **k: state.append(a))

    with pytest.raises(cherrypy.HTTPRedirect):
        webserve.WebInterface().update()

    assert state == []
    assert app_config.UPDATE_SHOW_CHANGELOG == 0


def test_config_import_skips_docker_keys_on_flatpak(flatpak, app_config, tmp_path, monkeypatch):
    app_config.GIT_BRANCH = 'nightly'
    app_config.TAUTULLBY_AUTO_UPDATE = 0
    imported = tmp_path / 'import.ini'
    imported.write_text('[General]\ngit_branch = beta\ntautullby_auto_update = 1\nhttp_port = 8182\n[PMS]\n'
                        'pms_name = Imported\n')
    monkeypatch.setattr(tautullby.config, 'set_is_importing', lambda value: None)
    monkeypatch.setattr(tautullby.config, 'set_import_thread', lambda value: None)

    tautullby.config.import_tautullby_config(str(imported))

    assert app_config.GIT_BRANCH == 'nightly'
    assert app_config.TAUTULLBY_AUTO_UPDATE == 0
    assert app_config.PMS_NAME == 'Imported'
