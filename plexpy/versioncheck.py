# -*- coding: utf-8 -*-

#  This file is part of Tautulli.
#
#  Tautulli is free software: you can redistribute it and/or modify
#  it under the terms of the GNU General Public License as published by
#  the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.
#
#  Tautulli is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU General Public License for more details.
#
#  You should have received a copy of the GNU General Public License
#  along with Tautulli.  If not, see <http://www.gnu.org/licenses/>.

import json
import os
import platform
import re
import shutil
import subprocess
import tarfile
from urllib.parse import quote

import plexpy
from plexpy import common
from plexpy import helpers
from plexpy import logger
from plexpy import request


def runGit(args):

    if plexpy.CONFIG.GIT_PATH:
        git_locations = [plexpy.CONFIG.GIT_PATH]
    else:
        git_locations = ['git']

    if platform.system().lower() == 'darwin':
        git_locations.append('/usr/local/git/bin/git')

    output = err = None
    git_args = helpers.split_args(args)

    for cur_git in git_locations:
        cmd = [cur_git] + git_args

        try:
            logger.debug('Trying to execute: "' + ' '.join(cmd) + '" in ' + plexpy.PROG_DIR)
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, cwd=plexpy.PROG_DIR)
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
    remote, branch = plexpy.CONFIG.GIT_REMOTE, plexpy.CONFIG.GIT_BRANCH
    if not GIT_NAME_RE.fullmatch(remote or '') or not GIT_NAME_RE.fullmatch(branch or ''):
        logger.error('Invalid git remote or branch name, skipping git command.')
        return False
    output, err = runGit('remote')
    if remote not in (output or '').split():
        logger.error('Git remote "%s" does not exist, skipping git command.', remote)
        return False
    return True


def get_version():

    remote = plexpy.CONFIG.GIT_REMOTE or 'origin'
    branch = plexpy.CONFIG.GIT_BRANCH or 'main'
    if plexpy.FROZEN and common.PLATFORM in ('Windows', 'Darwin'):
        plexpy.INSTALL_TYPE = 'windows' if common.PLATFORM == 'Windows' else 'macos'
    elif os.path.exists(os.path.join(plexpy.PROG_DIR, '.git')):
        plexpy.INSTALL_TYPE = 'git'
        commit, _ = runGit('rev-parse HEAD')
        return commit if commit and re.fullmatch(r'[0-9a-f]{40,64}', commit) else None, remote, branch
    elif plexpy.DOCKER:
        plexpy.INSTALL_TYPE = 'docker'
    elif plexpy.SNAP:
        plexpy.INSTALL_TYPE = 'snap'
    elif plexpy.FLATPAK:
        plexpy.INSTALL_TYPE = 'flatpak'
    else:
        plexpy.INSTALL_TYPE = 'source'
    commit, _ = get_version_from_file()
    return commit, remote, branch


def checked_out_branch():
    branch, _ = runGit('branch --show-current')
    return branch


def get_version_from_file():
    version_file = os.path.join(plexpy.PROG_DIR, 'version.txt')
    branch_file = os.path.join(plexpy.PROG_DIR, 'branch.txt')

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

    if not plexpy.LATEST_VERSION:
        plexpy.UPDATE_AVAILABLE = None
    elif plexpy.LATEST_RELEASE and _release_version(plexpy.LATEST_RELEASE) > _release_version(common.RELEASE):
        plexpy.UPDATE_AVAILABLE = 'release'
    elif plexpy.COMMITS_BEHIND > 0 and not plexpy.SNAP and not plexpy.FLATPAK and not plexpy.FROZEN:
        plexpy.UPDATE_AVAILABLE = 'commit'
    else:
        plexpy.UPDATE_AVAILABLE = False

    if plexpy.WIN_SYS_TRAY_ICON:
        plexpy.WIN_SYS_TRAY_ICON.change_tray_update_icon()
    elif plexpy.MAC_SYS_TRAY_ICON:
        plexpy.MAC_SYS_TRAY_ICON.change_tray_update_icon()


def _release_version(tag):
    return helpers.version_to_tuple(tag.split('-', 1)[0])


def check_github(scheduler=False, notify=False, use_cache=False):
    plexpy.COMMITS_BEHIND = 0
    plexpy.LATEST_RELEASE = None
    plexpy.LATEST_VERSION = None
    branch = plexpy.CONFIG.GIT_BRANCH
    if not GIT_NAME_RE.fullmatch(branch or ''):
        logger.warning('Choose a valid Git branch to check for updates.')
        return plexpy.CURRENT_VERSION

    headers = {'Authorization': 'token ' + plexpy.CONFIG.GIT_TOKEN} if plexpy.CONFIG.GIT_TOKEN else {}
    repository = f'https://api.github.com/repos/{plexpy.CONFIG.GIT_USER}/{plexpy.CONFIG.GIT_REPO}'
    version = github_cache('version', use_cache=use_cache)
    if not version:
        version = request.request_json(f'{repository}/commits/{quote(branch, safe="")}', headers=headers, timeout=20,
                                       validator=lambda data: isinstance(data, dict))
        github_cache('version', github_data=version)
    if not isinstance(version, dict) or not version.get('sha'):
        logger.warning('Could not check the configured GitHub branch %s.', branch)
        return plexpy.CURRENT_VERSION

    plexpy.LATEST_VERSION = latest = version['sha']
    current = plexpy.CURRENT_VERSION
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
        plexpy.COMMITS_BEHIND = int(commits.get('ahead_by', 0))
        if not plexpy.COMMITS_BEHIND:
            return latest
        if branch == 'nightly' and (plexpy.DOCKER or plexpy.SNAP or plexpy.FLATPAK):
            for commit in reversed(commits.get('commits', [])):
                if '[skip ci]' not in commit['commit']['message']:
                    plexpy.LATEST_VERSION = commit['sha']
                    break
                plexpy.COMMITS_BEHIND = max(0, plexpy.COMMITS_BEHIND - 1)
            if not plexpy.COMMITS_BEHIND:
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
        plexpy.LATEST_RELEASE = release['tag_name']

    release_available = bool(release and _release_version(release['tag_name']) > _release_version(common.RELEASE))
    if notify and (plexpy.COMMITS_BEHIND or release_available):
        plexpy.NOTIFY_QUEUE.put({'notify_action': 'on_plexpyupdate',
                                 'plexpy_download_info': release or {
                                     'tag_name': latest[:12],
                                     'html_url': f'https://github.com/{plexpy.CONFIG.GIT_USER}/{plexpy.CONFIG.GIT_REPO}/commit/{latest}',
                                 },
                                 'plexpy_update_commit': plexpy.LATEST_VERSION,
                                 'plexpy_update_behind': plexpy.COMMITS_BEHIND})

    if (scheduler and plexpy.CONFIG.PLEXPY_AUTO_UPDATE
            and (plexpy.COMMITS_BEHIND or release_available)
            and not (plexpy.DOCKER or plexpy.SNAP or plexpy.FLATPAK or plexpy.FROZEN)
            and (plexpy.INSTALL_TYPE != 'git' or checked_out_branch() == branch)):
        logger.info('Running automatic update from %s.', branch)
        plexpy.shutdown(restart=True, update=True)

    return latest


def update():
    if plexpy.INSTALL_TYPE in ('docker', 'snap', 'flatpak', 'windows', 'macos'):
        logger.info('Tautullby cannot update itself for install type %s', plexpy.INSTALL_TYPE)
        return

    elif plexpy.INSTALL_TYPE == 'git':
        if not valid_git_refs():
            return
        if checked_out_branch() != plexpy.CONFIG.GIT_BRANCH:
            logger.warning('Check out %s in Settings before applying updates.', plexpy.CONFIG.GIT_BRANCH)
            return

        output, err = runGit('pull --ff-only {} {}'.format(plexpy.CONFIG.GIT_REMOTE,
                                                           plexpy.CONFIG.GIT_BRANCH))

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

    elif plexpy.INSTALL_TYPE == 'source':
        if not plexpy.LATEST_VERSION:
            logger.warning('Check for an update before downloading a source archive.')
            return
        tar_download_url = 'https://github.com/{}/{}/tarball/{}'.format(plexpy.CONFIG.GIT_USER,
                                                                        plexpy.CONFIG.GIT_REPO,
                                                                        quote(plexpy.LATEST_VERSION, safe=''))
        update_dir = os.path.join(plexpy.DATA_DIR, 'update')
        version_path = os.path.join(plexpy.PROG_DIR, 'version.txt')

        logger.info('Downloading update from: ' + tar_download_url)
        data = request.request_content(tar_download_url)

        if not data:
            logger.error("Unable to retrieve new version from '%s', can't update", tar_download_url)
            return

        download_name = plexpy.CONFIG.GIT_BRANCH.replace('/', '_') + '-github'
        tar_download_path = os.path.join(plexpy.DATA_DIR, download_name)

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
                new_path = os.path.join(plexpy.PROG_DIR, dirname, curfile)

                if os.path.isfile(new_path):
                    os.remove(new_path)
                os.renames(old_path, new_path)

        # Update version.txt
        try:
            with open(version_path, 'w') as f:
                f.write(str(plexpy.LATEST_VERSION))
        except IOError as e:
            logger.error(
                "Unable to write current version to version.txt, update not complete: %s",
                e
            )
            return

        clean_pyc()
        logger.info('Update extracted from the downloaded archive')


def reset_git_install():
    if plexpy.INSTALL_TYPE != 'git' or not valid_git_refs():
        return False

    owner, repo = plexpy.CONFIG.GIT_USER, plexpy.CONFIG.GIT_REPO
    if not all(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]*', field or '') for field in (owner, repo)):
        logger.error('Invalid GitHub repository name.')
        return False
    remote, branch = plexpy.CONFIG.GIT_REMOTE, plexpy.CONFIG.GIT_BRANCH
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
    if plexpy.INSTALL_TYPE != 'git' or not valid_git_refs():
        return False

    remote, branch = plexpy.CONFIG.GIT_REMOTE, plexpy.CONFIG.GIT_BRANCH
    commands = [f'fetch {remote}', f'checkout {branch}', f'pull --ff-only {remote} {branch}']
    for command in commands:
        output, _ = runGit(command)
        if output is None:
            logger.error('Unable to check out %s/%s.', remote, branch)
            return False
    return True


def github_cache(cache, github_data=None, use_cache=True):
    timestamp = helpers.timestamp()
    cache_filepath = os.path.join(plexpy.CONFIG.CACHE_DIR, 'github_{}.json'.format(cache))
    source = [plexpy.CONFIG.GIT_USER, plexpy.CONFIG.GIT_REPO, plexpy.CONFIG.GIT_BRANCH]
    if cache == 'commits':
        source.extend([plexpy.CURRENT_VERSION, plexpy.LATEST_VERSION])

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
                timestamp - cache_data['_cache_time'] < plexpy.CONFIG.CHECK_GITHUB_CACHE_SECONDS and
                cache_data['_release_version'] == common.RELEASE and cache_data.get('_source') == source
            ):
                logger.debug('Using cached GitHub %s data', cache)
                return cache_data['github_data']
        except:
            pass


def read_changelog(latest_only=False, since_prev_release=False):
    changelog_file = os.path.join(plexpy.PROG_DIR, 'CHANGELOG.md')

    if not os.path.isfile(changelog_file):
        return '<h4>Missing changelog file</h4>'

    try:
        output = ['']
        prev_level = 0

        latest_version_found = False

        header_pattern = re.compile(r'(^#+)\s(.+)')
        list_pattern = re.compile(r'(^[ \t]*\*\s)(.+)')

        beta_release = False
        prev_release = str(plexpy.PREV_RELEASE)

        with open(changelog_file, "r") as logfile:
            for line in logfile:
                line_header_match = re.search(header_pattern, line)
                line_list_match = re.search(list_pattern, line)

                if line_header_match:
                    header_level = str(len(line_header_match.group(1)))
                    header_text = line_header_match.group(2)

                    if header_text.lower() == 'changelog':
                        continue

                    if latest_version_found:
                        break
                    elif latest_only:
                        latest_version_found = True
                    elif since_prev_release:
                        previous_version = header_text.split(maxsplit=1)[0]
                        if prev_release.endswith('-beta') and not beta_release:
                            if prev_release == previous_version:
                                break
                            elif prev_release.removesuffix('-beta') == previous_version:
                                beta_release = True
                        elif prev_release.endswith('-beta') and beta_release:
                            break
                        elif prev_release == previous_version:
                            break

                    output[-1] += '<h' + header_level + '>' + header_text + '</h' + header_level + '>'

                elif line_list_match:
                    line_level = len(line_list_match.group(1)) // 2
                    line_text = line_list_match.group(2)

                    if line_level > prev_level:
                        output[-1] += '<ul>' * (line_level - prev_level) + '<li>' + line_text + '</li>'
                    elif line_level < prev_level:
                        output[-1] += '</ul>' * (prev_level - line_level) + '<li>' + line_text + '</li>'
                    else:
                        output[-1] += '<li>' + line_text + '</li>'

                    prev_level = line_level

                elif line.strip() == '' and prev_level:
                    output[-1] += '</ul>' * (prev_level)
                    output.append('')
                    prev_level = 0

        if since_prev_release:
            output.reverse()

        return ''.join(output)

    except IOError as e:
        logger.error('Tautullby Version Checker :: Unable to open changelog file. %s' % e)
        return '<h4>Unable to open changelog file</h4>'


def clean_pyc():
    logger.debug('Cleaning __pycache__ and .pyc files.')

    for root, dirs, files in os.walk(plexpy.PROG_DIR):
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
