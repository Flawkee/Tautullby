"""Require a newer release version and matching notes on release branches."""

import argparse
from datetime import date
import re
import subprocess
import sys


RELEASE_BRANCHES = {'nightly', 'main'}
VERSION_FILE = 'tautullby/version.py'
CHANGELOG = 'CHANGELOG.md'


def git(*args):
    return subprocess.run(['git', *args], check=True, stdout=subprocess.PIPE).stdout.decode('utf-8')


def read_file(ref, path):
    return git('show', f'{ref}:{path}')


def version(source):
    match = re.search(r'^RELEASE_VERSION = "(\d{4})\.(\d{2})(\d{2})\.(\d{4})"[ \t]*$', source, re.M)
    if not match:
        raise ValueError(f'Set RELEASE_VERSION in {VERSION_FILE} to YYYY.MMDD.BBBB.')
    try:
        date(*map(int, match.group(1, 2, 3)))
    except ValueError as error:
        raise ValueError('RELEASE_VERSION must contain a valid calendar date.') from error
    year, month, day, build = match.groups()
    return f'{year}.{month}{day}.{build}'


def notes(changelog, release):
    sections = re.split(r'^##[ \t]+', changelog, flags=re.M)
    if len(sections) < 2:
        raise ValueError(f'Add a release heading for {release} to {CHANGELOG}.')
    heading, _, body = sections[1].partition('\n')
    if heading.strip() != release:
        raise ValueError(f'The first release heading in {CHANGELOG} must be ## {release}.')
    body = re.sub(r'<!--.*?-->', '', body, flags=re.S)
    if not any(re.search(r'\w', line) for line in body.splitlines() if not line.lstrip().startswith('#')):
        raise ValueError(f'Add release notes under ## {release} in {CHANGELOG}.')


def validate(base, head):
    previous = version(read_file(base, VERSION_FILE))
    current = version(read_file(head, VERSION_FILE))
    if current <= previous:
        raise ValueError(f'Release version {current} must be newer than {previous}.')
    changelog = read_file(head, CHANGELOG)
    notes(changelog, current)
    if re.search(rf'^##[ \t]+{re.escape(current)}[ \t]*$', read_file(base, CHANGELOG), re.M):
        raise ValueError(f'Release notes for {current} already exist on the target branch.')
    return current


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--staged', action='store_true', help='Validate staged changes on release branches')
    parser.add_argument('--base', help='Current target branch commit')
    parser.add_argument('--head', help='Proposed release commit')
    args = parser.parse_args()
    if args.staged == bool(args.base or args.head) or bool(args.base) != bool(args.head):
        parser.error('Use --staged or provide both --base and --head.')
    try:
        if args.staged:
            branch = git('rev-parse', '--abbrev-ref', 'HEAD').strip()
            if branch not in RELEASE_BRANCHES:
                return 0
        release = validate('HEAD' if args.staged else args.base, '' if args.staged else args.head)
    except (ValueError, subprocess.CalledProcessError) as error:
        print(f'Release metadata check failed. {error}', file=sys.stderr)
        return 1
    print(f'Release version and notes verified for {release}.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
