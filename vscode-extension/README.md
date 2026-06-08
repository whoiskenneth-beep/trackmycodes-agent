# TrackMyCodes VS Code Extension

This extension sends local activity events to the TrackMyCodes server.

## Run in development

1. Start the local app:

   ```sh
   python3 -m trackmycodes server
   ```

2. Open this `vscode-extension` folder in VS Code, Cursor, or a compatible editor.
3. Press `F5` to launch an extension development host.

The extension does not upload code or file contents. It sends event type, workspace path, file path, timestamps, and small metadata to `http://127.0.0.1:8765/events` by default.

To count VS Code-originated activity as Codex activity, set:

```json
{
  "trackmycodes.agentName": "codex"
}
```
