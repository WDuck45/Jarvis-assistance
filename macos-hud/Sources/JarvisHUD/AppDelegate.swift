import AppKit
import Combine
import SwiftUI

@MainActor
final class HudRootController: ObservableObject {
    @Published var isExpanded: Bool = false
    @Published var focusNonce: Int = 0
    @Published var promptInput: String = ""
}

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate {
    private var panel: FloatingPanel!
    private var statusItem: NSStatusItem!
    private var hotkeyManager: HotkeyManager!
    private let client = JarvisClient()
    private let controller = HudRootController()
    private var cancellables = Set<AnyCancellable>()
    private var keyMonitor: Any?
    private var outsideClickMonitor: Any?
    private var orbDragStart: NSPoint?
    private let panelAnchorRightKey = "jarvis.hud.panelAnchorRight"
    private let panelAnchorTopKey = "jarvis.hud.panelAnchorTop"

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.accessory)

        setupPanel()
        setupStatusBar()
        setupHotkeys()
        setupObservers()

        client.onWakeTriggered = { [weak self] in
            self?.expandHud(focusInput: false)
        }
        client.onConfirmationRequested = { [weak self] in
            self?.expandHud(focusInput: false)
        }
        client.connect()
    }

    func applicationWillTerminate(_ notification: Notification) {
        hotkeyManager.unregister()
        if let keyMonitor {
            NSEvent.removeMonitor(keyMonitor)
        }
        if let outsideClickMonitor {
            NSEvent.removeMonitor(outsideClickMonitor)
        }
        client.disconnect()
    }

    private func setupPanel() {
        let screenFrame = NSScreen.main?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1200, height: 800)
        var initialRect = NSRect(
            x: screenFrame.maxX - 96,
            y: screenFrame.maxY - 96,
            width: 80,
            height: 80
        )
        let savedPosition = restoredPanelOrigin(for: initialRect.size)
        let hasRestoredPosition = savedPosition.map { screenFrame.contains($0) } ?? false
        if let savedOrigin = savedPosition, hasRestoredPosition {
            initialRect.origin = savedOrigin
        }

        panel = FloatingPanel(contentRect: initialRect)
        panel.delegate = self
        panel.onEscapePressed = { [weak self] in
            self?.handleEscape()
        }

        let rootView = HudRootContainer(
            client: client,
            controller: controller,
            onDismiss: { [weak self] in self?.collapseHud() },
            onExpand: { [weak self] in self?.expandHud(focusInput: true) },
            onOrbDrag: { [weak self] translation, ended in self?.moveOrb(by: translation, ended: ended) }
        )
        let hostingView = NSHostingView(rootView: rootView)
        panel.contentView = hostingView
        panel.orderFrontRegardless()
        resizePanelToFit(anchorTopRight: !hasRestoredPosition)
    }

    private func setupStatusBar() {
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        if let button = statusItem.button {
            button.image = NSImage(
                systemSymbolName: "circle.hexagongrid.fill",
                accessibilityDescription: "J.A.R.V.I.S."
            )
            button.toolTip = "J.A.R.V.I.S. Assistant (⌘/)"
        }

        let menu = NSMenu()
        let toggleItem = NSMenuItem(
            title: "Toggle HUD (⌘/)",
            action: #selector(menuToggleHud),
            keyEquivalent: "/"
        )
        toggleItem.keyEquivalentModifierMask = [.command]
        menu.addItem(toggleItem)

        menu.addItem(
            NSMenuItem(
                title: "Listen Now",
                action: #selector(menuTriggerListen),
                keyEquivalent: ""
            )
        )
        menu.addItem(
            NSMenuItem(
                title: "Stop Speaking",
                action: #selector(menuStopSpeaking),
                keyEquivalent: ""
            )
        )
        menu.addItem(NSMenuItem.separator())
        menu.addItem(
            NSMenuItem(
                title: "Clear Conversation",
                action: #selector(menuClearHistory),
                keyEquivalent: ""
            )
        )
        menu.addItem(NSMenuItem.separator())
        menu.addItem(
            NSMenuItem(
                title: "Quit J.A.R.V.I.S.",
                action: #selector(menuQuit),
                keyEquivalent: "q"
            )
        )
        statusItem.menu = menu
    }

    private func setupHotkeys() {
        hotkeyManager = HotkeyManager { [weak self] in
            self?.toggleHudFromHotkey()
        }
        hotkeyManager.registerCmdSlash()

        keyMonitor = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { [weak self] event in
            if event.keyCode == 53 { // Escape
                self?.handleEscape()
                return nil
            }
            return event
        }

        outsideClickMonitor = NSEvent.addGlobalMonitorForEvents(
            matching: [.leftMouseDown, .rightMouseDown]
        ) { [weak self] _ in
            DispatchQueue.main.async {
                guard let self, self.controller.isExpanded else { return }
                if !self.panel.frame.contains(NSEvent.mouseLocation) {
                    self.collapseHud()
                }
            }
        }
    }

    private func setupObservers() {
        controller.$isExpanded
            .receive(on: DispatchQueue.main)
            .sink { [weak self] _ in
                DispatchQueue.main.async {
                    self?.resizePanelToFit(anchorTopRight: false)
                }
            }
            .store(in: &cancellables)

        client.$responseText
            .combineLatest(client.$pendingConfirmation, client.$assistantState)
            .debounce(for: .milliseconds(35), scheduler: DispatchQueue.main)
            .sink { [weak self] _ in
                self?.resizePanelToFit(anchorTopRight: false)
            }
            .store(in: &cancellables)
    }

    private func toggleHudFromHotkey() {
        if controller.isExpanded {
            if panel.isKeyWindow {
                collapseHud()
            } else {
                expandHud(focusInput: true)
            }
        } else {
            expandHud(focusInput: true)
        }
    }

    private func expandHud(focusInput: Bool) {
        controller.isExpanded = true
        if focusInput {
            controller.focusNonce += 1
            NSApp.activate(ignoringOtherApps: true)
            panel.makeKeyAndOrderFront(nil)
        } else {
            panel.orderFrontRegardless()
        }
        DispatchQueue.main.async { [weak self] in
            self?.resizePanelToFit(anchorTopRight: false)
        }
    }

    private func collapseHud() {
        if client.assistantState == .speaking {
            client.stopSpeaking()
        }
        controller.isExpanded = false
        DispatchQueue.main.async { [weak self] in
            self?.resizePanelToFit(anchorTopRight: false)
        }
    }

    private func handleEscape() {
        if client.assistantState == .speaking {
            client.stopSpeaking()
            return
        }
        if controller.isExpanded {
            collapseHud()
        }
    }

    private func resizePanelToFit(anchorTopRight: Bool) {
        guard let hosting = panel.contentView as? NSHostingView<HudRootContainer> else { return }
        let targetSize = hosting.fittingSize
        guard targetSize.width > 10, targetSize.height > 10 else { return }

        var frame = panel.frame
        let screenFrame = (panel.screen ?? NSScreen.main)?.visibleFrame
            ?? NSRect(x: 0, y: 0, width: 1200, height: 800)

        if anchorTopRight {
            frame.origin.x = screenFrame.maxX - targetSize.width - 18
            frame.origin.y = screenFrame.maxY - targetSize.height - 18
        } else {
            // Keep top-right edge stable when expanding/collapsing, clamped inside screen
            let oldTop = frame.maxY
            let oldRight = frame.maxX
            frame.origin.x = oldRight - targetSize.width
            frame.origin.y = oldTop - targetSize.height
        }

        frame.size = targetSize
        if frame.minX < screenFrame.minX + 12 {
            frame.origin.x = screenFrame.minX + 12
        }
        if frame.maxX > screenFrame.maxX - 12 {
            frame.origin.x = screenFrame.maxX - frame.width - 12
        }
        if frame.minY < screenFrame.minY + 12 {
            frame.origin.y = screenFrame.minY + 12
        }
        if frame.maxY > screenFrame.maxY - 12 {
            frame.origin.y = screenFrame.maxY - frame.height - 12
        }

        panel.setFrame(frame, display: true, animate: false)
    }

    private func restoredPanelOrigin(for panelSize: NSSize) -> NSPoint? {
        let defaults = UserDefaults.standard
        guard defaults.object(forKey: panelAnchorRightKey) != nil,
              defaults.object(forKey: panelAnchorTopKey) != nil else { return nil }
        return NSPoint(
            x: defaults.double(forKey: panelAnchorRightKey) - panelSize.width,
            y: defaults.double(forKey: panelAnchorTopKey) - panelSize.height
        )
    }

    private func moveOrb(by translation: CGSize, ended: Bool) {
        if orbDragStart == nil { orbDragStart = panel.frame.origin }
        guard let start = orbDragStart else { return }
        var frame = panel.frame
        frame.origin = NSPoint(x: start.x + translation.width, y: start.y - translation.height)
        let visible = (panel.screen ?? NSScreen.main)?.visibleFrame ?? frame
        frame.origin.x = min(max(frame.origin.x, visible.minX + 8), visible.maxX - frame.width - 8)
        frame.origin.y = min(max(frame.origin.y, visible.minY + 8), visible.maxY - frame.height - 8)
        panel.setFrameOrigin(frame.origin)
        if ended {
            orbDragStart = nil
            savePanelPosition()
        }
    }

    func windowDidMove(_ notification: Notification) {
        savePanelPosition()
    }

    private func savePanelPosition() {
        // Persist the stable top-right anchor, not a size-dependent origin.
        UserDefaults.standard.set(panel.frame.maxX, forKey: panelAnchorRightKey)
        UserDefaults.standard.set(panel.frame.maxY, forKey: panelAnchorTopKey)
    }

    @objc private func menuToggleHud() {
        toggleHudFromHotkey()
    }

    @objc private func menuTriggerListen() {
        expandHud(focusInput: false)
        client.triggerListen()
    }

    @objc private func menuStopSpeaking() {
        client.stopSpeaking()
    }

    @objc private func menuClearHistory() {
        client.clearHistory()
    }

    @objc private func menuQuit() {
        NSApp.terminate(nil)
    }
}

struct HudRootContainer: View {
    @ObservedObject var client: JarvisClient
    @ObservedObject var controller: HudRootController
    var onDismiss: () -> Void
    var onExpand: () -> Void
    var onOrbDrag: (CGSize, Bool) -> Void

    var body: some View {
        HudCardView(
            client: client,
            controller: controller,
            onDismiss: onDismiss,
            onExpand: onExpand,
            onOrbDrag: onOrbDrag
        )
    }
}
