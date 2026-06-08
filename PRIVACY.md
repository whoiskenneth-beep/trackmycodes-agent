# Privacy

TrackMyCodes Agent is local-first. Its default activity data is stored on your
Mac in `~/.trackmycodes/trackmycodes.sqlite`.

## Data Stored Locally

The local agent stores activity records such as:

- Agent or source label, for example `codex`, `claude`, `cursor`, or `vscode`.
- Timestamps for session starts, heartbeats, file-change signals, output
  signals, and session ends.
- Process/window activity metadata needed to classify supported coding-agent
  usage.
- Local settings and license status.

## Data Not Intentionally Collected

The local agent does not intentionally collect source code contents, prompt
contents, keystroke contents, clipboard contents, screenshots, browser history,
or passwords.

## Hosted Service

TrackMyCodes uses a hosted service for checkout, license activation, license
refresh, billing portal links, and release metadata. That hosted service is
separate from this local-agent repository.

## Opt-Out And Removal

Stop tracking:

```sh
agentwatch stop
```

Uninstall launchd services:

```sh
agentwatch uninstall
```

Delete local data as well:

```sh
agentwatch uninstall --delete-data
```

