---
title: Multiple Emby instances
---

Open **Settings → Emby Instances**, below **Web Interface**, to add a server or expand an existing server's settings. Enter the host and port or paste the full URL into the host field. Add the API key and the public Emby Web URL used in notifications. Use **Test connection** to verify the server before you save. Each instance has its own connection, image cache, logs, update checks, and refresh intervals.

Select an instance beside the logo to use its dashboard, libraries, history, agents, and settings. **All** uses the same dashboard to show combined Activity, Watch Statistics, Library Statistics, and Recently Added. Badges identify the source servers. Opening an instance-specific settings tab from **All** selects the default instance. Offline instances retain their recorded history.

The search bar searches the selected instance. In **All**, it searches every enabled instance. Titles with matching provider IDs share a poster with a badge for each server. Select a badge to open that server's copy.

Select **Make this the default instance** when adding a server, or expand an enabled server and choose **Set as default**. The default is preselected at Emby sign-in and serves API requests that omit an `instance_id`. When **Allow Emby Admin Login** is enabled on an instance, an Emby administrator who signs in through that instance can manage all Tautullby settings and instances. Guest accounts stay scoped to their sign-in instance.

Each server has independent agents, preferences, email overrides, and delivery history. If the same address receives mail from two servers, each email’s preferences link applies to its sending server. Use the individual instance’s settings to manage its newsletter and notification agents. Shared settings such as General, 3rd Party APIs, and Import & Backups are available with any instance selected.

## Data and backups

On upgrade, Tautullby registers the existing server as the default instance automatically. It keeps the original configuration and database in place and saves recovery copies in `.upgrade-backup/before-emby-instances`. The dashboard stays in single-server mode until a second instance is enabled. Each additional instance keeps its own data under the Tautullby data directory.

Disable an instance to stop monitoring and delivery. A disabled instance can be archived to retain its data or permanently deleted. Permanent deletion clears the instance's configuration and local data on restart. Existing backups are retained. Choose another default before disabling the current default.

**Back up all instances** saves an installation archive to the configured backup folder. It contains the registry, configuration, databases, and generated files used by each instance. Protect this archive like your configuration file because it includes credentials.

Restore into an empty data directory, then launch Tautullby with that directory.

```sh
python3 Tautullby.py --restore-backup /path/to/backup.zip --datadir /path/to/restored-data
python3 Tautullby.py --datadir /path/to/restored-data
```

## Combined reporting

Combined rankings group movies and series with matching provider IDs. Conflicting or unavailable identifiers leave separate entries. Total viewers are combined across servers only when Emby exposes the same verified Connect account ID on both memberships.

**All** uses the standard Libraries, Users, History, and Graphs pages. Instance badges identify the source of table rows. Viewer and library filter options show the instance name so you can distinguish memberships and libraries across servers. Individual links and edits stay scoped to their source.

**Home → Watch Statistics → Top Genres by Play Count** ranks genres over the selected dashboard period. Each play counts toward every genre tagged on its title. In **All**, badges show which servers contributed plays. Personal Viewing Recaps use genres from the recipient's recorded playback on that server.

Use `cmd=get_instances` in `/api/v2` to find IDs. Pass `instance_id` to target a server, or `instance_id=all` for supported aggregate reads such as `get_activity`, `get_history`, and `get_plays_by_genre`.
