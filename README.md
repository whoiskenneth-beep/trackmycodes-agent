# TrackMyCodes Agent

TrackMyCodes Agent is the local macOS agent and dashboard for TrackMyCodes.
It records active coding-agent time on your own machine and stores activity in a
local SQLite database.

This repository contains the code that runs locally on your Mac: the
`agentwatch` CLI, local dashboard, launchd service setup, VS Code-family editor
integration, and menu bar app. The hosted billing and license service is
proprietary and is not part of this repository.

## What It Tracks

TrackMyCodes records activity signals such as:

- CLI agent sessions launched through `agentwatch`.
- Heartbeats from active Codex, Claude Code, Cursor, Windsurf, and compatible
  editor or terminal workflows.
- Local editor events from the VS Code-family extension.
- macOS process and frontmost-app input heartbeats for supported coding-agent
  apps.

It is designed to count active agent work, not idle open windows.

## What It Does Not Track

TrackMyCodes does not intentionally record:

- Source code contents.
- Prompt text.
- Keystroke contents.
- Clipboard contents.
- Screenshots.
- Browser history.

See [PRIVACY.md](PRIVACY.md) for more detail.

## Local Data

By default, local files live under:

```sh
~/.trackmycodes
```

The main activity database is:

```sh
~/.trackmycodes/trackmycodes.sqlite
```

The installer creates an isolated Python environment at:

```sh
~/.trackmycodes/venv
```

This avoids installing TrackMyCodes into your global or Homebrew Python
environment.

## Install

The public installer is hosted at:

```sh
curl -fsSL https://trackmy.codes/install.sh | bash
```

With a license key:

```sh
curl -fsSL https://trackmy.codes/install.sh | TRACKMYCODES_LICENSE_KEY="tmc_your_license_key" bash
```

The installer downloads a release artifact, verifies configured checksums,
installs the local package into `~/.trackmycodes/venv`, installs the menu bar app
into `~/Applications`, and registers per-user launchd services.

## Developer Setup

Run the local dashboard and API:

```sh
./scripts/start-server
```

Open:

```text
http://127.0.0.1:8765
```

Run the dashboard plus local watchers:

```sh
./scripts/start-all
```

Install per-user launchd services:

```sh
agentwatch install
```

Remove launchd services:

```sh
agentwatch uninstall
```

Remove services and local activity data:

```sh
agentwatch uninstall --delete-data
```

## Common Commands

```sh
agentwatch status
agentwatch stop
agentwatch start
agentwatch restart
agentwatch open
agentwatch license
```

Track a CLI agent command:

```sh
agentwatch track -- codex
agentwatch track -- claude
agentwatch track --agent custom-agent -- your-command
```

## What Is Omitted

This public repository is intentionally scoped to the local code users may want
to audit. It does not include the hosted billing backend, private deployment
configuration, release signing/notarization scripts, or the private test suite.

For a lightweight syntax check:

```sh
make check
```

## License

The local agent code in this repository is licensed under Apache-2.0. See
[LICENSE](LICENSE).
