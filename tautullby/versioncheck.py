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

import json
import os
import platform
import re
import shutil
import subprocess
import tarfile
from urllib.parse import quote

from markdown_it import MarkdownIt

import tautullby
from tautullby import common
from tautullby import helpers
from tautullby import logger
from tautullby import request


def runGit(args):

    if tautullby.CONFIG.GIT_PATH:
        git_locations = [tautullby.CONFIG.GIT_PATH]
    else:
        git_locations = ['git']

    if platform.system().lower() == 'darwin':
        git_locations.append('/usr/local/git/bin/git')

    output = err = None
    git_args = helpers.split_args(args)

    for cur_git in git_locations:
        cmd = [cur_git] + git_args

        try:
            logger.debug('Trying to execute: "' + ' '.join(cmd) + '" in ' + tautullby.PROG_DIR)
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, cwd=tautullby.PROG_DIR)
            output, err = p.communicate()
            output = output.strip().decode()

            logger.debug('Git output: ' + output)
        except OSError:
            logger.warn('Command failed: %s', cmd)
            continue

        if 'not found' in output or "not recognized as an internal or external command" in output:
            logger.warn('Unable to find git with command: %s', cmd)
            output = None
        elif p.returncode or 'fatal:' in output or err:
            logger.error('Git returned bad info. Are you sure this is a git installation? %s', err or output)
            output = None
        else:
            break

    return output, err


GIT_NAME_RE = re.compile(r'\w[\w./@+-]*')


def valid_git_refs():
    """Return True if GIT_REMOTE and GIT_BRANCH are safe to pass to git as single arguments."""
    remote, branch = tautullby.CONFIG.GIT_REMOTE, tautullby.CONFIG.GIT_BRANCH
    if not GIT_NAME_RE.fullmatch(remote or '') or not GIT_NAME_RE.fullmatch(branch or ''):
        logger.error('Invalid git remote or branch name, skipping git command.')
        return False
    output, err = runGit('remote')
    if remote not in (output or '').split():
        logger.error('Git remote "%s" does not exist, skipping git command.', remote)
        return False
    return True


def get_version():

    remote = tautullby.CONFIG.GIT_REMOTE or 'origin'
    branch = tautullby.CONFIG.GIT_BRANCH or 'main'
    if tautullby.FROZEN and common.PLATFORM in ('Windows', 'Darwin'):
        tautullby.INSTALL_TYPE = 'windows' if common.PLATFORM == 'Windows' else 'macos'
    elif os.path.exists(os.path.join(tautullby.PROG_DIR, '.git')):
        tautullby.INSTALL_TYPE = 'git'
        commit, _ = runGit('rev-parse HEAD')
        return commit if commit and re.fullmatch(r'[0-9a-f]{40,64}', commit) else None, remote, branch
    elif tautullby.DOCKER:
        tautullby.INSTALL_TYPE = 'docker'
    elif tautullby.SNAP:
        tautullby.INSTALL_TYPE = 'snap'
    elif tautullby.FLATPAK:
        tautullby.INSTALL_TYPE = 'flatpak'
    else:
        tautullby.INSTALL_TYPE = 'source'
    commit, _ = get_version_from_file()
    return commit, remote, branch


def checked_out_branch():
    branch, _ = runGit('branch --show-current')
    return branch


def get_version_from_file():
    version_file = os.path.join(tautullby.PROG_DIR, 'version.txt')
    branch_file = os.path.join(tautullby.PROG_DIR, 'branch.txt')

    if os.path.isfile(version_file):
        with open(version_file, 'r') as f:
            current_version = f.read().strip(' \n\r')
    else:
        current_version = None

    if os.path.isfile(branch_file):
        with open(branch_file, 'r') as f:
            current_branch = f.read().strip(' \n\r')
    else:
        current_branch = common.BRANCH

    return current_version, current_branch


def check_update(scheduler=False, notify=False, use_cache=False):
    check_github(scheduler=scheduler, notify=notify, use_cache=use_cache)

    if not tautullby.LATEST_VERSION:
        tautullby.UPDATE_AVAILABLE = None
    elif tautullby.LATEST_RELEASE and _release_version(tautullby.LATEST_RELEASE) > _release_version(common.RELEASE):
        tautullby.UPDATE_AVAILABLE = 'release'
    elif tautullby.COMMITS_BEHIND > 0 and not tautullby.SNAP and not tautullby.FLATPAK and not tautullby.FROZEN:
        tautullby.UPDATE_AVAILABLE = 'commit'
    else:
        tautullby.UPDATE_AVAILABLE = False

    if tautullby.WIN_SYS_TRAY_ICON:
        tautullby.WIN_SYS_TRAY_ICON.change_tray_update_icon()
    elif tautullby.MAC_SYS_TRAY_ICON:
        tautullby.MAC_SYS_TRAY_ICON.change_tray_update_icon()


def _release_version(tag):
    return helpers.version_to_tuple(tag.split('-', 1)[0])


def check_github(scheduler=False, notify=False, use_cache=False):
    tautullby.COMMITS_BEHIND = 0
    tautullby.LATEST_RELEASE = None
    tautullby.LATEST_VERSION = None
    branch = tautullby.CONFIG.GIT_BRANCH
    if not GIT_NAME_RE.fullmatch(branch or ''):
        logger.warning('Choose a valid Git branch to check for updates.')
        return tautullby.CURRENT_VERSION

    headers = {'Authorization': 'token ' + tautullby.CONFIG.GIT_TOKEN} if tautullby.CONFIG.GIT_TOKEN else {}
    repository = f'https://api.github.com/repos/{tautullby.CONFIG.GIT_USER}/{tautullby.CONFIG.GIT_REPO}'
    version = github_cache('version', use_cache=use_cache)
    if not version:
        version = request.request_json(f'{repository}/commits/{quote(branch, safe="")}', headers=headers, timeout=20,
                                       validator=lambda data: isinstance(data, dict))
        github_cache('version', github_data=version)
    if not isinstance(version, dict) or not version.get('sha'):
        logger.warning('Could not check the configured GitHub branch %s.', branch)
        return tautullby.CURRENT_VERSION

    tautullby.LATEST_VERSION = latest = version['sha']
    current = tautullby.CURRENT_VERSION
    if current == latest:
        return latest

    if current:
        commits = github_cache('commits', use_cache=use_cache)
        if not commits:
            commits = request.request_json(f'{repository}/compare/{current}...{latest}', headers=headers, timeout=20,
                                           whitelist_status_code=404, validator=lambda data: isinstance(data, dict))
            github_cache('commits', github_data=commits)
        if not isinstance(commits, dict) or commits.get('status') not in (None, 'ahead'):
            logger.info('The configured branch %s cannot be fast-forwarded from the installed commit.', branch)
            return latest
        tautullby.COMMITS_BEHIND = int(commits.get('ahead_by', 0))
        if not tautullby.COMMITS_BEHIND:
            return latest
        if branch == 'nightly' and (tautullby.DOCKER or tautullby.SNAP or tautullby.FLATPAK):
            for commit in reversed(commits.get('commits', [])):
                if '[skip ci]' not in commit['commit']['message']:
                    tautullby.LATEST_VERSION = commit['sha']
                    break
                tautullby.COMMITS_BEHIND = max(0, tautullby.COMMITS_BEHIND - 1)
            if not tautullby.COMMITS_BEHIND:
                return latest

    releases = github_cache('releases', use_cache=use_cache)
    if releases is None:
        releases = request.request_json(f'{repository}/releases', headers=headers, timeout=20,
                                        whitelist_status_code=404, validator=lambda data: isinstance(data, list))
        github_cache('releases', github_data=releases)
    candidates = [release for release in releases or []
                  if not release.get('draft')
                  and release.get('target_commitish') in (branch, latest)
                  and bool(release.get('prerelease')) == (branch != 'main')
                  and release.get('tag_name')]
    release = max(candidates, key=lambda item: _release_version(item['tag_name']), default=None)
    if release:
        tautullby.LATEST_RELEASE = release['tag_name']

    release_available = bool(release and _release_version(release['tag_name']) > _release_version(common.RELEASE))
    if notify and (tautullby.COMMITS_BEHIND or release_available):
        tautullby.NOTIFY_QUEUE.put({'notify_action': 'on_tautullbyupdate',
                                 'tautullby_download_info': release or {
                                     'tag_name': latest[:12],
                                     'html_url': f'https://github.com/{tautullby.CONFIG.GIT_USER}/{tautullby.CONFIG.GIT_REPO}/commit/{latest}',
                                 },
                                 'tautullby_update_commit': tautullby.LATEST_VERSION,
                                 'tautullby_update_behind': tautullby.COMMITS_BEHIND})

    if (scheduler and tautullby.CONFIG.TAUTULLBY_AUTO_UPDATE
            and (tautullby.COMMITS_BEHIND or release_available)
            and not (tautullby.DOCKER or tautullby.SNAP or tautullby.FLATPAK or tautullby.FROZEN)
            and (tautullby.INSTALL_TYPE != 'git' or checked_out_branch() == branch)):
        logger.info('Running automatic update from %s.', branch)
        tautullby.shutdown(restart=True, update=True)

    return latest


def update():
    if tautullby.INSTALL_TYPE in ('docker', 'snap', 'flatpak', 'windows', 'macos'):
        logger.info('Tautullby cannot update itself for install type %s', tautullby.INSTALL_TYPE)
        return

    elif tautullby.INSTALL_TYPE == 'git':
        if not valid_git_refs():
            return
        if checked_out_branch() != tautullby.CONFIG.GIT_BRANCH:
            logger.warning('Check out %s in Settings before applying updates.', tautullby.CONFIG.GIT_BRANCH)
            return

        output, err = runGit('pull --ff-only {} {}'.format(tautullby.CONFIG.GIT_REMOTE,
                                                           tautullby.CONFIG.GIT_BRANCH))

        if not output:
            logger.error('Unable to download latest version')
            return

        for line in output.split('\n'):
            if 'Already up-to-date.' in line or 'Already up to date.' in line:
                logger.info('No update available, not updating')
                return
            elif line.endswith(('Aborting', 'Aborting.')):
                logger.error('Unable to update from git: ' + line)
                return

        clean_pyc()
        logger.info('Update downloaded from git')

    elif tautullby.INSTALL_TYPE == 'source':
        if not tautullby.LATEST_VERSION:
            logger.warning('Check for an update before downloading a source archive.')
            return
        tar_download_url = 'https://github.com/{}/{}/tarball/{}'.format(tautullby.CONFIG.GIT_USER,
                                                                        tautullby.CONFIG.GIT_REPO,
                                                                        quote(tautullby.LATEST_VERSION, safe=''))
        update_dir = os.path.join(tautullby.DATA_DIR, 'update')
        version_path = os.path.join(tautullby.PROG_DIR, 'version.txt')

        logger.info('Downloading update from: ' + tar_download_url)
        data = request.request_content(tar_download_url)

        if not data:
            logger.error("Unable to retrieve new version from '%s', can't update", tar_download_url)
            return

        download_name = tautullby.CONFIG.GIT_BRANCH.replace('/', '_') + '-github'
        tar_download_path = os.path.join(tautullby.DATA_DIR, download_name)

        # Save tar to disk
        with open(tar_download_path, 'wb') as f:
            f.write(data)

        # Extract the tar to update folder
        logger.info('Extracting file: ' + tar_download_path)
        tar = None
        shutil.rmtree(update_dir, ignore_errors=True)
        try:
            tar = tarfile.open(tar_download_path)
            safe_extract(tar, update_dir)
        except (ValueError, tarfile.TarError, OSError, EOFError) as e:
            logger.error('Invalid update archive: %s', e)
            if tar:
                tar.close()
            os.remove(tar_download_path)
            return
        else:
            tar.close()

        # Delete the tar.gz
        logger.info('Deleting file: ' + tar_download_path)
        os.remove(tar_download_path)

        # Find update dir name
        update_dir_contents = [x for x in os.listdir(update_dir) if os.path.isdir(os.path.join(update_dir, x))]
        if len(update_dir_contents) != 1:
            logger.error("Invalid update data, update failed: " + str(update_dir_contents))
            return
        content_dir = os.path.join(update_dir, update_dir_contents[0])

        # walk temp folder and move files to main folder
        for dirname, dirnames, filenames in os.walk(content_dir):
            dirname = dirname[len(content_dir) + 1:]
            for curfile in filenames:
                old_path = os.path.join(content_dir, dirname, curfile)
                new_path = os.path.join(tautullby.PROG_DIR, dirname, curfile)

                if os.path.isfile(new_path):
                    os.remove(new_path)
                os.renames(old_path, new_path)

        # Update version.txt
        try:
            with open(version_path, 'w') as f:
                f.write(str(tautullby.LATEST_VERSION))
        except IOError as e:
            logger.error(
                "Unable to write current version to version.txt, update not complete: %s",
                e
            )
            return

        clean_pyc()
        logger.info('Update extracted from the downloaded archive')


def reset_git_install():
    if tautullby.INSTALL_TYPE != 'git' or not valid_git_refs():
        return False

    owner, repo = tautullby.CONFIG.GIT_USER, tautullby.CONFIG.GIT_REPO
    if not all(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]*', field or '') for field in (owner, repo)):
        logger.error('Invalid GitHub repository name.')
        return False
    remote, branch = tautullby.CONFIG.GIT_REMOTE, tautullby.CONFIG.GIT_BRANCH
    if checked_out_branch() != branch:
        logger.warning('Check out %s in Settings before repairing the installation.', branch)
        return False

    for command in (f'remote set-url {remote} https://github.com/{owner}/{repo}.git',
                    f'fetch {remote}', f'branch -u {remote}/{branch}', f'reset --hard {remote}/{branch}'):
        output, _ = runGit(command)
        if output is None:
            logger.error('Unable to repair the Git installation.')
            return False
    clean_pyc()
    logger.info('Tautullby installation restored from %s/%s.', remote, branch)
    return True


def checkout_git_branch():
    if tautullby.INSTALL_TYPE != 'git' or not valid_git_refs():
        return False

    remote, branch = tautullby.CONFIG.GIT_REMOTE, tautullby.CONFIG.GIT_BRANCH
    commands = [f'fetch {remote}', f'checkout {branch}', f'pull --ff-only {remote} {branch}']
    for command in commands:
        output, _ = runGit(command)
        if output is None:
            logger.error('Unable to check out %s/%s.', remote, branch)
            return False
    return True


def github_cache(cache, github_data=None, use_cache=True):
    timestamp = helpers.timestamp()
    cache_filepath = os.path.join(tautullby.CONFIG.CACHE_DIR, 'github_{}.json'.format(cache))
    source = [tautullby.CONFIG.GIT_USER, tautullby.CONFIG.GIT_REPO, tautullby.CONFIG.GIT_BRANCH]
    if cache == 'commits':
        source.extend([tautullby.CURRENT_VERSION, tautullby.LATEST_VERSION])

    if github_data is not None:
        cache_data = {'github_data': github_data, '_source': source,
                      '_cache_time': timestamp,
                      '_release_version': common.RELEASE}
        try:
            with open(cache_filepath, 'w', encoding='utf-8') as cache_file:
                json.dump(cache_data, cache_file)
        except Exception as e:
            logger.debug('Unable to write GitHub %s cache: %s', cache, e, exc_info=True)
    else:
        if not use_cache:
            return
        try:
            with open(cache_filepath, 'r', encoding='utf-8') as cache_file:
                cache_data = json.load(cache_file)
            if (
                timestamp - cache_data['_cache_time'] < tautullby.CONFIG.CHECK_GITHUB_CACHE_SECONDS and
                cache_data['_release_version'] == common.RELEASE and cache_data.get('_source') == source
            ):
                logger.debug('Using cached GitHub %s data', cache)
                return cache_data['github_data']
        except:
            pass


def read_changelog(latest_only=False, since_prev_release=False):
    changelog_file = os.path.join(tautullby.PROG_DIR, 'CHANGELOG.md')

    if not os.path.isfile(changelog_file):
        return '<h4>Missing changelog file</h4>'

    try:
        with open(changelog_file, encoding='utf-8') as logfile:
            source = logfile.read()
    except OSError as e:
        logger.error('Tautullby Version Checker :: Unable to open changelog file. %s' % e)
        return '<h4>Unable to open changelog file</h4>'

    markdown = MarkdownIt('commonmark')
    # Recognize comments and HTML while parsing, but only render Markdown content in the UI.
    markdown.renderer.rules['html_block'] = markdown.renderer.rules['html_inline'] = lambda *args: ''
    env = {}
    tokens = markdown.parse(source, env)
    boundaries = [index for index, token in enumerate(tokens)
                  if token.type == 'heading_open' and token.tag == 'h2' and token.level == 0]
    previous = str(tautullby.PREV_RELEASE)
    releases = []
    for start, end in zip(boundaries, boundaries[1:] + [len(tokens)]):
        section = tokens[start:end]
        heading = section[1].content
        version = heading.split(maxsplit=1)[0] if heading else ''
        if since_prev_release and not latest_only and version == previous:
            break
        releases.append(section)
        if latest_only or (since_prev_release and previous.endswith('-beta') and version == previous.removesuffix('-beta')):
            break

    if since_prev_release:
        releases.reverse()
    return markdown.renderer.render([token for section in releases for token in section], markdown.options, env)


def clean_pyc():
    logger.debug('Cleaning __pycache__ and .pyc files.')

    for root, dirs, files in os.walk(tautullby.PROG_DIR):
        for _dir in dirs:
            if _dir.lower() == '__pycache__':
                dirpath = os.path.join(root, _dir)
                try:
                    shutil.rmtree(dirpath)
                except OSError as e:
                    logger.warn('Failed to remove directory %s: %s', dirpath, e)

        for _file in files:
            if _file.lower().endswith('.pyc'):
                filepath = os.path.join(root, _file)
                try:
                    os.remove(filepath)
                except OSError as e:
                    logger.warn('Failed to remove file %s: %s', filepath, e)


def safe_extract(tar, path):
    if not hasattr(tarfile, 'data_filter'):
        raise ValueError('Python 3.11.4 or later is required to extract updates. Update Python and try again.')

    try:
        tar.extractall(path, filter='data')
    except tarfile.FilterError as e:
        raise ValueError(str(e)) from e
