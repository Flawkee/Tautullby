---
title: Frequently Asked Questions
sidebar_position: 5
---

## Why can't Tautullby connect to Emby?

Check that the configured URL is reachable from the machine or container running Tautullby. If the response is HTTP 401 or 403, verify the API key in the Emby dashboard and update it for that server under **Settings → Emby Instances**. Check the URL scheme and port against the server configuration.

## Does Tautullby need Emby's log files?

Playback, libraries, and recently added items are read through the Emby API. If you configure the optional log folder, the machine running Tautullby must be able to read that folder.

## Does Tautullby need to run on the Emby host?

Tautullby can run anywhere with network access to the Emby server. When it runs inside a container, localhost refers to that container.

## How are users linked to activity?

Tautullby associates playback with the user's Emby ID. The Users page shows the local Emby account. If the Emby server exposes an email address for a link to Emby Connect, the account can also show that email. Some linked accounts return a Connect username alone.

## Can I move my settings and watch history to another installation?

Use the same app data directory or restore your configuration and database backups. Playback links use Emby user and item IDs. See [Using an existing configuration](./installation.md#using-an-existing-configuration).

## Where can I get help?

Search the [Tautullby issue tracker](https://github.com/Flawkee/Tautullby/issues). For details to include with a report, see [Asking for Support](./asking-for-support.md).
