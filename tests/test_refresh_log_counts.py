"""The refresh summary lines count what Emby returned and what was new.

The loops in refresh_users and refresh_libraries must keep the lists
that the summary lines count.
"""

import tautullby
from tautullby import libraries, emby_accounts, pmsconnect, users

from tests.test_archive_users import FakeEmbyAccounts
from tests.test_history_table import seed_history


def info_messages(caplog, prefix):
    return [record.getMessage() for record in caplog.records
            if record.levelname == "INFO" and record.getMessage().startswith(prefix)]


def test_refresh_users_logs_the_returned_and_new_counts(app_db, monkeypatch, caplog):
    seed_history(app_db)
    tautullby.CONFIG.PMS_IDENTIFIER = "server"
    monkeypatch.setattr(emby_accounts, "EmbyAccounts", lambda: FakeEmbyAccounts([1, 2, 3, 4]))

    with caplog.at_level("INFO", logger="tautullby"):
        assert users.refresh_users() is True

    assert info_messages(caplog, "Tautullby Users :: Users list refreshed") == [
        "Tautullby Users :: Users list refreshed. 4 users returned, 2 new."]


class FakePmsConnect:
    def get_library_details(self):
        return [{"section_id": section_id, "section_name": "Library %d" % section_id,
                 "section_type": "movie", "agent": "", "thumb": "", "art": "",
                 "count": 0, "is_active": 1}
                for section_id in (1, 2, 3)]


def test_refresh_libraries_logs_the_returned_and_new_counts(app_db, monkeypatch, caplog):
    tautullby.CONFIG.PMS_IDENTIFIER = "server"
    tautullby.CONFIG.HOME_LIBRARY_CARDS = [1]
    app_db.action("INSERT INTO library_sections (server_id, section_id, section_name, section_type) "
                  "VALUES ('server', 1, 'Library 1', 'movie')")
    monkeypatch.setattr(pmsconnect, "PmsConnect", FakePmsConnect)

    with caplog.at_level("INFO", logger="tautullby"):
        assert libraries.refresh_libraries() is True

    assert info_messages(caplog, "Tautullby Libraries :: Libraries list refreshed") == [
        "Tautullby Libraries :: Libraries list refreshed. 3 libraries returned, 2 new."]
    assert tautullby.CONFIG.HOME_LIBRARY_CARDS == [1, 2, 3]
