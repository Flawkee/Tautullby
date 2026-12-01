#!/usr/bin/env python

# -*- coding: utf-8 -*-

# This file is part of Tautullby.
#
#  Tautullby is free software: you can redistribute it and/or modify
#  it under the terms of the GNU General Public License as published by
#  the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.
#
#  Tautullby is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU General Public License for more details.
#
#  You should have received a copy of the GNU General Public License
#  along with Tautullby.  If not, see <http://www.gnu.org/licenses/>.

import os
import sys

# Ensure lib added to path, before any other imports
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'lib'))


import argparse
from datetime import datetime
import locale
import sqlite3
import platformdirs
import signal
from pathlib import Path
import time
import threading
import tzlocal
import ctypes
import zoneinfo

import tautullby
from tautullby import common, config, database, helpers, instance_backup, instance_removal, instances, logger, migration, webstart
if common.PLATFORM == 'Windows':
    from tautullby import windows
elif common.PLATFORM == 'Darwin':
    from tautullby import macos

# Register signals, such as CTRL + C
signal.signal(signal.SIGINT, tautullby.sig_handler)
signal.signal(signal.SIGTERM, tautullby.sig_handler)


def main():
    """
    Tautullby application entry point. Parses arguments, setups encoding and
    initializes the application.
    """

    # Fixed paths to Tautullby
    if hasattr(sys, 'frozen') and hasattr(sys, '_MEIPASS'):
        tautullby.FROZEN = True
        tautullby.FULL_PATH = os.path.abspath(sys.executable)
        tautullby.PROG_DIR = sys._MEIPASS
    else:
        tautullby.FULL_PATH = os.path.abspath(__file__)
        tautullby.PROG_DIR = os.path.dirname(tautullby.FULL_PATH)

    tautullby.ARGS = sys.argv[1:]

    # From sickbeard
    tautullby.SYS_PLATFORM = sys.platform
    tautullby.SYS_ENCODING = None

    try:

        # Attempt to get the system's locale settings
        language_code, encoding = locale.getlocale()

        # Special handling for Windows platform
        if sys.platform == 'win32':
            # Get the user's current language settings on Windows
            windll = ctypes.windll.kernel32
            lang_id = windll.GetUserDefaultLCID()

            # Map Windows language ID to locale identifier
            language_code = locale.windows_locale.get(lang_id, '')

        # Get the preferred encoding
        encoding = locale.getpreferredencoding()

        # Assign values to application-specific variable
        tautullby.SYS_LANGUAGE = language_code
        tautullby.SYS_ENCODING = encoding

    except (locale.Error, IOError):
        pass

    # for OSes that are poorly configured I'll just force UTF-8
    if not tautullby.SYS_ENCODING or tautullby.SYS_ENCODING in ('ANSI_X3.4-1968', 'US-ASCII', 'ASCII'):
        tautullby.SYS_ENCODING = 'UTF-8'

    # Set up and gather command line arguments
    parser = argparse.ArgumentParser(
        description='A Python based monitoring and tracking tool for Emby Server.')

    parser.add_argument(
        '-v', '--verbose', action='store_true', help='Increase console logging verbosity')
    parser.add_argument(
        '-q', '--quiet', action='store_true', help='Turn off console logging')
    parser.add_argument(
        '-d', '--daemon', action='store_true', help='Run as a daemon')
    parser.add_argument(
        '-p', '--port', type=int, help='Force Tautullby to run on a specified port')
    parser.add_argument(
        '--dev', action='store_true', help='Start Tautullby in the development environment')
    parser.add_argument(
        '--datadir', help='Specify a directory where to store your data files')
    parser.add_argument(
        '--config', help='Specify a config file to use')
    parser.add_argument(
        '--nolaunch', action='store_true', help='Prevent browser from launching on startup')
    parser.add_argument(
        '--pidfile', help='Create a pid file (only relevant when running as a daemon)')
    parser.add_argument(
        '--nofork', action='store_true', help='Start Tautullby as a service, do not fork when restarting')

    parser.add_argument('--restore-backup', help='Restore a multi-instance backup into an empty --datadir')
    args = parser.parse_args()
    if args.restore_backup:
        if not args.datadir:
            parser.error('--restore-backup requires an empty --datadir')
        try:
            instance_backup.restore(args.restore_backup, args.datadir)
        except (OSError, ValueError, KeyError) as error:
            parser.exit(1, f'Restore failed: {error}\n')
        parser.exit(0, 'Restored the Tautullby installation.\n')

    if args.verbose:
        tautullby.VERBOSE = True
    if args.quiet:
        tautullby.QUIET = True

    # Do an initial setup of the logger.
    # Require verbose for pre-initilization to see critical errors
    logger.initLogger(console=not tautullby.QUIET, log_dir=False, verbose=True)

    try:
        tautullby.SYS_TIMEZONE = tzlocal.get_localzone()
    except (zoneinfo.ZoneInfoNotFoundError, LookupError, ValueError) as e:
        logger.error("Could not determine system timezone: %s" % e)
        tautullby.SYS_TIMEZONE = zoneinfo.ZoneInfo("UTC")

    tautullby.SYS_UTC_OFFSET = datetime.now(tautullby.SYS_TIMEZONE).strftime('%z')

    if helpers.bool_true(migration.env('DOCKER', False)):
        tautullby.DOCKER = True
        tautullby.DOCKER_MOUNT = not os.path.isfile('/config/DOCKER')
    if helpers.bool_true(migration.env('SNAP', False)):
        tautullby.SNAP = True
    if helpers.bool_true(migration.env('FLATPAK', False)):
        tautullby.FLATPAK = True

    if args.dev:
        tautullby.DEV = True
        logger.info("Tautullby is running in the dev environment.")

    if args.daemon:
        if sys.platform == 'win32':
            logger.warn("Daemonizing not supported under Windows, starting normally")
        else:
            tautullby.DAEMON = True
            tautullby.QUIET = True

    if args.nofork:
        tautullby.NOFORK = True
        logger.info("Tautullby is running as a service, it will not fork when restarted.")

    if args.pidfile:
        tautullby.PIDFILE = str(args.pidfile)

        # If the pidfile already exists, tautullby may still be running, so
        # exit
        if os.path.exists(tautullby.PIDFILE):
            try:
                with open(tautullby.PIDFILE, 'r') as fp:
                    pid = int(fp.read())
            except IOError as e:
                raise SystemExit("Unable to read PID file: %s", e)

            try:
                os.kill(pid, 0)
            except OSError:
                logger.warn("PID file '%s' already exists, but PID %d is "
                            "not running. Ignoring PID file." %
                            (tautullby.PIDFILE, pid))
            else:
                # The pidfile exists and points to a live PID. tautullby may
                # still be running, so exit.
                raise SystemExit("PID file '%s' already exists. Exiting." %
                                 tautullby.PIDFILE)

        # The pidfile is only useful in daemon mode, make sure we can write the
        # file properly
        if tautullby.DAEMON:
            tautullby.CREATEPID = True

            try:
                with open(tautullby.PIDFILE, 'w') as fp:
                    fp.write("pid\n")
            except IOError as e:
                raise SystemExit("Unable to write PID file: %s", e)
        else:
            logger.warn("Not running in daemon mode. PID file creation " \
                        "disabled.")

    # Move managed data directories before opening configuration or SQLite.
    relocated = ()
    if args.datadir:
        data_dir = Path(args.datadir).resolve()
    elif tautullby.FROZEN:
        data_dir = Path(platformdirs.user_data_dir('Tautullby', False))
        relocated = (Path(platformdirs.user_data_dir(migration.OLD_APP_NAME, False)),)
    else:
        data_dir = Path(tautullby.PROG_DIR)
    if tautullby.SNAP:
        snap_roots = [Path(os.environ[key]) for key in ('SNAP_USER_COMMON', 'SNAP_COMMON') if os.environ.get(key)]
        relocated = tuple(root / migration.OLD_APP_NAME for root in snap_roots)
    config_file = migration.rebase_path(Path(args.config).resolve(), relocated, data_dir) if args.config else data_dir / config.FILENAME
    tautullby.DATA_DIR = str(data_dir)
    tautullby.DB_FILE = str(data_dir / database.FILENAME)
    try:
        migration.relocate_directory(data_dir, relocated)
        data_dir.mkdir(parents=True, exist_ok=True)
        migration.migrate_database(data_dir, database.FILENAME)
        migration.retire_parser_settings(data_dir)
        migration.retire_replaced_source(Path(tautullby.PROG_DIR).resolve())
        for folder, kind in ((data_dir, 'backups'), (data_dir / 'backups', 'backups'), (data_dir / 'logs', 'logs')):
            migration.rename_files(folder, kind)
    except (OSError, database.sqlite3.Error) as error:
        raise SystemExit(f'Unable to prepare the data directory {data_dir}: {error}') from error

    from tautullby import factory_reset
    config_file = str(config_file)
    reset_password = factory_reset.apply_pending(tautullby.DATA_DIR, config_file)
    try:
        instance_backup.preserve_previous_layout(data_dir, Path(config_file), Path(tautullby.DB_FILE))
    except (OSError, database.sqlite3.Error) as error:
        raise SystemExit(f'Unable to back up the existing installation: {error}') from error

    if tautullby.DAEMON:
        tautullby.daemonize()

    # Read config and start logging
    tautullby.initialize(config_file, relocated=relocated)
    if reset_password:
        tautullby.log_setup_credentials(reset_password, 'Setup wizard login')

    # Activate instance scopes after the existing data has been upgraded.
    instance_removal.apply_pending(instances.initialize(tautullby.DATA_DIR, tautullby.CONFIG))
    tautullby.start()

    # Force the http port if necessary
    if args.port:
        tautullby.HTTP_PORT = args.port
        logger.info('Using forced web server port: %i', tautullby.HTTP_PORT)
    else:
        tautullby.HTTP_PORT = int(tautullby.CONFIG.HTTP_PORT)

    # Try to start the server. Will exit here is address is already in use.
    webstart.start()

    if common.PLATFORM == 'Windows':
        if tautullby.CONFIG.SYS_TRAY_ICON:
            tautullby.WIN_SYS_TRAY_ICON = windows.WindowsSystemTray()
            tautullby.WIN_SYS_TRAY_ICON.start()
        windows.set_startup()
    elif common.PLATFORM == 'Darwin':
        macos.set_startup()

    # Open webbrowser
    if tautullby.CONFIG.LAUNCH_BROWSER and not args.nolaunch and not tautullby.DEV:
        tautullby.launch_browser(tautullby.CONFIG.HTTP_HOST, tautullby.HTTP_PORT,
                              tautullby.HTTP_ROOT)

    if common.PLATFORM == 'Darwin' and tautullby.CONFIG.SYS_TRAY_ICON:
        if not macos.HAS_PYOBJC:
            logger.warn("The pyobjc module is missing. Install this "
                        "module to enable the MacOS menu bar icon.")
            tautullby.CONFIG.SYS_TRAY_ICON = False

        if tautullby.CONFIG.SYS_TRAY_ICON:
            # MacOS menu bar icon must be run on the main thread and is blocking
            # Start the rest of Tautullby on a new thread
            thread = threading.Thread(target=wait)
            thread.daemon = True
            thread.start()

            tautullby.MAC_SYS_TRAY_ICON = macos.MacOSSystemTray()
            tautullby.MAC_SYS_TRAY_ICON.start()
        else:
            wait()
    else:
        wait()


def wait():
    logger.info("Tautullby is ready!")

    # Wait endlessly for a signal to happen
    while True:
        if not tautullby.SIGNAL:
            try:
                time.sleep(1)
            except KeyboardInterrupt:
                tautullby.SIGNAL = 'shutdown'
        else:
            logger.info('Received signal: %s', tautullby.SIGNAL)

            if tautullby.SIGNAL == 'shutdown':
                tautullby.shutdown()
            elif tautullby.SIGNAL == 'restart':
                tautullby.shutdown(restart=True)
            elif tautullby.SIGNAL == 'checkout':
                tautullby.shutdown(restart=True, checkout=True)
            elif tautullby.SIGNAL == 'reset':
                tautullby.shutdown(restart=True, reset=True)
            elif tautullby.SIGNAL == 'factory_reset':
                tautullby.shutdown(restart=True, factory=True)
            elif tautullby.SIGNAL == 'update':
                tautullby.shutdown(restart=True, update=True)
            else:
                logger.error('Unknown signal. Shutting down...')
                tautullby.shutdown()

            tautullby.SIGNAL = None


if __name__ == "__main__":
    main()
