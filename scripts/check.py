"""Run the source checks shared by the pre-commit hook and CI."""

import argparse
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parent.parent
PYTHON_DIRS = ('tautullby/', 'scripts/', 'tests/')
PYTHON_FILES = {'Tautullby.py', 'website/generate-docs.py'}
JS_DIRS = ('data/interfaces/default/js/', 'scripts/', 'website/src/')
JS_FILES = {'website/docusaurus.config.js', 'website/generate-docs.cjs', 'website/sidebars.js'}


def git(*args):
    return subprocess.run(['git', *args], cwd=ROOT, check=True, stdout=subprocess.PIPE).stdout


def check(paths, directory):
    python = [path for path in paths if path.endswith('.py') and (path.startswith(PYTHON_DIRS) or path in PYTHON_FILES)]
    javascript = [path for path in paths if path.endswith(('.js', '.mjs', '.cjs'))
                  and (path.startswith(JS_DIRS) or path in JS_FILES)]
    workflows = [path for path in paths if path.startswith('.github/workflows/') and path.endswith(('.yml', '.yaml'))]

    if python:
        if importlib.util.find_spec('ruff') is None:
            raise RuntimeError('Install Ruff with python -m pip install -r requirements-dev.txt.')
        subprocess.run([sys.executable, '-m', 'ruff', 'check', '--isolated', '--target-version=py311',
                        '--select=E9,F63,F7,F82', *python],
                       cwd=directory, check=True)

    if javascript:
        node = shutil.which('node')
        if not node:
            raise RuntimeError('Install Node.js to validate JavaScript changes.')
        subprocess.run([node, str(ROOT / 'scripts/check-javascript.cjs'), *javascript], cwd=directory, check=True)

    if workflows:
        git_dir = Path(os.fsdecode(git('rev-parse', '--path-format=absolute', '--git-common-dir')).strip())
        local_tool = git_dir / 'tautullby-tools' / ('actionlint.exe' if os.name == 'nt' else 'actionlint')
        actionlint = shutil.which('actionlint') or (str(local_tool) if local_tool.is_file() else None)
        if not actionlint:
            raise RuntimeError('Install actionlint on PATH or in the Git directory under tautullby-tools.')
        subprocess.run([actionlint, '-shellcheck=', '-pyflakes=', *workflows], cwd=directory, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--staged', action='store_true', help='Check the files in the Git index')
    staged = parser.parse_args().staged
    try:
        if staged:
            subprocess.run(['git', 'diff', '--cached', '--check'], cwd=ROOT, check=True)
            entries = git('diff', '--cached', '--name-only', '--diff-filter=ACMR', '-z')
        else:
            entries = git('ls-files', '-z')
        paths = sorted(set(os.fsdecode(entries).split('\0')) - {''})

        if staged:
            with tempfile.TemporaryDirectory(prefix='tautullby-check-') as temporary:
                directory = Path(temporary)
                files = [path for path in paths if path.endswith(('.py', '.js', '.mjs', '.cjs', '.yml', '.yaml'))]
                for path in files:
                    target = directory / path
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(git('show', f':{path}'))
                check(files, directory)
        else:
            check([path for path in paths if (ROOT / path).is_file()], ROOT)
    except subprocess.CalledProcessError as error:
        return error.returncode
    except RuntimeError as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
