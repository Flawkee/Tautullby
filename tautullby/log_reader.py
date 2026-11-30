# -*- coding: utf-8 -*-

#  This file is part of Tautullby.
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

from io import open

import os
import re

import tautullby
from tautullby import helpers
from tautullby.emby import EmbyClient


_log_name = re.compile(r'[A-Za-z0-9][A-Za-z0-9_. -]*\.(?:txt|log)')
_emby_log_line = re.compile(r'^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}(?:\.\d+)?) (\w+) (.*)$')


def _native_names():
    files = EmbyClient()._get('/System/Logs')
    if not isinstance(files, list):
        return []
    return [row['Name'] for row in files if _log_name.fullmatch(row.get('Name', ''))]


def list_emby_logs():
    logs_dir = tautullby.CONFIG.PMS_LOGS_FOLDER
    if logs_dir and os.path.isdir(logs_dir):
        return sorted(file for file in os.listdir(logs_dir)
                      if _log_name.fullmatch(file) and os.path.isfile(os.path.join(logs_dir, file)))
    return _native_names()


def _resolve_log_file(name):
    if name in ('', 'Emby Media Server', 'Emby Server', 'server'):
        return 'embyserver.txt'
    if name in ('Emby Media Scanner', 'scanner'):
        return 'embyserver.txt'
    if '.' not in name:
        return name + '.log'
    return name


def get_log_file(name):
    name = _resolve_log_file(name)
    if not _log_name.fullmatch(name):
        return None
    logs_dir = tautullby.CONFIG.PMS_LOGS_FOLDER
    if logs_dir and os.path.isdir(logs_dir):
        path = os.path.join(logs_dir, name)
        if not helpers.is_subdir(path, logs_dir):
            return None
        try:
            with open(path, 'rb') as handle:
                return name, handle.read()
        except OSError:
            return None

    if name not in _native_names():
        return None
    response = EmbyClient().request('/System/Logs/Log', params={'Name': name})
    if response is not None and response.ok:
        return name, response.content
    return None


def get_log_tail(window=20, parsed=True, log_file=''):
    name = _resolve_log_file(log_file)
    if not _log_name.fullmatch(name):
        return []
    window = max(1, min(int(window), 10000))
    folder = tautullby.CONFIG.PMS_LOGS_FOLDER
    if folder and os.path.isdir(folder):
        path = os.path.join(folder, name)
        if not helpers.is_subdir(path, folder):
            return []
        try:
            with open(path, 'rb') as handle:
                lines = tail(handle, window)
        except OSError:
            return []
    else:
        result = get_log_file(name)
        if not result:
            return []
        _, payload = result
        lines = payload.splitlines()[-window:]

    decoded = [line.decode('utf-8', errors='replace').rstrip() for line in lines]
    if not parsed:
        return decoded
    return [list(match.groups()) if (match := _emby_log_line.match(line)) else ['', '', line]
            for line in decoded if line.strip()]


# http://stackoverflow.com/a/13790289/2405162
def tail(f, lines=1, _buffer=4098):
    """Tail a file and get X lines from the end"""
    # place holder for the lines found
    lines_found = []

    # block counter will be multiplied by buffer
    # to get the block size from the end
    block_counter = -1

    # loop until we find X lines
    while len(lines_found) < lines:
        try:
            f.seek(block_counter * _buffer, os.SEEK_END)
        except IOError:  # either file is too small, or too many lines requested
            f.seek(0)
            lines_found = f.readlines()
            break

        lines_found = f.readlines()

        # we found enough lines, get out
        if len(lines_found) > lines:
            break

        # decrement the block counter to get the
        # next X bytes
        block_counter -= 1

    return lines_found[-lines:]