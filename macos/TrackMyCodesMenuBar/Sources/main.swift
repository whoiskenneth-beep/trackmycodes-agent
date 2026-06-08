import AppKit
import Darwin
import Foundation
import QuartzCore
import WebKit

private let dashboardURL = URL(string: "http://127.0.0.1:8765")!
private let dashboardShareURL = URL(string: "http://127.0.0.1:8765/?share=1")!
private let apiBaseURL = URL(string: "http://127.0.0.1:8765")!
private let dashboardShareBridgeScript = """
(() => {
  if (window.__trackmycodesNativeShareBridgeInstalled) return;
  window.__trackmycodesNativeShareBridgeInstalled = true;

  function nativeBridge() {
    return window.webkit?.messageHandlers?.trackmycodesShare || null;
  }

  function formatHoursMinutesFromClock(value) {
    const match = String(value || "").trim().match(/^(\\d+):(\\d{2})(?::\\d{2})?$/);
    if (!match) return String(value || "").trim();
    return `${Number(match[1])}h ${match[2]}m`;
  }

  function visibleDuration() {
    const dayHero = document.querySelector(".day-hero");
    if (dayHero) {
      const clone = dayHero.cloneNode(true);
      clone.querySelectorAll(".day-hero-unit").forEach((node) => node.remove());
      const value = clone.textContent.trim();
      if (value) return value;
    }

    const historyTotal = document.querySelector("#history-total-time")?.textContent?.trim();
    if (historyTotal) return historyTotal;

    const total = document.querySelector("#total-time")?.textContent?.trim();
    if (total) return formatHoursMinutesFromClock(total);

    return "my AI coding time";
  }

  function shareText() {
    const path = window.location.pathname || "";
    const isHistory = path.includes("history");
    const dateText = document.querySelector(".active-day .date, [data-selected-date]")?.textContent?.trim();
    const when = isHistory && dateText ? `on ${dateText}` : "today";
    return `Locked in ${visibleDuration()} of AI coding ${when} - trackmy.codes`;
  }

  document.addEventListener("click", (event) => {
    const bridge = nativeBridge();
    const button = event.target?.closest?.("#share-tweet");
    if (!bridge || !button) return;

    const canvas = document.querySelector("#share-canvas");
    if (!canvas || !canvas.width || !canvas.height) return;

    event.preventDefault();
    event.stopImmediatePropagation();

    const hint = document.querySelector("#share-hint");
    if (hint) hint.textContent = "Card copied. Paste it into the X post.";

    bridge.postMessage({
      text: shareText(),
      imageDataUrl: canvas.toDataURL("image/png"),
    });
  }, true);
})();
"""

// MARK: - Terminal / phosphor theme (matches the trackmy.codes >_ ● logo)

private enum Theme {
    static var bg: NSColor { NSColor(srgbRed: 0.027, green: 0.031, blue: 0.039, alpha: 1) }       // #07080a
    static var panel: NSColor { NSColor(srgbRed: 0.051, green: 0.063, blue: 0.078, alpha: 1) }    // #0d1014
    static var inset: NSColor { NSColor(srgbRed: 0.024, green: 0.027, blue: 0.031, alpha: 1) }
    static var line: NSColor { NSColor(srgbRed: 0.106, green: 0.129, blue: 0.169, alpha: 1) }     // #1b212b
    static var ink: NSColor { NSColor(srgbRed: 0.914, green: 0.929, blue: 0.953, alpha: 1) }      // #e9edf3
    static var muted: NSColor { NSColor(srgbRed: 0.475, green: 0.502, blue: 0.561, alpha: 1) }    // #79808f
    static var dim: NSColor { NSColor(srgbRed: 0.294, green: 0.322, blue: 0.373, alpha: 1) }
    static var green: NSColor { NSColor(srgbRed: 0.169, green: 0.831, blue: 0.498, alpha: 1) }    // #2bd47f
    static var greenBright: NSColor { NSColor(srgbRed: 0.275, green: 0.898, blue: 0.561, alpha: 1) }
    static var greenInk: NSColor { NSColor(srgbRed: 0.016, green: 0.075, blue: 0.043, alpha: 1) }
    static var amber: NSColor { NSColor(srgbRed: 0.878, green: 0.659, blue: 0.212, alpha: 1) }

    static func mono(_ size: CGFloat, _ weight: NSFont.Weight = .regular) -> NSFont {
        NSFont.monospacedSystemFont(ofSize: size, weight: weight)
    }
}

/// Deep background with a soft green bloom in the top-left — the dashboard atmosphere.
private final class BackgroundView: NSView {
    private let glow = CAGradientLayer()

    override init(frame frameRect: NSRect) { super.init(frame: frameRect); setup() }
    required init?(coder: NSCoder) { super.init(coder: coder); setup() }

    private func setup() {
        wantsLayer = true
        layer?.backgroundColor = Theme.bg.cgColor
        glow.type = .radial
        glow.colors = [
            Theme.green.withAlphaComponent(0.16).cgColor,
            Theme.green.withAlphaComponent(0.0).cgColor,
        ]
        glow.startPoint = CGPoint(x: 0.12, y: 1.0)
        glow.endPoint = CGPoint(x: 0.9, y: 0.25)
        layer?.addSublayer(glow)
    }

    override func layout() {
        super.layout()
        glow.frame = bounds
    }
}

/// The >_ ● mark, drawn to match the logo.
private final class LogoView: NSView {
    override var isFlipped: Bool { true }
    override var intrinsicContentSize: NSSize { NSSize(width: 34, height: 25) }

    override func draw(_ dirtyRect: NSRect) {
        let w = bounds.width
        let scaleX = w / 60.0
        let scaleY = bounds.height / 44.0

        func pt(_ x: CGFloat, _ y: CGFloat) -> CGPoint { CGPoint(x: x * scaleX, y: y * scaleY) }

        let chevron = NSBezierPath()
        chevron.lineWidth = 7 * scaleX
        chevron.lineCapStyle = .round
        chevron.lineJoinStyle = .round
        chevron.move(to: pt(11, 9))
        chevron.line(to: pt(31, 22))
        chevron.line(to: pt(11, 35))
        Theme.ink.setStroke()
        chevron.stroke()

        let underscore = NSBezierPath()
        underscore.lineWidth = 7 * scaleX
        underscore.lineCapStyle = .round
        underscore.move(to: pt(36, 36))
        underscore.line(to: pt(54, 36))
        underscore.stroke()

        let dotRect = NSRect(x: 40 * scaleX, y: 8 * scaleY, width: 10 * scaleX, height: 10 * scaleY)
        Theme.green.setFill()
        NSBezierPath(ovalIn: dotRect).fill()
    }
}

/// The >_ ● mark rendered as a menu-bar template image (auto-adapts to light/dark).
private func makeMenuBarImage() -> NSImage {
    let height: CGFloat = 16
    let width: CGFloat = 22
    let image = NSImage(size: NSSize(width: width, height: height))
    image.lockFocus()
    defer { image.unlockFocus() }

    // Logo art-board is 60x44; scale to fit the menu-bar height with light padding.
    let scale = (height - 3) / 44.0
    let drawW = 60.0 * scale
    let originX = (width - drawW) / 2
    let originY: CGFloat = 1.5

    func p(_ x: CGFloat, _ y: CGFloat) -> NSPoint {
        // art is top-down; NSImage is bottom-up.
        NSPoint(x: originX + x * scale, y: originY + (44 - y) * scale)
    }

    NSColor.black.setStroke()
    NSColor.black.setFill()

    let lineWidth = 7 * scale
    let chevron = NSBezierPath()
    chevron.lineWidth = lineWidth
    chevron.lineCapStyle = .round
    chevron.lineJoinStyle = .round
    chevron.move(to: p(11, 9))
    chevron.line(to: p(31, 22))
    chevron.line(to: p(11, 35))
    chevron.stroke()

    let underscore = NSBezierPath()
    underscore.lineWidth = lineWidth
    underscore.lineCapStyle = .round
    underscore.move(to: p(36, 36))
    underscore.line(to: p(54, 36))
    underscore.stroke()

    let dotR = 5 * scale
    let dotCenter = p(45, 13)
    NSBezierPath(ovalIn: NSRect(x: dotCenter.x - dotR, y: dotCenter.y - dotR,
                                width: dotR * 2, height: dotR * 2)).fill()

    image.isTemplate = true
    return image
}

/// A small status dot that can pulse (used as the "live / recording" indicator).
private final class PulsingDotView: NSView {
    private let dot = CALayer()

    override init(frame frameRect: NSRect) { super.init(frame: frameRect); setup() }
    required init?(coder: NSCoder) { super.init(coder: coder); setup() }

    private func setup() {
        wantsLayer = true
        layer?.addSublayer(dot)
        translatesAutoresizingMaskIntoConstraints = false
        widthAnchor.constraint(equalToConstant: 8).isActive = true
        heightAnchor.constraint(equalToConstant: 8).isActive = true
    }

    override func layout() {
        super.layout()
        dot.frame = bounds
        dot.cornerRadius = bounds.width / 2
    }

    func set(active: Bool, color: NSColor) {
        dot.backgroundColor = color.cgColor
        dot.removeAnimation(forKey: "pulse")
        if active {
            dot.shadowColor = color.cgColor
            dot.shadowRadius = 4
            dot.shadowOpacity = 0.9
            dot.shadowOffset = .zero
            let pulse = CABasicAnimation(keyPath: "opacity")
            pulse.fromValue = 1.0
            pulse.toValue = 0.35
            pulse.duration = 1.0
            pulse.autoreverses = true
            pulse.repeatCount = .infinity
            dot.add(pulse, forKey: "pulse")
        } else {
            dot.opacity = 1
            dot.shadowOpacity = 0
        }
    }
}

@MainActor
final class TrackMyCodesApp: NSObject, NSApplicationDelegate, NSWindowDelegate, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler {
    private let statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
    private let client = LocalClient()
    private let runner = AgentwatchRunner()
    private var snapshot = AppSnapshot.empty
    private var timer: Timer?
    private var mainWindow: NSWindow?
    private var settingsWindow: NSWindow?
    private var dashboardWindow: NSWindow?
    private var dashboardWebView: WKWebView?
    private let todayLabel = NSTextField(labelWithString: "--")
    private let trackingLabel = NSTextField(labelWithString: "--")
    private let licenseLabel = NSTextField(labelWithString: "--")
    private let liveDot = PulsingDotView()
    private let liveLabel = NSTextField(labelWithString: "offline")
    private let primaryTrackingButton = NSButton(title: "Start Tracking", target: nil, action: nil)
    private let agentsStack = NSStackView()
    private let settingsMessageLabel = NSTextField(labelWithString: "")
    private let billingStatusLabel = NSTextField(labelWithString: "")
    private let licenseKeyInput = NSSecureTextField(string: "")
    private var licenseActivationHint: NSTextField?
    private var licenseActivationRow: NSView?
    private let updateStatusLabel = NSTextField(labelWithString: "")
    private let launchAppAtLoginButton = NSButton(checkboxWithTitle: "Launch TrackMyCodes at login", target: nil, action: nil)
    private let autoStartTrackingButton = NSButton(checkboxWithTitle: "Auto-start tracking helpers at login", target: nil, action: nil)
    private let automaticUpdateChecksButton = NSButton(checkboxWithTitle: "Check for updates automatically", target: nil, action: nil)
    private let trackedAgentKeys = ["codex", "claude", "cursor", "terminal_agents", "antigravity"]
    private var trackedAgentButtons: [String: NSButton] = [:]
    private var didStart = false
    private var didAutomaticUpdateCheck = false
    private var didReconcileAutoStart = false
    private var pendingAutoStart: Bool?

    func applicationDidFinishLaunching(_ notification: Notification) {
        startApp()
    }

    func startApp() {
        guard !didStart else {
            showMainWindow()
            return
        }
        didStart = true
        if let button = statusItem.button {
            button.image = makeMenuBarImage()
            button.imagePosition = .imageLeading
            button.imageHugsTitle = true
            button.title = ""
            button.toolTip = "TrackMyCodes"
        }
        rebuildMenu()
        showMainWindow()
        refresh()
        timer = Timer.scheduledTimer(withTimeInterval: 5, repeats: true) { [weak self] _ in
            Task { @MainActor in
                self?.refresh()
            }
        }
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        showMainWindow()
        return true
    }

    private func refresh() {
        Task {
            let next = await client.snapshot()
            await MainActor.run {
                self.snapshot = next
                if let button = self.statusItem.button {
                    button.title = next.menuBarTitle
                    button.imagePosition = next.menuBarTitle.isEmpty ? .imageOnly : .imageLeading
                }
                self.statusItem.button?.toolTip = next.tooltip
                self.rebuildMenu()
                self.updateMainWindow()
                self.updateSettingsWindow()
                if !next.autoStart && next.helperAutoStartInstalled && !self.didReconcileAutoStart {
                    self.didReconcileAutoStart = true
                    self.runCommandSilently("auto-start-off")
                }
                if next.settings?.updates?.checkAutomatically == true && !self.didAutomaticUpdateCheck {
                    self.didAutomaticUpdateCheck = true
                    self.checkForUpdatesSilently()
                }
            }
        }
    }

    private func rebuildMenu() {
        let menu = NSMenu()
        menu.autoenablesItems = false

        menu.addItem(headerItem("trackmy.codes"))
        menu.addItem(labelItem("Today: \(formatDuration(snapshot.todaySeconds))"))
        menu.addItem(labelItem("Tracking: \(snapshot.trackingLabel)"))
        if let license = snapshot.license {
            menu.addItem(labelItem("License: \(license.mode.capitalized)"))
        }
        menu.addItem(.separator())

        menu.addItem(headerItem("Agents"))
        if snapshot.agents.isEmpty {
            menu.addItem(labelItem("No agent activity yet"))
        } else {
            for agent in snapshot.agents {
                menu.addItem(agentStatusItem(agent))
                menu.addItem(agentActivityItem(agent))
            }
        }
        menu.addItem(.separator())

        menu.addItem(actionItem("Show App Window", action: #selector(showMainWindowAction)))
        menu.addItem(actionItem("Settings...", action: #selector(showSettingsWindowAction)))
        menu.addItem(actionItem("Open Dashboard", action: #selector(openDashboard)))
        menu.addItem(actionItem("Share Today on X", action: #selector(shareOnX)))
        menu.addItem(actionItem("Copy Summary", action: #selector(copySummary)))
        menu.addItem(.separator())

        let pauseTitle = snapshot.paused ? "Resume Tracking" : "Pause Tracking"
        menu.addItem(actionItem(pauseTitle, action: #selector(togglePause)))
        menu.addItem(actionItem("Start Services", action: #selector(startServices)))
        menu.addItem(actionItem("Stop Services", action: #selector(stopServices)))
        menu.addItem(actionItem("Restart Services", action: #selector(restartServices)))
        menu.addItem(actionItem(snapshot.autoStart ? "Turn Off Start at Login" : "Turn On Start at Login", action: #selector(toggleAutoStart)))
        menu.addItem(.separator())

        menu.addItem(actionItem("Refresh", action: #selector(refreshMenu)))
        menu.addItem(actionItem("Quit Menu App", action: #selector(quit)))
        statusItem.menu = menu
    }

    private func makeMainWindow() -> NSWindow {
        let window = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 440, height: 600),
            styleMask: [.titled, .closable, .miniaturizable],
            backing: .buffered,
            defer: false
        )
        window.title = "trackmy.codes"
        window.titlebarAppearsTransparent = true
        window.appearance = NSAppearance(named: .darkAqua)
        window.backgroundColor = Theme.bg
        window.isReleasedWhenClosed = false
        window.center()
        window.contentView = makeMainView()
        return window
    }

    private func makeMainView() -> NSView {
        let root = NSStackView()
        root.orientation = .vertical
        root.alignment = .leading
        root.distribution = .fill
        root.spacing = 16
        root.edgeInsets = NSEdgeInsets(top: 18, left: 22, bottom: 22, right: 22)

        // Header: logo + wordmark + live indicator
        let logo = LogoView()
        let wordmark = NSTextField(labelWithAttributedString: brandWordmark(size: 18))
        let subtitle = NSTextField(labelWithAttributedString: captionString("agent activity tracker"))
        let brandText = vStack([wordmark, subtitle], spacing: 3)
        let brand = hStack([logo, brandText], spacing: 11)
        brand.alignment = .centerY

        let spacer = NSView()
        spacer.setContentHuggingPriority(NSLayoutConstraint.Priority(1), for: .horizontal)

        liveLabel.font = Theme.mono(10, .medium)
        liveLabel.textColor = Theme.muted
        let livePill = hStack([liveDot, liveLabel], spacing: 7)
        livePill.alignment = .centerY
        livePill.edgeInsets = NSEdgeInsets(top: 6, left: 11, bottom: 6, right: 12)
        livePill.wantsLayer = true
        livePill.layer?.cornerRadius = 11
        livePill.layer?.borderWidth = 1
        livePill.layer?.borderColor = Theme.line.cgColor

        let header = hStack([brand, spacer, livePill], spacing: 12)
        header.alignment = .centerY

        // Hero: tracked today
        let heroCaption = NSTextField(labelWithAttributedString: captionString("~/ tracked today"))
        todayLabel.font = Theme.mono(30, .semibold)
        todayLabel.textColor = Theme.greenBright
        let hero = vStack([heroCaption, todayLabel], spacing: 4)

        // Stat row: tracking + license
        trackingLabel.font = Theme.mono(14, .semibold)
        trackingLabel.textColor = Theme.ink
        licenseLabel.font = Theme.mono(14, .semibold)
        licenseLabel.textColor = Theme.ink
        let trackBlock = vStack([NSTextField(labelWithAttributedString: captionString("tracking")), trackingLabel], spacing: 3)
        let licenseBlock = vStack([NSTextField(labelWithAttributedString: captionString("license")), licenseLabel], spacing: 3)
        let statsRow = hStack([trackBlock, licenseBlock], spacing: 30)

        // Agents
        agentsStack.orientation = .vertical
        agentsStack.alignment = .leading
        agentsStack.spacing = 12

        // Primary button
        primaryTrackingButton.target = self
        primaryTrackingButton.action = #selector(primaryTrackingAction)
        primaryTrackingButton.bezelStyle = .rounded
        primaryTrackingButton.controlSize = .large
        primaryTrackingButton.bezelColor = Theme.green

        let controls = NSStackView(views: [
            button("Open Dashboard", #selector(openDashboard)),
            button("Settings", #selector(showSettingsWindowAction)),
            button("Share to X", #selector(shareOnX)),
            button("Copy Summary", #selector(copySummary)),
        ])
        controls.orientation = .horizontal
        controls.distribution = .fillEqually
        controls.spacing = 8

        let sep1 = separator()
        let sep2 = separator()
        root.addArrangedSubview(header)
        root.addArrangedSubview(hero)
        root.addArrangedSubview(statsRow)
        root.addArrangedSubview(sep1)
        root.addArrangedSubview(promptHeader("agents"))
        root.addArrangedSubview(agentsStack)
        root.addArrangedSubview(sep2)
        root.addArrangedSubview(primaryTrackingButton)
        root.addArrangedSubview(controls)

        let container = BackgroundView()
        container.addSubview(root)
        root.translatesAutoresizingMaskIntoConstraints = false
        NSLayoutConstraint.activate([
            root.leadingAnchor.constraint(equalTo: container.leadingAnchor),
            root.trailingAnchor.constraint(equalTo: container.trailingAnchor),
            root.topAnchor.constraint(equalTo: container.topAnchor),
            root.bottomAnchor.constraint(lessThanOrEqualTo: container.bottomAnchor),
        ])
        // Stretch full-width rows to the content width (insets total 44).
        for view in [header, hero, statsRow, sep1, agentsStack, sep2, primaryTrackingButton, controls] {
            view.widthAnchor.constraint(equalTo: root.widthAnchor, constant: -44).isActive = true
        }
        return container
    }

    private func updateMainWindow() {
        todayLabel.stringValue = formatDuration(snapshot.todaySeconds)

        let state = snapshot.trackingLabel
        let stateColor = trackingColor(state)
        trackingLabel.stringValue = state
        trackingLabel.textColor = stateColor
        licenseLabel.stringValue = snapshot.license?.mode.capitalized ?? "Unknown"

        liveDot.set(active: state == "Active", color: stateColor)
        liveLabel.stringValue = state == "Active" ? "recording" : state.lowercased()
        liveLabel.textColor = stateColor

        primaryTrackingButton.attributedTitle = NSAttributedString(
            string: snapshot.primaryButtonTitle,
            attributes: [.font: Theme.mono(13, .semibold), .foregroundColor: Theme.greenInk]
        )

        replaceAgentRows()
    }

    private func trackingColor(_ state: String) -> NSColor {
        switch state {
        case "Active": return Theme.green
        case "Paused": return Theme.amber
        case "Idle": return Theme.muted
        default: return Theme.dim
        }
    }

    private func replaceAgentRows() {
        for view in agentsStack.arrangedSubviews {
            agentsStack.removeArrangedSubview(view)
            view.removeFromSuperview()
        }
        if snapshot.agents.isEmpty {
            let empty = NSTextField(labelWithAttributedString: NSAttributedString(
                string: "# no agent activity yet",
                attributes: [.font: Theme.mono(12), .foregroundColor: Theme.muted]
            ))
            agentsStack.addArrangedSubview(empty)
            return
        }
        for agent in snapshot.agents {
            let active = !agent.isIdle
            let color = active ? Theme.green : Theme.dim

            let dot = dotView(color: color, size: 7)
            let name = NSTextField(labelWithString: agent.displayName)
            name.font = Theme.mono(13, .semibold)
            name.textColor = active ? Theme.ink : Theme.muted
            let statePill = pill(agent.state, color: active ? Theme.green : Theme.dim)
            let duration = NSTextField(labelWithString: formatDuration(agent.totalSeconds))
            duration.font = Theme.mono(12, .semibold)
            duration.textColor = active ? Theme.ink : Theme.muted

            let top = hStack([dot, name, statePill, duration], spacing: 9)
            top.alignment = .centerY

            let activity = NSTextField(labelWithString: agent.activityLine)
            activity.font = Theme.mono(11)
            activity.textColor = active ? Theme.muted : Theme.dim

            let row = vStack([top, activity], spacing: 3)
            agentsStack.addArrangedSubview(row)
        }
    }

    // MARK: - View helpers (themed)

    private var separatorRefs: [NSBox] = []

    private func vStack(_ views: [NSView], spacing: CGFloat) -> NSStackView {
        let stack = NSStackView(views: views)
        stack.orientation = .vertical
        stack.alignment = .leading
        stack.spacing = spacing
        return stack
    }

    private func hStack(_ views: [NSView], spacing: CGFloat) -> NSStackView {
        let stack = NSStackView(views: views)
        stack.orientation = .horizontal
        stack.alignment = .centerY
        stack.spacing = spacing
        return stack
    }

    private func brandWordmark(size: CGFloat) -> NSAttributedString {
        let result = NSMutableAttributedString(string: "trackmy", attributes: [
            .font: Theme.mono(size, .bold),
            .foregroundColor: Theme.ink,
        ])
        result.append(NSAttributedString(string: ".codes", attributes: [
            .font: Theme.mono(size, .bold),
            .foregroundColor: Theme.green,
        ]))
        return result
    }

    private func captionString(_ text: String) -> NSAttributedString {
        NSAttributedString(string: text.uppercased(), attributes: [
            .font: Theme.mono(10, .medium),
            .foregroundColor: Theme.muted,
            .kern: 1.2,
        ])
    }

    private func promptHeader(_ value: String) -> NSTextField {
        let result = NSMutableAttributedString(string: "> ", attributes: [
            .font: Theme.mono(13, .bold),
            .foregroundColor: Theme.green,
        ])
        result.append(NSAttributedString(string: value, attributes: [
            .font: Theme.mono(13, .semibold),
            .foregroundColor: Theme.ink,
        ]))
        return NSTextField(labelWithAttributedString: result)
    }

    private func dotView(color: NSColor, size: CGFloat) -> NSView {
        let view = NSView()
        view.wantsLayer = true
        view.layer?.backgroundColor = color.cgColor
        view.layer?.cornerRadius = size / 2
        view.translatesAutoresizingMaskIntoConstraints = false
        view.widthAnchor.constraint(equalToConstant: size).isActive = true
        view.heightAnchor.constraint(equalToConstant: size).isActive = true
        return view
    }

    private func pill(_ text: String, color: NSColor) -> NSView {
        let label = NSTextField(labelWithAttributedString: NSAttributedString(
            string: text.uppercased(),
            attributes: [.font: Theme.mono(9.5, .bold), .foregroundColor: color, .kern: 0.6]
        ))
        let stack = NSStackView(views: [label])
        stack.orientation = .horizontal
        stack.edgeInsets = NSEdgeInsets(top: 3, left: 8, bottom: 3, right: 8)
        stack.wantsLayer = true
        stack.layer?.backgroundColor = color.withAlphaComponent(0.13).cgColor
        stack.layer?.cornerRadius = 6
        return stack
    }

    private func button(_ title: String, _ action: Selector) -> NSButton {
        let button = NSButton(title: title, target: self, action: action)
        button.bezelStyle = .rounded
        button.attributedTitle = NSAttributedString(string: title, attributes: [
            .font: Theme.mono(12, .medium),
            .foregroundColor: Theme.ink,
        ])
        return button
    }

    private func row(_ views: [NSView]) -> NSStackView {
        let stack = NSStackView(views: views)
        stack.orientation = .horizontal
        stack.alignment = .centerY
        stack.spacing = 8
        return stack
    }

    private func separator() -> NSBox {
        let box = NSBox()
        box.boxType = .separator
        separatorRefs.append(box)
        return box
    }

    private func headerItem(_ title: String) -> NSMenuItem {
        let item = NSMenuItem(title: title, action: nil, keyEquivalent: "")
        item.isEnabled = false
        let attributes: [NSAttributedString.Key: Any] = [
            .font: NSFont.boldSystemFont(ofSize: 13),
            .foregroundColor: NSColor.labelColor,
        ]
        item.attributedTitle = NSAttributedString(string: title, attributes: attributes)
        return item
    }

    private func labelItem(_ title: String) -> NSMenuItem {
        let item = NSMenuItem(title: title, action: nil, keyEquivalent: "")
        item.isEnabled = false
        return item
    }

    private func agentStatusItem(_ agent: AgentStatus) -> NSMenuItem {
        let color: NSColor = agent.isIdle ? .secondaryLabelColor : .labelColor
        return attributedLabelItem(
            agent.statusLine,
            font: NSFont.systemFont(ofSize: 13, weight: .semibold),
            color: color
        )
    }

    private func agentActivityItem(_ agent: AgentStatus) -> NSMenuItem {
        let color: NSColor = agent.isIdle ? .tertiaryLabelColor : .secondaryLabelColor
        return attributedLabelItem(
            "  \(agent.activityLine)",
            font: NSFont.systemFont(ofSize: 12),
            color: color
        )
    }

    private func attributedLabelItem(_ title: String, font: NSFont, color: NSColor) -> NSMenuItem {
        let item = NSMenuItem(title: title, action: nil, keyEquivalent: "")
        item.isEnabled = false
        item.attributedTitle = NSAttributedString(string: title, attributes: [
            .font: font,
            .foregroundColor: color,
        ])
        return item
    }

    private func actionItem(_ title: String, action: Selector) -> NSMenuItem {
        let item = NSMenuItem(title: title, action: action, keyEquivalent: "")
        item.target = self
        item.isEnabled = true
        return item
    }

    @objc private func openDashboard() {
        showDashboardWindow()
    }

    private func showDashboardWindow(_ url: URL = dashboardURL) {
        if dashboardWindow == nil {
            dashboardWindow = makeDashboardWindow()
        }
        if !snapshot.online {
            runCommandSilently("start")
            DispatchQueue.main.asyncAfter(deadline: .now() + 1.2) {
                Task { @MainActor in
                    self.loadDashboard(url)
                }
            }
        }
        loadDashboard(url)
        mainWindow?.orderOut(nil)
        settingsWindow?.orderOut(nil)
        dashboardWindow?.makeKeyAndOrderFront(nil)
        dashboardWindow?.orderFrontRegardless()
        NSApp.activate(ignoringOtherApps: true)
    }

    private func makeDashboardWindow() -> NSWindow {
        let window = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 1120, height: 760),
            styleMask: [.titled, .closable, .miniaturizable, .resizable],
            backing: .buffered,
            defer: false
        )
        window.title = "TrackMyCodes"
        window.appearance = NSAppearance(named: .darkAqua)
        window.backgroundColor = Theme.bg
        window.isReleasedWhenClosed = false
        window.center()
        window.contentView = makeDashboardView()
        return window
    }

    private func makeDashboardView() -> NSView {
        let root = NSStackView()
        root.orientation = .vertical
        root.alignment = .leading
        root.distribution = .fill
        root.spacing = 0

        let spacer = NSView()
        spacer.setContentHuggingPriority(NSLayoutConstraint.Priority(1), for: .horizontal)

        let toolbar = NSStackView(views: [
            spacer,
            button("Back to Tracker", #selector(backToTracker)),
        ])
        toolbar.orientation = .horizontal
        toolbar.alignment = .centerY
        toolbar.spacing = 10
        toolbar.edgeInsets = NSEdgeInsets(top: 8, left: 16, bottom: 8, right: 16)
        toolbar.wantsLayer = true
        toolbar.layer?.backgroundColor = Theme.panel.cgColor
        toolbar.layer?.borderColor = Theme.line.cgColor
        toolbar.layer?.borderWidth = 1

        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = .default()
        configuration.userContentController.addUserScript(WKUserScript(
            source: dashboardShareBridgeScript,
            injectionTime: .atDocumentEnd,
            forMainFrameOnly: true
        ))
        configuration.userContentController.add(self, name: "trackmycodesShare")
        let webView = WKWebView(frame: .zero, configuration: configuration)
        webView.translatesAutoresizingMaskIntoConstraints = false
        webView.setValue(false, forKey: "drawsBackground")
        webView.navigationDelegate = self
        webView.uiDelegate = self
        dashboardWebView = webView

        root.addArrangedSubview(toolbar)
        root.addArrangedSubview(webView)

        let container = BackgroundView()
        container.addSubview(root)
        root.translatesAutoresizingMaskIntoConstraints = false
        NSLayoutConstraint.activate([
            root.leadingAnchor.constraint(equalTo: container.leadingAnchor),
            root.trailingAnchor.constraint(equalTo: container.trailingAnchor),
            root.topAnchor.constraint(equalTo: container.topAnchor),
            root.bottomAnchor.constraint(equalTo: container.bottomAnchor),
            toolbar.widthAnchor.constraint(equalTo: root.widthAnchor),
            webView.widthAnchor.constraint(equalTo: root.widthAnchor),
        ])
        return container
    }

    @objc private func reloadDashboard() {
        loadDashboard(dashboardURL)
    }

    private func loadDashboard(_ url: URL) {
        let request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData)
        dashboardWebView?.load(request)
    }

    private func isLocalDashboardURL(_ url: URL) -> Bool {
        guard let host = url.host else { return false }
        let port = url.port ?? (url.scheme == "https" ? 443 : 80)
        return (host == "127.0.0.1" || host == "localhost") && port == 8765
    }

    private func isWebViewInternalBlobURL(_ url: URL) -> Bool {
        url.scheme == "blob"
    }

    private func openExternally(_ url: URL) {
        NSWorkspace.shared.open(url)
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction, decisionHandler: @escaping @MainActor @Sendable (WKNavigationActionPolicy) -> Void) {
        guard let url = navigationAction.request.url else {
            decisionHandler(.allow)
            return
        }

        if isWebViewInternalBlobURL(url) {
            decisionHandler(.cancel)
            return
        }

        if isLocalDashboardURL(url) {
            decisionHandler(.allow)
            return
        }

        openExternally(url)
        decisionHandler(.cancel)
    }

    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration, for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        guard let url = navigationAction.request.url else { return nil }
        if isWebViewInternalBlobURL(url) {
            return nil
        }
        if isLocalDashboardURL(url) {
            webView.load(URLRequest(url: url))
        } else {
            openExternally(url)
        }
        return nil
    }

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.name == "trackmycodesShare",
              let payload = message.body as? [String: Any],
              let text = payload["text"] as? String else {
            return
        }

        if let dataURL = payload["imageDataUrl"] as? String {
            copyImageDataURLToPasteboard(dataURL)
        }

        let instruction = "Press Ctrl+V (Cmd+V on Mac) to paste your card image\n\n\(text)"
        openTweetIntent(instruction)
    }

    private func copyImageDataURLToPasteboard(_ dataURL: String) {
        guard let comma = dataURL.firstIndex(of: ",") else { return }
        let encoded = String(dataURL[dataURL.index(after: comma)...])
        guard let data = Data(base64Encoded: encoded),
              let image = NSImage(data: data) else {
            return
        }
        NSPasteboard.general.clearContents()
        NSPasteboard.general.writeObjects([image])
    }

    private func openTweetIntent(_ text: String) {
        var components = URLComponents(string: "https://twitter.com/intent/tweet")
        components?.queryItems = [URLQueryItem(name: "text", value: text)]
        if let url = components?.url {
            openExternally(url)
        }
    }

    @objc private func backToTracker() {
        dashboardWindow?.orderOut(nil)
        showMainWindow()
    }

    @objc private func showMainWindowAction() {
        showMainWindow()
    }

    private func showMainWindow() {
        if mainWindow == nil {
            mainWindow = makeMainWindow()
        }
        updateMainWindow()
        updateSettingsWindow()
        settingsWindow?.orderOut(nil)
        dashboardWindow?.orderOut(nil)
        mainWindow?.makeKeyAndOrderFront(nil)
        mainWindow?.orderFrontRegardless()
        NSApp.activate(ignoringOtherApps: true)
    }

    @objc private func showSettingsWindowAction() {
        showSettingsWindow()
    }

    private func showSettingsWindow() {
        if settingsWindow == nil {
            settingsWindow = makeSettingsWindow()
        }
        updateSettingsWindow()
        mainWindow?.orderOut(nil)
        dashboardWindow?.orderOut(nil)
        settingsWindow?.makeKeyAndOrderFront(nil)
        settingsWindow?.orderFrontRegardless()
        NSApp.activate(ignoringOtherApps: true)
        refresh()
    }

    private func makeSettingsWindow() -> NSWindow {
        let window = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 580, height: 680),
            styleMask: [.titled, .closable, .miniaturizable, .resizable],
            backing: .buffered,
            defer: false
        )
        window.title = "trackmy.codes — settings"
        window.titlebarAppearsTransparent = true
        window.appearance = NSAppearance(named: .darkAqua)
        window.backgroundColor = Theme.bg
        window.isReleasedWhenClosed = false
        window.delegate = self
        window.center()
        window.contentView = makeSettingsView()
        return window
    }

    // Default window (580) minus side insets (2 × 24); cards then minus their padding (2 × 16).
    private let settingsContentWidth: CGFloat = 580 - 48
    private var settingsCardInnerWidth: CGFloat { settingsContentWidth - 32 }

    private func makeSettingsView() -> NSView {
        let root = NSStackView()
        root.orientation = .vertical
        root.alignment = .leading
        root.spacing = 14
        root.edgeInsets = NSEdgeInsets(top: 10, left: 24, bottom: 22, right: 24)

        let title = NSTextField(labelWithAttributedString: brandWordmark(size: 18))
        let heading = hStack([LogoView(), title], spacing: 11)

        settingsMessageLabel.font = Theme.mono(11, .medium)
        settingsMessageLabel.textColor = Theme.green
        billingStatusLabel.font = Theme.mono(12)
        billingStatusLabel.textColor = Theme.muted
        billingStatusLabel.lineBreakMode = .byWordWrapping
        billingStatusLabel.maximumNumberOfLines = 0
        billingStatusLabel.preferredMaxLayoutWidth = settingsCardInnerWidth
        billingStatusLabel.widthAnchor.constraint(equalToConstant: settingsCardInnerWidth).isActive = true
        updateStatusLabel.font = Theme.mono(12)
        updateStatusLabel.textColor = Theme.muted
        updateStatusLabel.lineBreakMode = .byTruncatingTail
        styleTextInput(licenseKeyInput, placeholder: "Paste license key")

        styleCheckbox(launchAppAtLoginButton)
        styleCheckbox(autoStartTrackingButton)
        styleCheckbox(automaticUpdateChecksButton)

        launchAppAtLoginButton.target = self
        launchAppAtLoginButton.action = #selector(toggleLaunchAppAtLogin)
        autoStartTrackingButton.target = self
        autoStartTrackingButton.action = #selector(toggleAutoStartTrackingFromSettings)
        automaticUpdateChecksButton.target = self
        automaticUpdateChecksButton.action = #selector(toggleAutomaticUpdateChecks)

        let activationHint = hint("Already bought a license? Paste it below to activate this Mac.")
        let activationRow = row([
            licenseKeyInput,
            button("Activate", #selector(activateLicenseFromSettings)),
        ])
        licenseActivationHint = activationHint
        licenseActivationRow = activationRow

        let accountCard = card("account", views: [
            billingStatusLabel,
            row([
                button("Get License", #selector(buyLicense)),
                button("Manage Billing", #selector(manageBilling)),
                button("Refresh License", #selector(refreshLicenseFromSettings)),
            ]),
            activationHint,
            activationRow,
        ])

        let agentsCard = card("tracked_agents", views: [
            makeTrackedAgentsView(),
            hint("Choose which local agents are counted in your dashboard and share card."),
        ])

        let startupCard = card("startup", views: [
            launchAppAtLoginButton,
            autoStartTrackingButton,
        ])

        let updatesCard = card("updates", views: [
            automaticUpdateChecksButton,
            row([
                button("Check Now", #selector(checkForUpdatesFromSettings)),
                updateStatusLabel,
            ]),
        ])

        let cards = [accountCard, agentsCard, startupCard, updatesCard]

        root.addArrangedSubview(heading)
        root.addArrangedSubview(settingsMessageLabel)
        for card in cards {
            root.addArrangedSubview(card)
        }

        let container = BackgroundView()
        container.addSubview(root)
        root.translatesAutoresizingMaskIntoConstraints = false
        NSLayoutConstraint.activate([
            root.leadingAnchor.constraint(equalTo: container.leadingAnchor),
            root.trailingAnchor.constraint(lessThanOrEqualTo: container.trailingAnchor),
            root.topAnchor.constraint(equalTo: container.topAnchor),
            root.bottomAnchor.constraint(lessThanOrEqualTo: container.bottomAnchor),
        ])
        // Every card spans the full content width so headers and rows line up.
        for card in cards {
            card.widthAnchor.constraint(equalToConstant: settingsContentWidth).isActive = true
        }
        return container
    }

    /// A bordered panel grouping a titled settings section.
    private func card(_ title: String, views: [NSView]) -> NSStackView {
        let stack = NSStackView()
        stack.orientation = .vertical
        stack.alignment = .leading
        stack.spacing = 10
        stack.edgeInsets = NSEdgeInsets(top: 14, left: 16, bottom: 14, right: 16)
        stack.wantsLayer = true
        stack.layer?.backgroundColor = Theme.panel.cgColor
        stack.layer?.cornerRadius = 12
        stack.layer?.borderWidth = 1
        stack.layer?.borderColor = Theme.line.cgColor
        stack.addArrangedSubview(promptHeader(title))
        for view in views {
            stack.addArrangedSubview(view)
        }
        return stack
    }

    /// A wrapping muted helper line sized to the card's inner width.
    private func hint(_ text: String) -> NSTextField {
        let label = NSTextField(wrappingLabelWithString: text)
        label.font = Theme.mono(11)
        label.textColor = Theme.muted
        label.isEditable = false
        label.isSelectable = false
        label.drawsBackground = false
        label.isBezeled = false
        label.preferredMaxLayoutWidth = settingsCardInnerWidth
        label.widthAnchor.constraint(equalToConstant: settingsCardInnerWidth).isActive = true
        return label
    }

    private func styleCheckbox(_ checkbox: NSButton) {
        checkbox.attributedTitle = NSAttributedString(string: checkbox.title, attributes: [
            .font: Theme.mono(12),
            .foregroundColor: Theme.ink,
        ])
    }

    private func styleTextInput(_ input: NSTextField, placeholder: String) {
        input.placeholderString = placeholder
        input.font = Theme.mono(12)
        input.textColor = Theme.ink
        input.backgroundColor = Theme.inset
        input.isBezeled = true
        input.bezelStyle = .roundedBezel
        input.translatesAutoresizingMaskIntoConstraints = false
        input.widthAnchor.constraint(equalToConstant: 300).isActive = true
        input.heightAnchor.constraint(equalToConstant: 30).isActive = true
    }

    private func makeTrackedAgentsView() -> NSView {
        let outer = NSStackView()
        outer.orientation = .vertical
        outer.alignment = .leading
        outer.spacing = 8
        trackedAgentButtons.removeAll()

        for chunkStart in stride(from: 0, to: trackedAgentKeys.count, by: 2) {
            let chunk = Array(trackedAgentKeys[chunkStart..<min(chunkStart + 2, trackedAgentKeys.count)])
            let controls = chunk.map { key -> NSButton in
                let control = NSButton(checkboxWithTitle: trackedAgentLabel(key), target: self, action: #selector(toggleTrackedAgent(_:)))
                control.identifier = NSUserInterfaceItemIdentifier(key)
                styleCheckbox(control)
                control.widthAnchor.constraint(equalToConstant: (settingsCardInnerWidth - 8) / 2).isActive = true
                trackedAgentButtons[key] = control
                return control
            }
            outer.addArrangedSubview(row(controls))
        }

        return outer
    }

    private func trackedAgentLabel(_ key: String) -> String {
        switch key {
        case "codex": return "Codex"
        case "claude": return "Claude"
        case "cursor": return "Cursor"
        case "terminal_agents": return "Terminal Agents"
        case "antigravity": return "Antigravity"
        default: return key.replacingOccurrences(of: "_", with: " ").capitalized
        }
    }

    private func updateSettingsWindow() {
        guard settingsWindow != nil else { return }
        launchAppAtLoginButton.state = LoginItemManager.isEnabled ? .on : .off
        autoStartTrackingButton.state = (pendingAutoStart ?? snapshot.autoStart) ? .on : .off
        autoStartTrackingButton.isEnabled = pendingAutoStart == nil
        automaticUpdateChecksButton.state = snapshot.settings?.updates?.checkAutomatically == true ? .on : .off
        billingStatusLabel.stringValue = licenseStatusText()
        updateStatusLabel.stringValue = lastUpdateCheckedLabel()
        let shouldShowActivation = snapshot.license?.entitled != true
        licenseActivationHint?.isHidden = !shouldShowActivation
        licenseActivationRow?.isHidden = !shouldShowActivation
        if !shouldShowActivation {
            licenseKeyInput.stringValue = ""
        }
        for key in trackedAgentKeys {
            trackedAgentButtons[key]?.state = snapshot.settings?.trackedAgents?.isEnabled(key) == false ? .off : .on
        }
    }

    func windowWillClose(_ notification: Notification) {
        guard let window = notification.object as? NSWindow, window === settingsWindow else {
            return
        }
        showMainWindow()
    }

    @objc private func shareOnX() {
        showDashboardWindow(dashboardShareURL)
    }

    @objc private func copySummary() {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(snapshot.shareText, forType: .string)
    }

    @objc private func togglePause() {
        Task {
            _ = await client.post(snapshot.paused ? "/control/resume" : "/control/pause")
            await MainActor.run { self.refresh() }
        }
    }

    @objc private func primaryTrackingAction() {
        if !snapshot.online {
            runCommand("start")
            return
        }
        togglePause()
    }

    @objc private func startServices() {
        runCommand("start")
    }

    @objc private func stopServices() {
        runCommand("stop")
    }

    @objc private func restartServices() {
        runCommand("restart")
    }

    @objc private func toggleAutoStart() {
        setAutoStartTracking(!snapshot.autoStart)
    }

    @objc private func toggleLaunchAppAtLogin() {
        do {
            try LoginItemManager.setEnabled(launchAppAtLoginButton.state == .on)
            settingsMessageLabel.stringValue = "Saved"
        } catch {
            settingsMessageLabel.stringValue = "Could not update login setting"
        }
        updateSettingsWindow()
    }

    @objc private func toggleAutoStartTrackingFromSettings() {
        setAutoStartTracking(autoStartTrackingButton.state == .on)
    }

    @objc private func toggleAutomaticUpdateChecks() {
        let enabled = automaticUpdateChecksButton.state == .on
        saveSettings(SettingsPatch(updates: UpdatesPatch(checkAutomatically: enabled)), message: "Saved")
    }

    @objc private func buyLicense() {
        let fallback = "https://trackmy.codes/pricing"
        guard let url = URL(string: snapshot.settings?.billing?.checkoutUrl ?? fallback) else { return }
        openExternally(url)
    }

    @objc private func manageBilling() {
        settingsMessageLabel.stringValue = "Opening billing..."
        Task {
            let portal = await client.openBillingPortal()
            await MainActor.run {
                let fallback = self.snapshot.settings?.billing?.portalUrl ?? "https://trackmy.codes/billing"
                guard let url = URL(string: portal?.url ?? fallback) else {
                    self.settingsMessageLabel.stringValue = "Could not open billing"
                    return
                }
                self.openExternally(url)
                self.settingsMessageLabel.stringValue = portal?.error ?? "Billing opened"
            }
        }
    }

    @objc private func activateLicenseFromSettings() {
        let key = licenseKeyInput.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !key.isEmpty else {
            settingsMessageLabel.stringValue = "Paste a license key first"
            return
        }
        settingsMessageLabel.stringValue = "Activating license..."
        Task {
            let license = await client.activateLicense(key)
            await MainActor.run {
                if let license {
                    self.snapshot.license = license
                    self.licenseKeyInput.stringValue = ""
                    self.settingsMessageLabel.stringValue = "License activated"
                    self.refresh()
                } else {
                    self.settingsMessageLabel.stringValue = "Could not activate license"
                }
                self.updateSettingsWindow()
            }
        }
    }

    @objc private func refreshLicenseFromSettings() {
        settingsMessageLabel.stringValue = "Refreshing license..."
        Task {
            _ = await client.post("/license/refresh")
            await MainActor.run {
                self.settingsMessageLabel.stringValue = "License refreshed"
                self.refresh()
            }
        }
    }

    @objc private func toggleTrackedAgent(_ sender: NSButton) {
        guard let key = sender.identifier?.rawValue else { return }
        let enabled = sender.state == .on
        saveSettings(SettingsPatch(trackedAgents: TrackedAgentsPatch(key: key, enabled: enabled)), message: "Saved")
    }

    @objc private func checkForUpdatesFromSettings() {
        updateStatusLabel.stringValue = "Checking..."
        Task {
            let result = await client.checkUpdates()
            await MainActor.run {
                if let result {
                    self.updateStatusLabel.stringValue = result.statusText
                    self.settingsMessageLabel.stringValue = result.detailText
                } else {
                    self.updateStatusLabel.stringValue = "Could not check"
                    self.settingsMessageLabel.stringValue = "Update check failed"
                }
                self.refresh()
            }
        }
    }

    private func checkForUpdatesSilently() {
        Task {
            let result = await client.checkUpdates()
            await MainActor.run {
                if let result, result.updateAvailable {
                    self.updateStatusLabel.stringValue = result.statusText
                    self.settingsMessageLabel.stringValue = result.detailText
                }
            }
        }
    }

    private func saveSettings(_ patch: SettingsPatch, message: String) {
        settingsMessageLabel.stringValue = "Saving..."
        Task {
            let settings = await client.putSettings(patch)
            await MainActor.run {
                if let settings {
                    self.snapshot.settings = settings
                    self.settingsMessageLabel.stringValue = message
                } else {
                    self.settingsMessageLabel.stringValue = "Could not save settings"
                }
                self.updateSettingsWindow()
            }
        }
    }

    private func setAutoStartTracking(_ enabled: Bool) {
        guard pendingAutoStart == nil else { return }
        pendingAutoStart = enabled
        snapshot.autoStart = enabled
        settingsMessageLabel.stringValue = enabled ? "Auto-start enabled" : "Auto-start disabled"
        updateSettingsWindow()
        rebuildMenu()

        Task {
            let settings = await client.putSettings(SettingsPatch(autoStart: enabled))
            await MainActor.run {
                guard let settings else {
                    self.pendingAutoStart = nil
                    self.snapshot.autoStart = !enabled
                    self.settingsMessageLabel.stringValue = "Could not save"
                    self.updateSettingsWindow()
                    self.rebuildMenu()
                    return
                }
                self.snapshot.settings = settings
                self.pendingAutoStart = nil
                self.snapshot.autoStart = enabled
                self.settingsMessageLabel.stringValue = "Saved"
                self.updateSettingsWindow()
                self.rebuildMenu()
                self.runCommandSilently(enabled ? "auto-start-on" : "auto-start-off")
            }
        }
    }

    @objc private func refreshMenu() {
        refresh()
    }

    @objc private func quit() {
        NSApp.terminate(nil)
    }

    private func runCommand(_ command: String, message: String = "Updated", completion: (@MainActor @Sendable (Bool) -> Void)? = nil) {
        statusItem.button?.title = " ..."
        DispatchQueue.global(qos: .userInitiated).async {
            let status = self.runner.run(command)
            DispatchQueue.main.asyncAfter(deadline: .now() + 1) {
                Task { @MainActor in
                    self.settingsMessageLabel.stringValue = status == 0 ? message : "Could not update"
                    completion?(status == 0)
                    self.refresh()
                }
            }
        }
    }

    private func runCommandSilently(_ command: String) {
        DispatchQueue.global(qos: .utility).async {
            _ = self.runner.run(command)
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.2) {
                Task { @MainActor in
                    self.refresh()
                }
            }
        }
    }

    private func lastUpdateCheckedLabel() -> String {
        guard let lastCheckedAt = snapshot.settings?.updates?.lastCheckedAt, !lastCheckedAt.isEmpty else {
            return "Never checked"
        }
        return "Last checked \(lastCheckedAt)"
    }

    private func licenseStatusText() -> String {
        guard let license = snapshot.license else { return "License status unavailable" }
        var parts = [license.message ?? "License \(license.mode)."]
        if let plan = license.plan, !plan.isEmpty {
            parts.append("Plan: \(plan.capitalized)")
        }
        if let renewsAt = license.subscriptionRenewsAt, !renewsAt.isEmpty {
            parts.append("Renews: \(renewsAt)")
        }
        if let key = license.licenseKey, !key.isEmpty {
            parts.append("Key: \(key)")
        }
        return parts.joined(separator: "\n")
    }
}

private struct LocalClient: Sendable {
    func snapshot() async -> AppSnapshot {
        async let health: HealthResponse? = get("/health")
        async let summary: SummaryResponse? = get("/summary/today")
        async let settings: SettingsResponse? = get("/settings")

        let resolvedHealth = await health
        let resolvedSummary = await summary
        let resolvedSettings = await settings

        return AppSnapshot(
            online: resolvedHealth?.ok == true,
            paused: resolvedSettings?.paused ?? false,
            autoStart: resolvedSettings?.autoStart ?? false,
            helperAutoStartInstalled: resolvedHealth?.services.allSatisfy(\.installed) ?? false,
            license: resolvedHealth?.license,
            settings: resolvedSettings,
            summary: resolvedSummary
        )
    }

    func post(_ path: String) async -> Bool {
        guard let url = URL(string: path, relativeTo: apiBaseURL) else { return false }
        var request = URLRequest(url: url)
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = Data("{}".utf8)
        do {
            let (_, response) = try await URLSession.shared.data(for: request)
            return (response as? HTTPURLResponse)?.statusCode ?? 500 < 400
        } catch {
            return false
        }
    }

    func putSettings(_ patch: SettingsPatch) async -> SettingsResponse? {
        guard let url = URL(string: "/settings", relativeTo: apiBaseURL) else { return nil }
        var request = URLRequest(url: url)
        request.httpMethod = "PUT"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        do {
            request.httpBody = try encoder.encode(patch)
            let (data, response) = try await URLSession.shared.data(for: request)
            guard ((response as? HTTPURLResponse)?.statusCode ?? 500) < 400 else { return nil }
            return try JSONDecoder.trackMyCodes.decode(SettingsResponse.self, from: data)
        } catch {
            return nil
        }
    }

    func checkUpdates() async -> UpdateCheckResponse? {
        await get("/updates/check")
    }

    func openBillingPortal() async -> BillingPortalResponse? {
        await postJSON("/license/portal", body: EmptyRequest())
    }

    func activateLicense(_ key: String) async -> LicenseStatus? {
        await postJSON("/license/activate", body: LicenseActivationRequest(licenseKey: key))
    }

    private func postJSON<T: Decodable, Body: Encodable>(_ path: String, body: Body) async -> T? {
        guard let url = URL(string: path, relativeTo: apiBaseURL) else { return nil }
        var request = URLRequest(url: url)
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        do {
            request.httpBody = try encoder.encode(body)
            let (data, response) = try await URLSession.shared.data(for: request)
            guard ((response as? HTTPURLResponse)?.statusCode ?? 500) < 400 else { return nil }
            return try JSONDecoder.trackMyCodes.decode(T.self, from: data)
        } catch {
            return nil
        }
    }

    private func get<T: Decodable>(_ path: String) async -> T? {
        guard let url = URL(string: path, relativeTo: apiBaseURL) else { return nil }
        do {
            let (data, response) = try await URLSession.shared.data(from: url)
            guard ((response as? HTTPURLResponse)?.statusCode ?? 500) < 400 else { return nil }
            return try JSONDecoder.trackMyCodes.decode(T.self, from: data)
        } catch {
            return nil
        }
    }
}

private struct AgentwatchRunner: Sendable {
    func run(_ command: String) -> Int32 {
        let repo = findRepoRoot()
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
        process.arguments = arguments(for: command)
        var env = ProcessInfo.processInfo.environment
        if let repo {
            env["PYTHONPATH"] = repo.path
            process.currentDirectoryURL = repo
        }
        process.environment = env
        do {
            try process.run()
            process.waitUntilExit()
            return process.terminationStatus
        } catch {
            return 127
        }
    }

    private func arguments(for command: String) -> [String] {
        if command == "start" {
            return ["-B", "-m", "trackmycodes", "start", "--binary", "/usr/bin/python3"]
        }
        if command == "auto-start-on" {
            return ["-B", "-m", "trackmycodes", "auto-start", "on", "--binary", "/usr/bin/python3"]
        }
        if command == "auto-start-off" {
            return ["-B", "-m", "trackmycodes", "auto-start", "off"]
        }
        return ["-B", "-m", "trackmycodes", command]
    }

    private func findRepoRoot() -> URL? {
        if let override = ProcessInfo.processInfo.environment["TRACKMYCODES_REPO"] {
            return URL(fileURLWithPath: override)
        }
        if let resourceURL = Bundle.main.resourceURL?.appendingPathComponent("trackmycodes-repo-path.txt"),
           let value = try? String(contentsOf: resourceURL, encoding: .utf8).trimmingCharacters(in: .whitespacesAndNewlines),
           !value.isEmpty {
            return URL(fileURLWithPath: value)
        }
        var current = URL(fileURLWithPath: FileManager.default.currentDirectoryPath)
        for _ in 0..<8 {
            let pyproject = current.appendingPathComponent("pyproject.toml").path
            let package = current.appendingPathComponent("trackmycodes").path
            if FileManager.default.fileExists(atPath: pyproject), FileManager.default.fileExists(atPath: package) {
                return current
            }
            current.deleteLastPathComponent()
        }
        return nil
    }
}

private struct AppSnapshot: Sendable {
    var online: Bool
    var paused: Bool
    var autoStart: Bool
    var helperAutoStartInstalled: Bool
    var license: LicenseStatus?
    var settings: SettingsResponse?
    var summary: SummaryResponse?

    static let empty = AppSnapshot(
        online: false,
        paused: false,
        autoStart: false,
        helperAutoStartInstalled: false,
        license: nil,
        settings: nil,
        summary: nil
    )

    var todaySeconds: Int {
        summary?.statusTotalSeconds ?? summary?.totalSeconds ?? 0
    }

    var agents: [AgentStatus] {
        summary?.agentStatuses ?? []
    }

    var trackingLabel: String {
        if !online { return "Stopped" }
        if paused { return "Paused" }
        if summary?.statusIsTracking == true || summary?.isTracking == true { return "Active" }
        return "Idle"
    }

    var primaryButtonTitle: String {
        if !online { return "Start Tracking" }
        return paused ? "Start Tracking" : "Pause Tracking"
    }

    var menuTitle: String {
        online ? "TMC \(formatDuration(todaySeconds))" : "TMC Off"
    }

    /// Text shown beside the logo glyph in the menu bar (icon carries the brand).
    var menuBarTitle: String {
        online ? " \(formatDuration(todaySeconds))" : ""
    }

    var tooltip: String {
        "TrackMyCodes - \(trackingLabel)"
    }

    var shareText: String {
        var lines = ["My coding agents worked \(formatDuration(todaySeconds)) today.", ""]
        let topAgents = agents.prefix(3)
        for agent in topAgents {
            lines.append("\(agent.displayName): \(formatDuration(agent.totalSeconds))")
        }
        lines.append("")
        lines.append("Tracked locally with TrackMyCodes.")
        return lines.joined(separator: "\n")
    }
}

private struct HealthResponse: Decodable, Sendable {
    var ok: Bool
    var license: LicenseStatus
    var services: [ServiceStatus]
}

private struct LicenseStatus: Decodable, Sendable {
    var mode: String
    var entitled: Bool
    var message: String?
    var plan: String?
    var licenseKey: String?
    var subscriptionRenewsAt: String?
}

private struct ServiceStatus: Decodable, Sendable {
    var installed: Bool
    var loaded: Bool
}

private struct SettingsResponse: Decodable, Sendable {
    var paused: Bool
    var autoStart: Bool?
    var updates: UpdateSettings?
    var billing: BillingSettings?
    var trackedAgents: TrackedAgentsSettings?
}

private struct UpdateSettings: Decodable, Sendable {
    var checkAutomatically: Bool?
    var lastCheckedAt: String?
    var manifestUrl: String?
}

private struct BillingSettings: Decodable, Sendable {
    var checkoutUrl: String?
    var portalUrl: String?
}

private struct BillingPortalResponse: Decodable, Sendable {
    var url: String?
    var error: String?
}

private struct TrackedAgentsSettings: Decodable, Sendable {
    var codex: Bool?
    var claude: Bool?
    var cursor: Bool?
    var terminalAgents: Bool?
    var antigravity: Bool?

    func isEnabled(_ key: String) -> Bool {
        switch key {
        case "codex": return codex ?? true
        case "claude": return claude ?? true
        case "cursor": return cursor ?? true
        case "terminal_agents": return terminalAgents ?? true
        case "antigravity": return antigravity ?? true
        default: return true
        }
    }
}

private struct EmptyRequest: Encodable, Sendable {}

private struct LicenseActivationRequest: Encodable, Sendable {
    var licenseKey: String
}

private struct SettingsPatch: Encodable, Sendable {
    var paused: Bool?
    var autoStart: Bool?
    var updates: UpdatesPatch?
    var trackedAgents: TrackedAgentsPatch?

    init(paused: Bool? = nil, autoStart: Bool? = nil, updates: UpdatesPatch? = nil, trackedAgents: TrackedAgentsPatch? = nil) {
        self.paused = paused
        self.autoStart = autoStart
        self.updates = updates
        self.trackedAgents = trackedAgents
    }
}

private struct UpdatesPatch: Encodable, Sendable {
    var checkAutomatically: Bool?
}

private struct TrackedAgentsPatch: Encodable, Sendable {
    var codex: Bool?
    var claude: Bool?
    var cursor: Bool?
    var terminalAgents: Bool?
    var antigravity: Bool?

    init(key: String, enabled: Bool) {
        switch key {
        case "codex": codex = enabled
        case "claude": claude = enabled
        case "cursor": cursor = enabled
        case "terminal_agents": terminalAgents = enabled
        case "antigravity": antigravity = enabled
        default: break
        }
    }
}

private struct UpdateCheckResponse: Decodable, Sendable {
    var latestVersion: String?
    var updateAvailable: Bool
    var checked: Bool
    var error: String?
    var downloadUrl: String?
    var releaseNotes: String?

    var statusText: String {
        if updateAvailable {
            return "v\(latestVersion ?? "") available"
        }
        if checked {
            return "Up to date"
        }
        return "Not checked"
    }

    var detailText: String {
        error ?? releaseNotes ?? downloadUrl ?? statusText
    }
}

private struct SummaryResponse: Decodable, Sendable {
    var totalSeconds: Int
    var isTracking: Bool
    var statusTotalSeconds: Int?
    var statusIsTracking: Bool?
    var agentStatuses: [AgentStatus]
}

private struct AgentStatus: Decodable, Sendable {
    var name: String
    var isTracking: Bool
    var activeSources: [String]
    var totalSeconds: Int
    var activities: [AgentActivity]
    var inputStatus: InputStatus?

    var displayName: String {
        name.split(separator: "-").map { $0.capitalized }.joined(separator: " ")
    }

    var state: String {
        if isTracking || inputStatus?.isActive == true { return "Active" }
        return "Idle"
    }

    var isIdle: Bool {
        state == "Idle"
    }

    var sourceLabel: String {
        let labels = activeSources.isEmpty ? activities.map(\.name) : activeSources
        return labels.isEmpty ? "none" : labels.joined(separator: ", ")
    }

    var statusLine: String {
        "\(displayName): \(state) | \(formatDuration(totalSeconds))"
    }

    var activityLine: String {
        "Activity: \(sourceLabel)"
    }
}

private struct AgentActivity: Decodable, Sendable {
    var name: String
    var seconds: Int
}

private struct InputStatus: Decodable, Sendable {
    var isActive: Bool
}

private enum LoginItemManager {
    static let label = "com.trackmycodes.menubar"

    static var plistURL: URL {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/LaunchAgents/\(label).plist")
    }

    static var isEnabled: Bool {
        FileManager.default.fileExists(atPath: plistURL.path)
    }

    static func setEnabled(_ enabled: Bool) throws {
        if enabled {
            try enable()
        } else {
            try disable()
        }
    }

    private static func enable() throws {
        let appPath = Bundle.main.bundlePath
        let home = FileManager.default.homeDirectoryForCurrentUser
        let logDir = home.appendingPathComponent(".trackmycodes/logs")
        try FileManager.default.createDirectory(at: plistURL.deletingLastPathComponent(), withIntermediateDirectories: true)
        try FileManager.default.createDirectory(at: logDir, withIntermediateDirectories: true)
        let plist: [String: Any] = [
            "Label": label,
            "ProgramArguments": ["/usr/bin/open", "-a", appPath],
            "RunAtLoad": true,
            "StandardOutPath": logDir.appendingPathComponent("menubar.launchd.log").path,
            "StandardErrorPath": logDir.appendingPathComponent("menubar.launchd.err.log").path,
        ]
        let data = try PropertyListSerialization.data(fromPropertyList: plist, format: .xml, options: 0)
        try data.write(to: plistURL)
        _ = runLaunchctl(["bootout", guiLabel], ignoreFailure: true)
        _ = runLaunchctl(["bootstrap", guiDomain, plistURL.path], ignoreFailure: true)
    }

    private static func disable() throws {
        _ = runLaunchctl(["bootout", guiLabel], ignoreFailure: true)
        if FileManager.default.fileExists(atPath: plistURL.path) {
            try FileManager.default.removeItem(at: plistURL)
        }
    }

    private static var guiDomain: String {
        "gui/\(getuid())"
    }

    private static var guiLabel: String {
        "\(guiDomain)/\(label)"
    }

    private static func runLaunchctl(_ arguments: [String], ignoreFailure: Bool = false) -> Int32 {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/bin/launchctl")
        process.arguments = arguments
        do {
            try process.run()
            process.waitUntilExit()
            if process.terminationStatus != 0 && !ignoreFailure {
                return process.terminationStatus
            }
            return process.terminationStatus
        } catch {
            return 127
        }
    }
}

private extension JSONDecoder {
    static var trackMyCodes: JSONDecoder {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return decoder
    }
}

private func formatDuration(_ seconds: Int) -> String {
    let seconds = max(0, seconds)
    let hours = seconds / 3600
    let minutes = (seconds % 3600) / 60
    if hours > 0 {
        return "\(hours)h \(minutes)m"
    }
    if minutes > 0 {
        return "\(minutes)m"
    }
    return "\(seconds)s"
}


let app = NSApplication.shared
let delegate = TrackMyCodesApp()
app.delegate = delegate
app.setActivationPolicy(.regular)
delegate.startApp()
app.run()
