import AppKit
import Combine
import QuartzCore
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
    private var orbDragPointerOffset: NSPoint?
    private var originToRestoreAfterCollapse: NSPoint?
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
            onOrbDrag: { [weak self] ended in self?.moveOrb(ended: ended) }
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
                    self?.resizePanelToFit(anchorTopRight: false, animated: true)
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
        if !controller.isExpanded {
            originToRestoreAfterCollapse = panel.frame.origin
        }
        controller.isExpanded = true
        if focusInput {
            controller.focusNonce += 1
            NSApp.activate(ignoringOtherApps: true)
            panel.makeKeyAndOrderFront(nil)
        } else {
            panel.orderFrontRegardless()
        }
    }

    private func collapseHud() {
        if client.assistantState == .speaking {
            client.stopSpeaking()
        }
        controller.isExpanded = false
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

    private func resizePanelToFit(anchorTopRight: Bool, animated: Bool = false) {
        guard let hosting = panel.contentView as? NSHostingView<HudRootContainer> else { return }
        let targetSize = hosting.fittingSize
        guard targetSize.width > 10, targetSize.height > 10 else { return }

        var frame = panel.frame
        let screenFrame = (panel.screen ?? NSScreen.main)?.visibleFrame
            ?? NSRect(x: 0, y: 0, width: 1200, height: 800)

        if anchorTopRight {
            frame.origin.x = screenFrame.maxX - targetSize.width - 18
            frame.origin.y = screenFrame.maxY - targetSize.height - 18
        } else if !controller.isExpanded, let restoreOrigin = originToRestoreAfterCollapse {
            frame.origin = restoreOrigin
            originToRestoreAfterCollapse = nil
        }

        frame.size = targetSize
        if frame.maxX > screenFrame.maxX {
            frame.origin.x = screenFrame.maxX - frame.width
        }
        if animated {
            NSAnimationContext.runAnimationGroup { context in
                context.duration = 0.28
                context.timingFunction = CAMediaTimingFunction(name: .easeInEaseOut)
                panel.animator().setFrame(frame, display: true)
            }
        } else {
            panel.setFrame(frame, display: true, animate: false)
        }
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

    private func moveOrb(ended: Bool) {
        let mouseLocation = NSEvent.mouseLocation
        if orbDragPointerOffset == nil {
            let origin = panel.frame.origin
            orbDragPointerOffset = NSPoint(x: mouseLocation.x - origin.x, y: mouseLocation.y - origin.y)
        }
        if let pointerOffset = orbDragPointerOffset {
            var origin = NSPoint(x: mouseLocation.x - pointerOffset.x, y: mouseLocation.y - pointerOffset.y)
            let visible = (panel.screen ?? NSScreen.main)?.visibleFrame
                ?? NSRect(x: 0, y: 0, width: 1200, height: 800)
            origin.x = min(max(origin.x, visible.minX + 8), visible.maxX - panel.frame.width - 8)
            origin.y = min(max(origin.y, visible.minY + 8), visible.maxY - panel.frame.height - 8)
            panel.setFrameOrigin(origin)
        }
        if ended {
            orbDragPointerOffset = nil
            savePanelPosition()
        }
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
    var onOrbDrag: (Bool) -> Void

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
