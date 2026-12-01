---
title: Multiple Emby instances
---

Use **Settings → Emby Instances** to add a server. Enter its Emby URL and API key, and add its public Emby Web URL for links in emails. **Test connection** checks the server before saving. Select an instance beside the logo to use its dashboard, libraries, history, agents, and settings. **All** combines the enabled instances. Offline instances retain their recorded history.

Administrators set the default server on this page. The default is preselected at Emby sign-in and serves API requests that omit an `instance_id`. Changing it also changes which server those existing API requests use. When **Allow Emby Admin Login** is enabled on an instance, an Emby administrator who signs in through that instance can manage all Tautullby settings and instances. Guest accounts stay scoped to their sign-in instance.

Each server has independent agents, preferences, email overrides, and delivery history. If the same address receives mail from two servers, each email’s preferences link applies to its sending server. Use the individual instance’s settings to manage its newsletter and notification agents.

## Data and backups

On upgrade, Tautullby registers the existing server as the default instance automatically. It keeps the original configuration and database in place and saves recovery copies in `.upgrade-backup/before-emby-instances`. The dashboard stays in single-server mode until a second instance is enabled. Each additional instance keeps its own data under the Tautullby data directory. Disable or archive a server to stop monitoring and delivery while retaining its data. Choose another default before disabling or archiving the current default.

**Back up all instances** saves an installation archive to the configured backup folder. It contains the registry, configuration, databases, and generated files used by each instance. Protect this archive like your configuration file because it includes credentials.

Restore into an empty data directory, then launch Tautullby with that directory.

```sh
python3 Tautullby.py --restore-backup /path/to/backup.zip --datadir /path/to/restored-data
python3 Tautullby.py --datadir /path/to/restored-data
```

## Combined reporting

Combined rankings group movies and series with matching provider IDs. Conflicting or unavailable identifiers leave separate entries. Total viewers are combined across servers only when Emby exposes the same verified Connect account ID on both memberships.

**Graphs → Top Genres** includes plays and watch time, with period and media filters. Each play counts toward every genre tagged on its title. The combined view also shows daily and monthly playback by media type. Select a specific server for its library and viewer filters and detailed stream charts. Personal Viewing Recaps use genres from the recipient's recorded playback on that server.

Use `cmd=get_instances` in `/api/v2` to find IDs. Pass `instance_id` to target a server, or `instance_id=all` for supported aggregate reads such as `get_activity`, `get_history`, and `get_plays_by_genre`.
