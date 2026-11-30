from bs4 import BeautifulSoup
import pytest

import tautullby
from tautullby import versioncheck


@pytest.fixture
def changelog(tmp_path, monkeypatch):
    (tmp_path / 'CHANGELOG.md').write_text('''# Changelog

## 2026.1130.2019

New notes for Tautullby’s update.

### Newsletters

- Fixed **release notes** in `/api/v2`.
- See [documentation](https://example.com/docs).

```text
## This example is part of the release notes
```

<!-- Upstream notes marker -->
<script>alert('hidden')</script>

## 2026.1130.2012

### Emby and setup

- First release note

## v2.19.1 (2026-11-10)

* Upstream:
  * Nested entry

## v2.19.0 (2026-11-10)

* Older entry
''', encoding='utf-8')
    monkeypatch.setattr(tautullby, 'PROG_DIR', str(tmp_path))

    def render(**kwargs):
        return BeautifulSoup(versioncheck.read_changelog(**kwargs), 'html.parser')

    return render


def test_latest_changelog_keeps_markdown_under_its_release_heading(changelog):
    notes = changelog(latest_only=True)
    assert [heading.text for heading in notes.find_all('h2')] == ['2026.1130.2019']
    assert notes.p.text == 'New notes for Tautullby’s update.'
    assert notes.h3.text == 'Newsletters'
    assert notes.li.strong.text == 'release notes'
    assert notes.li.code.text == '/api/v2'
    assert notes.a['href'] == 'https://example.com/docs'
    assert notes.pre.code.text.strip() == '## This example is part of the release notes'
    assert 'Upstream notes marker' not in str(notes)
    assert not notes.find('script')


@pytest.mark.parametrize(('previous', 'headings'), [
    ('2026.1130.2012', ['2026.1130.2019']),
    ('v2.19.1', ['2026.1130.2012', '2026.1130.2019']),
    ('v2.19.1-beta', ['v2.19.1 (2026-11-10)', '2026.1130.2012', '2026.1130.2019']),
])
def test_update_changelog_filters_and_orders_whole_releases(changelog, monkeypatch, previous, headings):
    monkeypatch.setattr(tautullby, 'PREV_RELEASE', previous)
    notes = changelog(since_prev_release=True)
    assert [heading.text for heading in notes.find_all('h2')] == headings
    assert notes.find('h3', string='Newsletters').find_next_sibling('ul').li.strong.text == 'release notes'


def test_complete_changelog_keeps_legacy_nested_bullets(changelog):
    notes = changelog()
    assert [heading.text for heading in notes.find_all('h2')] == [
        '2026.1130.2019', '2026.1130.2012', 'v2.19.1 (2026-11-10)', 'v2.19.0 (2026-11-10)',
    ]
    assert notes.select_one('ul ul li').text == 'Nested entry'
