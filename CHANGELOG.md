# Changelog

## 2026.1201.1038

- Monitor multiple Emby servers from one installation. The All dashboard uses the same cards for combined activity, watch statistics, library statistics, and recently added media, with badges identifying source servers.
- All uses the standard Libraries, Users, History, and Graphs pages. Row links and edits target the source instance, and playback graphs combine the selected servers and viewers.
- Each instance keeps its own Emby connection, user permissions, notification agents, newsletter deliveries, and subscriptions. Existing installations retain their data as the first instance.
- Manage connections, monitoring, and the default server under Emby Instances, with per-setting help and the shared Settings toolbar. Instance-specific settings show the server name and open on the default instance from All.
- Keep shared admin settings editable from every Emby instance and load dashboard artwork from the server that owns it.
- Fixed a Watch Statistics security issue in poster links and hover labels.
- Search within the selected Emby instance or across all enabled servers. Result badges open each server's copy of a title.
- Emby administrators can manage all Tautullby instances and open release notes when Emby Admin Login is enabled on their sign-in instance.
- Disable an instance, then archive its data or permanently delete it on restart.
- Find Top Genres by Play Count under Watch Statistics. Personal Viewing Recaps include the recipient’s top genres. Back up all configured instances together.
- Updated the README and hosted docs with a dashboard preview and instructions for installing, upgrading, and moving multi-instance setups.

## 2026.1130.2254

- Require a newer release version and matching changelog entry for changes to `nightly` and promotions to `main`.

## 2026.1130.2242

- Standardized Tautullby and Emby names across the app, installation files, and documentation. Exports, collections, and playlists now use an Emby-backed media reader.
- Existing installs migrate automatically on first start. The upgrade renames the database, logs, and backups while preserving history, users, and newsletter settings. Recovery copies of the previous database and configuration are saved in `.upgrade-backup`.
- Existing API integrations and configured notification scripts can keep using their previous commands and settings.
- Added hosted documentation and Docker installation instructions, including Compose examples and release channel tags.

## 2026.1130.2019

- Fixed the update dialog and Settings changelog so release notes display paragraphs, bullet lists, and inline formatting under their headings.

## 2026.1130.2012

Tautullby brings playback monitoring, watch history, and recently added media to Emby Server. Existing integrations can keep using the retained `/api/v2` commands and response fields, which now carry Emby item and user IDs.

### Emby and setup

- Sign in with an Emby Server username and password. Users are imported whether or not they use Emby Connect. Admins can set a delivery email or override a linked address.
- Sessions paused at the same position for 30 minutes drop off the Activity dashboard and reappear when playback resumes.
- The setup wizard now configures the public Tautullby URL, Emby Web URL, image hosting, and optional custom PNG branding. New installs generate a `tautullby` setup login and print it in the service log.
- The app and newsletters use an Emby-green theme. Anonymous analytics, and unused notification integrations have been removed. Fixed a stale CSRF cookie issue that could block sign-in.

### Newsletters

- **Recently Added** shares new titles from selected Emby libraries.
- **Most Watched** ranks movies and series by unique viewers and play count. Weekly or monthly reports include movie, series, and episode counts with watch times.
- **Your Viewing Recap** sends each viewer a private weekly, monthly, or yearly report with their top titles, server rankings limited to their library access, and a comparison with other active viewers.
- **Catch Up on Your Shows** sends a weekly list of new unwatched episodes from shows the viewer follows through their watch history. It skips episodes already watched or previously emailed.
- Empty reports are skipped. Recipients can join or leave eligible newsletters through a reusable 30-day link, and changes appear in the agent’s recipient list. All newsletters use the Emby server name and support self-hosted or embedded posters.

### Administration and updates

- **Server utilization** shows CPU, memory, disk capacity and throughput, and network activity on Linux and Windows. Its on-demand process monitor supports sorting, filtering, process details, and pausing live collection.
- **Factory Reset** requires explicit confirmation, clears managed app data, and returns to setup. The new credentials can be copied before restart and are written to the service log.
- Update checks follow the configured channel, with `main` for production and `nightly` for prereleases.
