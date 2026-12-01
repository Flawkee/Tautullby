---
title: Administration
sidebar_position: 7
---

## Server utilization

On the home page, administrators can see CPU, memory, disk capacity, disk read and write throughput, and host network traffic and packet drops. The host is the machine running Tautullby, which may be separate from Emby.

On Linux and Windows, select **Processes** to inspect live process CPU, memory, I/O, parent process, account, and service or unit. Filter by name, PID, account, service, or parent. Select a process to see its executable and other details when the OS provides them. **Pause collection** freezes the current sample while you inspect and sort it. Collection stops when the popup closes or the tab is hidden.

## Backups and Factory Reset

Use **Settings → Import & Backups** to download configuration and database backups. Before a factory reset, save any backups you want to keep outside Tautullby's managed directories.

To reset the app, select **Factory Reset**, type `RESET`, and copy the generated setup credentials. Confirm **Erase data and restart** to clear managed data such as playback history, settings, newsletters, backups, and custom branding. Use the displayed credentials to sign in at the current web address and run setup again. The new service log also contains the credentials.

## Updates

Select the desired Git remote and branch under **Settings → General → Git Remote / Branch**. Use `main` for stable releases and `nightly` for staging. **Check for Updates** follows the configured channel. Git installations can also use **Checkout Branch** and **Repair Git Install** when applicable.

Docker deployments update by pulling and recreating the container while keeping its data volume. See [Update the container](./installation.md#update-the-container).

Maintainers can find the staging and production publishing steps in the [release process](https://github.com/Flawkee/Tautullby/blob/main/RELEASING.md).
