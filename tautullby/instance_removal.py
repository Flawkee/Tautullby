"""Erase disabled instance data at startup, before monitoring opens any of its files."""

from contextlib import closing
import os
from pathlib import Path
import shutil
import sqlite3
from uuid import UUID

from tautullby import config, instances, logger


_SHARED_PRIMARY_SETTINGS = {'PMS_UUID', 'CACHE_DIR', 'EXPORT_DIR', 'NEWSLETTER_DIR', 'LOG_DIR'}
_PRIMARY_DATA_DIRS = {'CACHE_DIR': 'cache', 'EXPORT_DIR': 'exports', 'NEWSLETTER_DIR': 'newsletters'}


def _remove_primary_data(registry, item):
    # The root database also holds local Tautullby admin sign-ins.
    if Path(item.db).resolve() != registry.root.resolve() / 'tautullby.db':
        raise ValueError('The primary database must be in the installation data directory.')
    with closing(sqlite3.connect(item.db)) as db, db:
        db.execute('PRAGMA secure_delete = ON')
        tables = db.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'").fetchall()
        for (table,) in tables:
            if table == 'version_info':
                continue
            if table == 'users':
                db.execute('DELETE FROM users WHERE user_id IS NOT 0')
            elif table == 'user_login':
                db.execute("DELETE FROM user_login WHERE user_id IS NOT NULL OR user_group IS NOT 'admin'")
            else:
                quoted = '"' + table.replace('"', '""') + '"'
                db.execute('DELETE FROM ' + quoted)

    for setting, directory in _PRIMARY_DATA_DIRS.items():
        target = registry.root.resolve() / directory
        configured = getattr(registry.app, setting)
        if configured and Path(configured).resolve() == target and os.path.lexists(target):
            _remove_directory(target)
            target.mkdir()

    for key, definition in config._CONFIG_DEFINITIONS.items():
        if instances.owns_setting(key) and key not in _SHARED_PRIMARY_SETTINGS:
            registry.app.set_setting(key, definition[-1])
    registry.app.write()


def _remove_directory(target):
    if target.resolve() != target:
        raise ValueError('The instance data directory must not be redirected to another location.')
    if os.path.lexists(target):
        shutil.rmtree(target)


def apply_pending(registry):
    for item in registry.pending_deletions():
        try:
            with registry.lock:
                if item is registry.default:
                    raise ValueError('The default instance cannot be deleted.')
                if item.primary:
                    _remove_primary_data(registry, item)
                    previous = item.record.copy()
                    item.record.update(state='removed', name='', emby_id='')
                    try:
                        registry.save()
                    except OSError:
                        item.record.update(previous)
                        raise
                else:
                    if str(UUID(item.id)) != item.id:
                        raise ValueError('Invalid instance identifier.')
                    target = registry.root.resolve() / 'instances' / item.id
                    _remove_directory(target)
                    registry.data['instances'].remove(item.record)
                    try:
                        registry.save()
                    except OSError:
                        registry.data['instances'].append(item.record)
                        raise
                    del registry.instances[item.id]
        except (OSError, ValueError, sqlite3.Error):
            logger.exception('Could not finish deleting Emby instance %s.', item.id)
