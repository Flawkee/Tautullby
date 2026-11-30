import pytest

from scripts import check_release_metadata as release


def proposed(version, body='- Versioned release.'):
    return f'# Changelog\n\n## {version}\n\n{body}\n'


def source(version):
    return f'RELEASE_VERSION = "{version}"\n'


def check(monkeypatch, base, head, changelog):
    revisions = {
        ('base', release.VERSION_FILE): source(base),
        ('base', release.CHANGELOG): proposed(base),
        ('head', release.VERSION_FILE): source(head),
        ('head', release.CHANGELOG): changelog,
    }
    monkeypatch.setattr(release, 'read_file', lambda ref, path: revisions[ref, path])
    return release.validate('base', 'head')


def test_promotion_carries_newer_version_and_notes(monkeypatch):
    assert check(monkeypatch, '2026.1130.2242', '2026.1201.0000', proposed('2026.1201.0000')) == '2026.1201.0000'


def test_notes_may_use_markdown_formatting():
    release.notes(proposed('2026.1130.2254', '- **Setup** now validates the release.'), '2026.1130.2254')


@pytest.mark.parametrize(('head', 'changelog', 'message'), [
    ('2026.1130.2242', proposed('2026.1130.2242'), 'must be newer'),
    ('2026.1130.2241', proposed('2026.1130.2241'), 'must be newer'),
    ('2026.1130.2243', proposed('2026.1130.2242'), 'first release heading'),
    ('2026.1130.2243', proposed('2026.1130.2243', ''), 'Add release notes'),
    ('2026.1130.2243', proposed('2026.1130.2243', '<!-- pending -->'), 'Add release notes'),
    ('2026.1131.2243', proposed('2026.1131.2243'), 'valid calendar date'),
])
def test_rejects_incomplete_release_metadata(monkeypatch, head, changelog, message):
    with pytest.raises(ValueError, match=message):
        check(monkeypatch, '2026.1130.2242', head, changelog)
