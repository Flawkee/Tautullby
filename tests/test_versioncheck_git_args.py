import pytest

import tautullby
from tautullby import versioncheck


@pytest.fixture
def git(monkeypatch):
    """Mock runGit. Record every command and answer `remote` with two remotes."""
    calls = []

    def fake_run_git(args):
        calls.append(args)
        return {'remote': 'origin\nupstream', 'branch --show-current': 'nightly'}.get(args, 'ok'), None

    class Config:
        GIT_REMOTE = 'origin'
        GIT_BRANCH = 'nightly'
        GIT_USER = 'Tautullby'
        GIT_REPO = 'Tautullby'

    monkeypatch.setattr(versioncheck, 'runGit', fake_run_git)
    monkeypatch.setattr(tautullby, 'CONFIG', Config(), raising=False)
    monkeypatch.setattr(tautullby, 'INSTALL_TYPE', 'git', raising=False)
    monkeypatch.setattr(versioncheck, 'clean_pyc', lambda: None)
    return calls


def run_all():
    versioncheck.update()
    versioncheck.checkout_git_branch()
    versioncheck.reset_git_install()


def mutating(calls):
    return [c for c in calls if c != 'remote']


@pytest.mark.parametrize('field, value', [
    ('GIT_REMOTE', '--upload-pack=x'),
    ('GIT_BRANCH', '-D'),
    ('GIT_REMOTE', 'origin extra'),
    ('GIT_BRANCH', 'nightly extra'),
    ('GIT_REMOTE', 'origin"x'),
    ('GIT_BRANCH', "nightly'x"),
    ('GIT_BRANCH', ''),
    ('GIT_REMOTE', ''),
    ('GIT_BRANCH', ' -D'),
    ('GIT_REMOTE', ' -x'),
    ('GIT_BRANCH', '.'),
    ('GIT_BRANCH', '..'),
    ('GIT_BRANCH', 'x\n'),
])
def test_bad_name_runs_no_git_command(git, field, value):
    setattr(tautullby.CONFIG, field, value)
    run_all()
    assert git == []


def test_unknown_remote_runs_no_git_command(git):
    tautullby.CONFIG.GIT_REMOTE = 'https://example.invalid/repo.git'
    run_all()
    assert mutating(git) == []

    for remote in ('nosuchremote', 'orig'):
        tautullby.CONFIG.GIT_REMOTE = remote
        run_all()
        assert mutating(git) == []


def test_reset_returns_false_on_bad_value(git):
    tautullby.CONFIG.GIT_BRANCH = '-x'
    assert versioncheck.reset_git_install() is False


def test_valid_values_reach_git_unchanged(git):
    tautullby.CONFIG.GIT_REMOTE = 'upstream'
    tautullby.CONFIG.GIT_BRANCH = 'feature/x-1.2'
    versioncheck.checkout_git_branch()
    assert mutating(git) == [
        'fetch upstream',
        'checkout feature/x-1.2',
        'pull --ff-only upstream feature/x-1.2',
    ]


def test_git_path_is_one_literal_executable(monkeypatch):
    malicious_path = '/bin/sh" -c "id > /tmp/tautullby_rce'
    calls = []

    class Config:
        GIT_PATH = malicious_path

    class Process:
        returncode = 0

        def communicate(self):
            return b'ok', None

    def fake_popen(argv, **kwargs):
        calls.append((argv, kwargs))
        return Process()

    monkeypatch.setattr(tautullby, 'CONFIG', Config(), raising=False)
    monkeypatch.setattr(tautullby, 'PROG_DIR', '/tmp', raising=False)
    monkeypatch.setattr(versioncheck.platform, 'system', lambda: 'Linux')
    monkeypatch.setattr(versioncheck.subprocess, 'Popen', fake_popen)

    assert versioncheck.runGit('status --short') == ('ok', None)
    argv, kwargs = calls[0]
    assert argv == [malicious_path, 'status', '--short']
    assert 'shell' not in kwargs
    assert kwargs['stdout'] == versioncheck.subprocess.PIPE
    assert kwargs['stderr'] == versioncheck.subprocess.STDOUT
    assert kwargs['cwd'] == '/tmp'


def _git_env(monkeypatch, respond):
    """Install a fake runGit driven by respond(args) -> (output, err)."""
    calls = []

    def fake_run_git(args):
        calls.append(args)
        return ('nightly', None) if args == 'branch --show-current' else respond(args)

    class Config:
        GIT_REMOTE = 'origin'
        GIT_BRANCH = 'nightly'
        GIT_USER = 'Tautullby'
        GIT_REPO = 'Tautullby'

    monkeypatch.setattr(versioncheck, 'runGit', fake_run_git)
    monkeypatch.setattr(tautullby, 'CONFIG', Config(), raising=False)
    monkeypatch.setattr(tautullby, 'INSTALL_TYPE', 'git', raising=False)
    monkeypatch.setattr(versioncheck, 'clean_pyc', lambda: None)
    return calls


def _popen_env(monkeypatch, git_path):
    """Install a fake Popen for the real runGit. Returns (calls, queue)."""
    calls = []
    queue = []

    def fake_popen(argv, **kwargs):
        calls.append((argv, kwargs))
        behavior = queue.pop(0)
        if behavior is None:
            raise OSError('no such file')

        class Process:
            returncode = 0

            def communicate(self):
                return behavior, None

        return Process()

    class Config:
        GIT_PATH = git_path

    monkeypatch.setattr(tautullby, 'CONFIG', Config(), raising=False)
    monkeypatch.setattr(tautullby, 'PROG_DIR', '/tmp', raising=False)
    monkeypatch.setattr(versioncheck.platform, 'system', lambda: 'Linux')
    monkeypatch.setattr(versioncheck.subprocess, 'Popen', fake_popen)
    return calls, queue


def test_update_fast_forwards_without_deleting_untracked_files(git):
    versioncheck.update()
    assert git == ['remote', 'branch --show-current', 'pull --ff-only origin nightly']


def test_update_skips_clean_when_already_up_to_date(monkeypatch):
    def respond(args):
        if args == 'remote':
            return ('origin\nupstream', None)
        return ('From https://github.com/Tautullby/Tautullby.git\nAlready up-to-date.', None)

    calls = _git_env(monkeypatch, respond)
    versioncheck.update()
    assert calls == ['remote', 'branch --show-current', 'pull --ff-only origin nightly']


def test_update_stops_when_pull_fails(monkeypatch):
    def respond(args):
        if args == 'remote':
            return ('origin\nupstream', None)
        return (None, None)

    calls = _git_env(monkeypatch, respond)
    versioncheck.update()
    assert calls == ['remote', 'branch --show-current', 'pull --ff-only origin nightly']


def test_reset_runs_full_command_sequence(git):
    versioncheck.reset_git_install()
    assert git == [
        'remote',
        'branch --show-current',
        'remote set-url origin https://github.com/Tautullby/Tautullby.git',
        'fetch origin',
        'branch -u origin/nightly',
        'reset --hard origin/nightly',
    ]


def test_reset_returns_true_when_already_up_to_date(monkeypatch):
    def respond(args):
        if args == 'remote':
            return ('origin\nupstream', None)
        return ('Already up-to-date.', None)

    _git_env(monkeypatch, respond)
    assert versioncheck.reset_git_install() is True


def test_reset_returns_false_when_aborting(monkeypatch):
    def respond(args):
        if args == 'remote':
            return ('origin\nupstream', None)
        return (None, None)

    _git_env(monkeypatch, respond)
    assert versioncheck.reset_git_install() is False


def test_empty_git_path_uses_bare_git(monkeypatch):
    calls, queue = _popen_env(monkeypatch, '')
    queue.append(b'ok')

    assert versioncheck.runGit('status --short') == ('ok', None)
    assert calls[0][0] == ['git', 'status', '--short']


def test_run_git_takes_darwin_fallback_when_first_path_fails(monkeypatch):
    calls, queue = _popen_env(monkeypatch, '/opt/tautullby/git')
    monkeypatch.setattr(versioncheck.platform, 'system', lambda: 'Darwin')
    queue.append(None)
    queue.append(b'ok')

    assert versioncheck.runGit('status') == ('ok', None)
    assert [argv[0] for argv, _ in calls] == ['/opt/tautullby/git', '/usr/local/git/bin/git']


def test_run_git_treats_not_found_and_fatal_as_failure(monkeypatch):
    calls, queue = _popen_env(monkeypatch, '/opt/tautullby/git')
    queue.append(b'git: command not found')
    assert versioncheck.runGit('status') == (None, None)
    queue.append(b'fatal: not a git repository')
    assert versioncheck.runGit('status') == (None, None)
    queue.append(None)
    assert versioncheck.runGit('status') == (None, None)


@pytest.mark.parametrize('field', ['GIT_USER', 'GIT_REPO'])
@pytest.mark.parametrize('value', ['-x', 'a b', 'a"b', ' -x', 'x\n', '.', '..', '', None])
def test_bad_user_or_repo_runs_no_git_command(git, field, value):
    setattr(tautullby.CONFIG, field, value)
    assert versioncheck.reset_git_install() is False
    assert mutating(git) == []


@pytest.mark.parametrize('user, repo', [
    ('Tautullby', 'Tautullby'),
    ('my-fork', 'user_1'),
    ('a.b', 'Tautullby.git-style.v2'),
])
def test_valid_user_and_repo_reach_set_url(git, user, repo):
    tautullby.CONFIG.GIT_USER = user
    tautullby.CONFIG.GIT_REPO = repo
    versioncheck.reset_git_install()
    assert 'remote set-url origin https://github.com/{}/{}.git'.format(user, repo) in git
