const http = require("http");
const https = require("https");
const vscode = require("vscode");

let sessionId;
let heartbeatTimer;
let changeTimer;
let statusTimer;
let statusItem;

function activate(context) {
  sessionId = `vscode-${Date.now()}-${Math.random().toString(16).slice(2)}`;
  statusItem = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 100);
  statusItem.command = "trackmycodes.refreshStatus";
  context.subscriptions.push(statusItem);
  refreshStatus();
  postEvent("session_started", { reason: "extension_activated" });

  const config = vscode.workspace.getConfiguration("trackmycodes");
  const intervalMs = Math.max(10, Number(config.get("heartbeatSeconds") || 30)) * 1000;
  heartbeatTimer = setInterval(() => {
    postEvent("heartbeat", { reason: "editor_open" });
  }, intervalMs);
  statusTimer = setInterval(refreshStatus, 30000);

  context.subscriptions.push(
    vscode.window.onDidChangeActiveTextEditor((editor) => {
      postEvent("heartbeat", {
        reason: "active_editor_changed",
        file: editor && editor.document ? editor.document.uri.fsPath : undefined,
      });
    }),
    vscode.workspace.onDidChangeTextDocument((event) => {
      clearTimeout(changeTimer);
      changeTimer = setTimeout(() => {
        postEvent("file_changed", {
          reason: "document_changed",
          file: event.document.uri.fsPath,
          change_count: event.contentChanges.length,
        });
      }, 1000);
    }),
    vscode.workspace.onDidSaveTextDocument((document) => {
      postEvent("file_changed", {
        reason: "document_saved",
        file: document.uri.fsPath,
      });
    }),
    vscode.commands.registerCommand("trackmycodes.markAgentHeartbeat", () => {
      postEvent("heartbeat", { reason: "manual_command" });
      vscode.window.setStatusBarMessage("TrackMyCodes heartbeat sent", 2500);
    }),
    vscode.commands.registerCommand("trackmycodes.refreshStatus", () => {
      refreshStatus();
    })
  );
}

function deactivate() {
  if (heartbeatTimer) {
    clearInterval(heartbeatTimer);
  }
  if (changeTimer) {
    clearTimeout(changeTimer);
  }
  if (statusTimer) {
    clearInterval(statusTimer);
  }
  postEvent("session_ended", { reason: "extension_deactivated" });
}

function postEvent(type, metadata) {
  const config = vscode.workspace.getConfiguration("trackmycodes");
  const endpoint = config.get("apiUrl") || "http://127.0.0.1:8765/events";
  const agent = config.get("agentName") || "vscode-agent";
  const workspaceFolder = vscode.workspace.workspaceFolders && vscode.workspace.workspaceFolders[0];
  const projectPath = workspaceFolder ? workspaceFolder.uri.fsPath : undefined;
  const body = JSON.stringify({
    type,
    session_id: sessionId,
    source: "vscode",
    agent,
    project_path: projectPath,
    timestamp: new Date().toISOString(),
    metadata: clean(metadata || {}),
  });

  const url = new URL(endpoint);
  const transport = url.protocol === "https:" ? https : http;
  const request = transport.request(
    {
      method: "POST",
      hostname: url.hostname,
      port: url.port,
      path: `${url.pathname}${url.search}`,
      headers: {
        "Content-Type": "application/json",
        "Content-Length": Buffer.byteLength(body),
      },
      timeout: 1500,
    },
    (response) => {
      response.resume();
    }
  );

  request.on("error", () => {});
  request.on("timeout", () => request.destroy());
  request.write(body);
  request.end();
}

function refreshStatus() {
  const config = vscode.workspace.getConfiguration("trackmycodes");
  if (!config.get("showStatusBar")) {
    if (statusItem) statusItem.hide();
    return;
  }
  const endpoint = config.get("apiUrl") || "http://127.0.0.1:8765/events";
  const url = new URL(endpoint);
  url.pathname = "/health";
  url.search = "";
  const transport = url.protocol === "https:" ? https : http;
  const request = transport.request(
    {
      method: "GET",
      hostname: url.hostname,
      port: url.port,
      path: url.pathname,
      timeout: 1500,
    },
    (response) => {
      response.resume();
      if (response.statusCode >= 200 && response.statusCode < 300) {
        setStatus("$(check) TrackMyCodes", "TrackMyCodes local server connected");
      } else {
        setStatus("$(warning) TrackMyCodes", "TrackMyCodes local server unavailable");
      }
    }
  );
  request.on("error", () => setStatus("$(circle-slash) TrackMyCodes", "TrackMyCodes local server disconnected"));
  request.on("timeout", () => {
    request.destroy();
    setStatus("$(circle-slash) TrackMyCodes", "TrackMyCodes local server disconnected");
  });
  request.end();
}

function setStatus(text, tooltip) {
  if (!statusItem) return;
  statusItem.text = text;
  statusItem.tooltip = tooltip;
  statusItem.show();
}

function clean(value) {
  return Object.fromEntries(Object.entries(value).filter((entry) => entry[1] !== undefined));
}

module.exports = {
  activate,
  deactivate,
};
