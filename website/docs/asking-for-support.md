---
title: Asking for Support
sidebar_position: 4
---

## Report a problem

Check the [installation guide](./installation.md) and [FAQ](./frequently-asked-questions.md), then search the [issue tracker](https://github.com/Flawkee/Tautullby/issues). Include the app version, the installation method, the operating system, how to reproduce the problem, and the result you expected. Attach relevant log lines or a screenshot when they clarify the issue.

## Find and share logs

Open the gear menu, select **View Logs**, and use **Download logs** on the **Tautullby Logs** tab. If the app cannot start, find `logs/tautullby.log` inside its data directory.

- **Docker**. Run `docker compose logs tautullby` or `docker logs tautullby` to see startup output. App logs are under `/config/logs` in the container.
- **Source install**. The default data directory is the checkout. A launch with `--datadir` uses that directory.
- **Installed bundle or service**. Use the data directory selected by the installer or service. The startup log includes the configuration and database paths.

Review log copies before sharing. Remove setup passwords printed during the first run, API keys, and any personal information you want to keep private. Include timestamps around the failure. The app log is usually sufficient. Include the API or Emby WebSocket log only if it relates to the problem.

See [Debugging](./debugging.md) for session and stream details.
