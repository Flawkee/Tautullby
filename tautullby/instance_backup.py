"""Back up the instance registry and SQLite stores as a single archive."""

from contextlib import closing
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import sqlite3
import tempfile
from uuid import UUID
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile

import tautullby
from tautullby import helpers, instances, logger


def preserve_previous_layout(root, config, database):
    if (root / 'emby-instances.json').exists() or not config.is_file() or not database.is_file():
        return
    recovery = root / '.upgrade-backup'
    target = recovery / 'before-emby-instances'
    if target.exists():
        return
    recovery.mkdir(mode=0o700, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='single-instance-', dir=recovery) as temporary:
        stage = Path(temporary) / 'data'
        stage.mkdir(mode=0o700)
        shutil.copy2(config, stage / 'config.ini')
        copy_database(database, stage / 'tautullby.db')
        if not target.exists():
            stage.rename(target)


def copy_database(source, target):
    with closing(sqlite3.connect(source.resolve().as_uri() + '?mode=ro', uri=True)) as database:
        with closing(sqlite3.connect(target)) as destination:
            database.backup(destination)


def create():
    registry = instances.registry
    directory = Path(registry.app.BACKUP_DIR)
    directory.mkdir(parents=True, exist_ok=True)
    output = directory / f'tautullby-installation-{helpers.now()}.zip'
    with tempfile.TemporaryDirectory(prefix='installation-backup-', dir=directory) as temporary:
        scratch = Path(temporary)
        archive = scratch / 'backup.zip'
        with registry.lock, ZipFile(archive, 'w', compression=ZIP_DEFLATED) as bundle:
            if registry.pending_deletions():
                raise ValueError('Finish deleting Emby instances before creating a new installation backup.')
            bundle.writestr('manifest.json', json.dumps({'format': 1, 'registry': registry.data}))
            bundle.writestr('emby-instances.json', json.dumps(registry.data))
            if (registry.root / 'branding-logo.png').is_file():
                bundle.write(registry.root / 'branding-logo.png', 'branding-logo.png')
            for member in registry.instances.values():
                with member.lock, instances.scope(member):
                    prefix = '' if member.primary else f'instances/{member.id}/'
                    config = Path(tautullby.CONFIG_FILE)
                    bundle.write(config, prefix + 'config.ini')
                    snapshot = scratch / 'database.db'
                    if Path(member.db).is_file():
                        copy_database(Path(member.db), snapshot)
                        bundle.write(snapshot, prefix + 'tautullby.db')
                        snapshot.unlink()
                    for folder, key in (('cache', 'CACHE_DIR'), ('newsletters', 'NEWSLETTER_DIR'), ('exports', 'EXPORT_DIR')):
                        location = getattr(member.config, key)
                        if not location:
                            continue
                        files = Path(location)
                        if files.is_dir() and not files.is_symlink():
                            for path in files.rglob('*'):
                                if path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(files.resolve()):
                                    bundle.write(path, prefix + folder + '/' + path.relative_to(files).as_posix())
        archive.chmod(0o600)
        os.replace(archive, output)
    return output


def scheduled():
    try:
        archive = create()
        cutoff = helpers.timestamp() - instances.registry.app.BACKUP_DAYS * 86400
        for path in archive.parent.glob('tautullby-installation-*.zip'):
            if path.stat().st_mtime < cutoff:
                path.unlink()
    except (OSError, sqlite3.Error, ValueError) as error:
        logger.exception('Could not back up the Emby installation: %s', error)


def restore(archive, datadir):
    """Restore a verified archive into an empty data directory."""
    try:
        _restore(archive, datadir)
    except (BadZipFile, TypeError, AttributeError) as error:
        raise ValueError('The backup is not a valid Tautullby installation archive.') from error


def _restore(archive, datadir):
    from configobj import ConfigObj

    target = Path(datadir).resolve()
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        raise ValueError('Restore into an empty data directory.')
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='installation-restore-', dir=target.parent) as temporary:
        stage = Path(temporary) / 'data'
        stage.mkdir(mode=0o700)
        with ZipFile(archive) as bundle:
            manifest = json.loads(bundle.read('manifest.json'))
            registry = json.loads(bundle.read('emby-instances.json'))
            if manifest != {'format': 1, 'registry': registry}:
                raise ValueError('The backup registry does not match its manifest.')
            records = {record['id']: record for record in registry['instances']}
            if (registry['primary'] not in records or registry['default'] not in records
                    or len(records) != len(registry['instances'])):
                raise ValueError('The backup instance registry is invalid.')
            allowed = {'emby-instances.json', 'branding-logo.png'}
            for identifier, record in records.items():
                if str(UUID(identifier)) != identifier:
                    raise ValueError('The backup contains an invalid instance ID.')
                prefix = '' if identifier == registry['primary'] else f'instances/{identifier}/'
                config_name = prefix + 'config.ini'
                config = ConfigObj(bundle.read(config_name).decode('utf-8').splitlines())
                if config.get('PMS', {}).get('pms_identifier', '').casefold() != record['emby_id'].casefold():
                    raise ValueError('An Emby server identity does not match its backup record.')
                for key in ('cache_dir', 'newsletter_dir', 'export_dir', 'backup_dir', 'log_dir'):
                    for section in config.values():
                        if isinstance(section, dict) and key in section:
                            section[key] = ''
                config_path = stage / config_name
                config_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                config.filename = str(config_path)
                config.write()
                allowed.add(prefix + 'tautullby.db')
                for folder in ('cache', 'newsletters', 'exports'):
                    allowed.update(name for name in bundle.namelist() if name.startswith(prefix + folder + '/'))
            for name in sorted(allowed.intersection(bundle.namelist())):
                path = PurePosixPath(name)
                if path.is_absolute() or '..' in path.parts or any('\\' in part or ':' in part for part in path.parts):
                    raise ValueError('The backup contains an invalid data path.')
                destination = stage.joinpath(*path.parts)
                destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                with bundle.open(name) as source, destination.open('xb') as output:
                    shutil.copyfileobj(source, output)
        if target.exists():
            target.rmdir()
        stage.rename(target)
