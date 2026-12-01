"""Prepare an administrator-approved reset and apply it before startup opens the database."""

from contextlib import suppress
from hmac import compare_digest
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import tempfile
import threading
import time

from configobj import ConfigObj
from hashing_passwords import make_hash

from tautullby import database, logger, migration


USERNAME = 'tautullby'
_PENDING = '.factory-reset-request.json'
_DATA_NAMES = (database.FILENAME, 'branding-logo.png', 'backups', 'cache',
               'exports', 'logs', 'newsletters', 'update', 'version.lock', 'release.lock', 'emby-instances.json', 'instances', migration.RECOVERY_DIR)
_LISTENER = ('HTTP_HOST', 'HTTP_PORT', 'HTTP_ROOT', 'HTTP_PROXY', 'ENABLE_HTTPS',
             'HTTPS_CREATE_CERT', 'HTTPS_CERT', 'HTTPS_CERT_CHAIN', 'HTTPS_KEY')
_lock = threading.Lock()
_plan = None


def prepare(owner):
    global _plan
    with _lock:
        token, password = secrets.token_hex(24), secrets.token_urlsafe(12)
        _plan = (owner, token, password, time.monotonic() + 300)
        return {'token': token, 'username': USERNAME, 'password': password}


def queue(data_dir, config, owner, token):
    global _plan
    with _lock:
        if not _plan:
            return False
        expected_owner, expected_token, password, expires = _plan
        if time.monotonic() >= expires:
            _plan = None
            return False
        if owner != expected_owner or not compare_digest(token, expected_token):
            return False
        marker = Path(data_dir) / _PENDING
        if os.path.lexists(marker):
            return False
        listener = {name.lower(): getattr(config, name) for name in _LISTENER}
        _atomic_write(marker, json.dumps({'token': token, 'password': password, 'listener': listener}).encode('utf-8'))
        _plan = None
        return True


def _atomic_write(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        name = Path(temp.name)
        try:
            temp.write(data)
            temp.close()
            os.replace(name, path)
        finally:
            name.unlink(missing_ok=True)


def _paths(data_dir):
    names = list(_DATA_NAMES)
    names.extend(name + suffix for name in (database.FILENAME,) for suffix in ('-wal', '-shm', '-journal'))
    paths = [data_dir / name for name in names]
    paths.extend(data_dir.glob('config.ini.damaged-*'))
    paths.extend(data_dir.glob('tautullby.backup-*.db.zip'))
    paths.extend(data_dir.glob('config.backup-*.ini.zip'))
    return [path for path in paths if os.path.lexists(path)]


def _move(source, target):
    for attempt in range(15):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if os.name != 'nt' or attempt == 14:
                raise
            # The restarting Windows process may still be closing its file handles.
            time.sleep(0.1)


def apply_pending(data_dir, config_file):
    """Reset only the app's own data files and return the prepared password for the new log."""
    data_dir = Path(data_dir).resolve()
    marker = data_dir / _PENDING
    if not os.path.lexists(marker):
        return None

    trash = None
    try:
        if marker.resolve() != marker:
            raise ValueError('Reset request must be a local file.')
        request = json.loads(marker.read_text(encoding='utf-8'))
        token = request['token']
        password = request['password']
        if not re.fullmatch(r'[a-f0-9]{48}', token) or not re.fullmatch(r'[A-Za-z0-9_-]{16}', password):
            raise ValueError('Invalid reset request.')
        password_hash = make_hash(password)
        fresh = ConfigObj(encoding='utf-8')
        fresh['General'] = {name.lower(): request['listener'][name.lower()] for name in _LISTENER}
        fresh['General'].update({
            'first_run_complete': 0, 'http_username': USERNAME, 'http_password': password_hash,
            'http_generated_password': password_hash, 'http_hash_password': 1, 'http_hashed_password': 1,
        })
        for section in ('Advanced', 'PMS', 'Monitoring'):
            fresh[section] = {}

        # The workspace or service may also keep unrelated files in DATA_DIR.
        # Rename only known runtime entries before replacing the configuration.
        config_path = Path(config_file).absolute()
        targets = _paths(data_dir)
        if any(config_path == path or config_path.is_relative_to(path) for path in targets):
            raise ValueError('Move the config file out of a managed data directory before resetting.')
        staging = data_dir / ('.factory-reset-old-' + token)
        staging.mkdir(mode=0o700, exist_ok=True)
        if staging.resolve() != staging:
            raise ValueError('Reset staging must be a local directory.')
        trash = staging
        for path in targets:
            if os.path.lexists(trash / path.name):
                raise OSError('Conflicting data appeared during a pending reset.')
            _move(path, trash / path.name)
        _atomic_write(config_path, b'\n'.join(fresh.write()) + b'\n')
    except (OSError, ValueError, TypeError, KeyError):
        if trash:
            for saved in trash.iterdir():
                if not os.path.lexists(data_dir / saved.name):
                    _move(saved, data_dir / saved.name)
            with suppress(OSError):
                trash.rmdir()
        logger.exception('Tautullby factory reset failed. The original installation was kept.')
        marker.unlink(missing_ok=True)
        return None

    marker.unlink()
    try:
        shutil.rmtree(trash)
    except OSError:
        logger.exception('Tautullby reset succeeded, but old files could not be removed from %s.', trash)
    return password
