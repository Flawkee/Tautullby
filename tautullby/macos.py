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
import signal
import subprocess
import sys
import plistlib

try:
    import AppKit
    import Foundation
    HAS_PYOBJC = True
except ImportError:
    HAS_PYOBJC = False

if HAS_PYOBJC:
    import rumps
    from PyObjCTools import MachSignals

import tautullby
from tautullby import common
from tautullby import logger
from tautullby import versioncheck


class MacOSSystemTray(object):
    def __init__(self):
        self.image_dir = os.path.join(tautullby.PROG_DIR, 'data/interfaces/', tautullby.CONFIG.INTERFACE, 'images')
        self.icon = os.path.join(self.image_dir, 'logo-flat-white.ico')

        if tautullby.UPDATE_AVAILABLE:
            self.update_title = 'Check for Updates - Update Available!'
        else:
            self.update_title = 'Check for Updates'

        self.menu = [
            rumps.MenuItem('Open Tautullby', callback=self.tray_open),
            None,
            rumps.MenuItem('Start Tautullby at Login', callback=self.tray_startup),
            rumps.MenuItem('Open Browser when Tautullby Starts', callback=self.tray_browser),
            None,
            rumps.MenuItem(self.update_title, callback=self.tray_check_update),
            rumps.MenuItem('Restart', callback=self.tray_restart),
            rumps.MenuItem('Quit', callback=self.tray_quit)
        ]
        if not tautullby.FROZEN:
            self.menu.insert(6, rumps.MenuItem('Update', callback=self.tray_update))
        self.menu[2].state = tautullby.CONFIG.LAUNCH_STARTUP
        self.menu[3].state = tautullby.CONFIG.LAUNCH_BROWSER

        self.tray_icon = rumps.App(common.PRODUCT, icon=self.icon, template=True,
                                   menu=self.menu, quit_button=None)

    def start(self):
        logger.info("Launching MacOS menu bar icon.")
        # Python runs signal handlers on the main thread, which the menu bar run loop blocks.
        # MachSignals delivers SIGTERM through the run loop to the Quit menu item handler.
        MachSignals.signal(signal.SIGTERM, self.tray_quit)
        try:
            self.tray_icon.run()
        except Exception as e:
            logger.exception("Unable to launch menu bar icon: %s." % e)

    def shutdown(self):
        rumps.quit_application()

    def update(self, **kwargs):
        if 'icon' in kwargs:
            self.tray_icon.icon = kwargs['icon']

    def tray_open(self, tray_icon):
        tautullby.launch_browser(tautullby.CONFIG.HTTP_HOST, tautullby.HTTP_PORT, tautullby.HTTP_ROOT)

    def tray_startup(self, tray_icon):
        tautullby.CONFIG.LAUNCH_STARTUP = not tautullby.CONFIG.LAUNCH_STARTUP
        set_startup()

    def tray_browser(self, tray_icon):
        tautullby.CONFIG.LAUNCH_BROWSER = not tautullby.CONFIG.LAUNCH_BROWSER
        set_startup()

    def tray_check_update(self, tray_icon):
        versioncheck.check_update()

    def tray_update(self, tray_icon):
        if tautullby.UPDATE_AVAILABLE:
            tautullby.SIGNAL = 'update'
        else:
            self.update_title = 'Check for Updates - No Update Available'
            self.menu[5].title = self.update_title

    def tray_restart(self, tray_icon):
        tautullby.SIGNAL = 'restart'

    def tray_quit(self, tray_icon):
        tautullby.SIGNAL = 'shutdown'

    def change_tray_update_icon(self):
        if tautullby.UPDATE_AVAILABLE:
            self.update_title = 'Check for Updates - Update Available!'
        else:
            self.update_title = 'Check for Updates'
        self.menu[5].title = self.update_title

    def change_tray_icons(self):
        self.tray_icon.menu['Start Tautullby at Login'].state = tautullby.CONFIG.LAUNCH_STARTUP
        self.tray_icon.menu['Open Browser when Tautullby Starts'].state = tautullby.CONFIG.LAUNCH_BROWSER


def set_startup():
    if tautullby.MAC_SYS_TRAY_ICON:
        tautullby.MAC_SYS_TRAY_ICON.change_tray_icons()

    if tautullby.INSTALL_TYPE == 'macos':
        if tautullby.CONFIG.LAUNCH_STARTUP:
            try:
                subprocess.Popen(['osascript',
                                  '-e', 'tell application "System Events"',
                                  '-e', 'get the name of every login item',
                                  '-e', 'if not exists login item "Tautullby" then '
                                        'make login item at end with properties '
                                        '{path:"/Applications/Tautullby.app", hidden:false}',
                                  '-e', 'end tell'])
                logger.info("Added Tautullby to MacOS login items.")
                return True
            except OSError as e:
                logger.error("Failed to add Tautullby to MacOS login items: %s", e)
                return False

        else:
            try:
                subprocess.Popen(['osascript',
                                  '-e', 'tell application "System Events"',
                                  '-e', 'get the name of every login item',
                                  '-e', 'if exists login item "Tautullby" then '
                                        'delete login item "Tautullby"',
                                  '-e', 'end tell'])
                logger.info("Removed Tautullby from MacOS login items.")
                return True
            except OSError as e:
                logger.error("Failed to remove Tautullby from MacOS login items: %s", e)
                return False

    else:
        launch_agents = os.path.join(os.path.expanduser('~'), 'Library/LaunchAgents')
        plist_file = 'com.Tautullby.Tautullby.plist'
        plist_file_path = os.path.join(launch_agents, plist_file)

        exe = sys.executable
        args = tautullby.ARGS or []
        run_args = [arg for arg in args if arg != '--nolaunch']
        if tautullby.FROZEN:
            args = [exe] + run_args
        else:
            args = [exe, tautullby.FULL_PATH] + run_args

        plist_dict = {
            'Label': common.PRODUCT,
            'ProgramArguments': args,
            'RunAtLoad': True
        }

        if tautullby.CONFIG.LAUNCH_STARTUP:
            if not os.path.exists(launch_agents):
                try:
                    os.makedirs(launch_agents)
                except OSError as e:
                    logger.error("Failed to create MacOS launch agents folder: %s", e)
                    return False

            with open(plist_file_path, 'wb') as f:
                try:
                    plistlib.dump(plist_dict, f)
                except AttributeError:
                    plistlib.writePlist(plist_dict, f)
                except OSError as e:
                    logger.error("Failed to create MacOS system startup plist file: %s", e)
                    return False

            logger.info("Added Tautullby to MacOS system startup launch agents.")
            return True

        else:
            try:
                if os.path.isfile(plist_file_path):
                    os.remove(plist_file_path)
                    logger.info("Removed Tautullby from MacOS system startup launch agents.")
                return True
            except OSError as e:
                logger.error("Failed to delete MacOS system startup plist file: %s", e)
                return False
