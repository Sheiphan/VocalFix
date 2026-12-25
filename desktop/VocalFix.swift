import AppKit
import UniformTypeIdentifiers
import WebKit

@MainActor
final class VocalFix: NSObject, NSApplicationDelegate, NSWindowDelegate, WKUIDelegate,
    WKNavigationDelegate, WKDownloadDelegate, WKScriptMessageHandler {
    private let files = FileManager.default
    private let engine = Process()
    private let lifetime = Pipe()
    private var urlFile: URL?
    private var engineURL: URL?
    private var logURL: URL?
    private var webView: WKWebView?
    private var window: NSWindow?
    private var quitting = false
    private var destinations: [ObjectIdentifier: URL] = [:]
    var handed: [URL] = []          // clips to open once the editor has loaded
    private var editorReady = false

    func applicationDidFinishLaunching(_ notification: Notification) {
        setupMenu()
        let window = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 1240, height: 800),
            styleMask: [.titled, .closable, .miniaturizable, .resizable],
            backing: .buffered, defer: false
        )
        window.title = "VocalFix"
        window.appearance = NSAppearance(named: .darkAqua)
        window.backgroundColor = NSColor(srgbRed: 0.035, green: 0.035, blue: 0.055, alpha: 1)
        window.contentMinSize = NSSize(width: 820, height: 600)
        window.center()
        window.delegate = self
        window.isReleasedWhenClosed = false
        let title = NSTextField(labelWithString: "VocalFix")
        title.font = .systemFont(ofSize: 30, weight: .bold)
        let label = NSTextField(labelWithString: "Starting the audio engine…")
        label.textColor = .secondaryLabelColor
        let indicator = NSProgressIndicator()
        indicator.style = .spinning
        indicator.controlSize = .small
        indicator.startAnimation(nil)
        let stack = NSStackView(views: [title, label, indicator])
        stack.orientation = .vertical
        stack.spacing = 14
        stack.translatesAutoresizingMaskIntoConstraints = false
        if let content = window.contentView {
            content.addSubview(stack)
            NSLayoutConstraint.activate([
                stack.centerXAnchor.constraint(equalTo: content.centerXAnchor),
                stack.centerYAnchor.constraint(equalTo: content.centerYAnchor)
            ])
        }
        self.window = window
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)

        do {
            try launchEngine()
            Task { await openWhenReady() }
        } catch {
            showFailure("Could not start VocalFix.", error.localizedDescription)
        }
    }

    // A clip opened with VocalFix, from Finder or from a DAW.
    func application(_ application: NSApplication, open urls: [URL]) {
        handed += urls.filter(\.isFileURL)
        passOn()
    }

    private func passOn() {
        guard editorReady, let webView, !handed.isEmpty else { return }
        let paths = handed.map(\.path)
        handed = []
        window?.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        webView.callAsyncJavaScript("for (const path of paths) window.vocalfixOpenFile(path);",
                                    arguments: ["paths": paths], in: nil, in: .page, completionHandler: nil)
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        editorReady = true
        passOn()
    }

    // The page asks for what a web page can't do: drag a finished file out of the window, or show it in Finder.
    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.frameInfo.isMainFrame, let body = message.body as? [String: String],
              let action = body["action"], let path = body["path"], files.fileExists(atPath: path) else { return }
        let url = URL(fileURLWithPath: path)
        if action == "show" {
            NSWorkspace.shared.activateFileViewerSelecting([url])
        } else if action == "drag", let webView, let window, NSEvent.pressedMouseButtons & 1 == 1 {
            let at = webView.convert(window.mouseLocationOutsideOfEventStream, from: nil)
            guard let event = NSEvent.mouseEvent(
                with: .leftMouseDragged, location: window.mouseLocationOutsideOfEventStream, modifierFlags: [],
                timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: window.windowNumber,
                context: nil, eventNumber: 0, clickCount: 1, pressure: 1) else { return }
            let item = NSDraggingItem(pasteboardWriter: url as NSURL)
            let picture = NSWorkspace.shared.icon(forFile: path)
            item.setDraggingFrame(NSRect(x: at.x - 24, y: at.y - 24, width: 48, height: 48), contents: picture)
            webView.beginDraggingSession(with: [item], event: event, source: outgoing)
        }
    }

    private let outgoing = Outgoing()

    private func setupMenu() {
        let menu = NSMenu()
        let application = NSMenuItem()
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "Quit VocalFix", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        menu.addItem(application)
        application.submenu = appMenu

        let edit = NSMenuItem()
        let editMenu = NSMenu(title: "Edit")
        for (title, action, key) in [
            ("Cut", "cut:", "x"), ("Copy", "copy:", "c"), ("Paste", "paste:", "v"),
            ("Select All", "selectAll:", "a")
        ] {
            editMenu.addItem(withTitle: title, action: NSSelectorFromString(action), keyEquivalent: key)
        }
        menu.addItem(edit)
        edit.submenu = editMenu
        NSApp.mainMenu = menu
    }

    private func launchEngine() throws {
        guard let resources = Bundle.main.resourceURL else { throw CocoaError(.fileNoSuchFile) }
        var env = ProcessInfo.processInfo.environment
        let support = files.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        let caches = files.urls(for: .cachesDirectory, in: .userDomainMask)[0]
        let data = env["VOCALFIX_DATA_DIR"].map { URL(fileURLWithPath: $0) } ?? support.appendingPathComponent("VocalFix")
        let cache = env["VOCALFIX_CACHE_DIR"].map { URL(fileURLWithPath: $0) } ?? caches.appendingPathComponent("VocalFix")
        try files.createDirectory(at: data, withIntermediateDirectories: true)
        try files.createDirectory(at: cache, withIntermediateDirectories: true)
        let log = data.appendingPathComponent("engine.log")
        files.createFile(atPath: log.path, contents: nil)
        let handle = try FileHandle(forWritingTo: log)
        logURL = log
        let portFile = files.temporaryDirectory.appendingPathComponent("vocalfix-\(UUID().uuidString).url")
        urlFile = portFile

        env["VOCALFIX_DATA_DIR"] = data.path
        env["VOCALFIX_CACHE_DIR"] = cache.path
        env["VOCALFIX_DESKTOP"] = "1"
        env["NUMBA_CACHE_DIR"] = cache.appendingPathComponent("numba").path
        engine.executableURL = resources.appendingPathComponent("Python/bin/python3.11")
        engine.arguments = ["-I", resources.appendingPathComponent("engine.py").path, portFile.path]
        engine.currentDirectoryURL = data
        engine.environment = env
        engine.standardInput = lifetime
        engine.standardOutput = handle
        engine.standardError = handle
        try engine.run()
        try? handle.close()
    }

    private func openWhenReady() async {
        guard let portFile = urlFile else { return }
        for _ in 0..<120 where engine.isRunning {
            if quitting { return }
            if let raw = try? String(contentsOf: portFile, encoding: .utf8),
               let url = URL(string: raw), url.host == "127.0.0.1", url.port != nil,
               let (_, response) = try? await URLSession.shared.data(for: URLRequest(url: url, timeoutInterval: 0.6)),
               (response as? HTTPURLResponse)?.statusCode == 200 {
                engineURL = url
                let config = WKWebViewConfiguration()
                let script = WKUserScript(
                    source: "window.vocalfixDesktop = true;",
                    injectionTime: .atDocumentStart, forMainFrameOnly: true
                )
                config.userContentController.addUserScript(script)
                config.userContentController.add(self, name: "vocalfix")
                let web = WKWebView(frame: .zero, configuration: config)
                web.uiDelegate = self
                web.navigationDelegate = self
                web.load(URLRequest(url: url))
                webView = web
                window?.contentView = web
                window?.makeFirstResponder(web)
                return
            }
            try? await Task.sleep(nanoseconds: 200_000_000)
        }
        if !quitting {
            showFailure("The audio engine did not start.", logURL?.path ?? "The engine log is unavailable.")
        }
    }

    private func showFailure(_ message: String, _ details: String) {
        let alert = NSAlert()
        alert.alertStyle = .warning
        alert.messageText = message
        alert.informativeText = details
        alert.addButton(withTitle: "OK")
        if let window { alert.beginSheetModal(for: window) } else { alert.runModal() }
    }

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        NSApp.terminate(sender)
        return false
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        guard let webView, let window else { return .terminateNow }
        quitting = true
        webView.evaluateJavaScript("window.vocalfixCloseState?.()") { [weak self] result, _ in
            guard let self else { return }
            let state = result as? [String: Bool] ?? [:]
            if state["busy"] == true {
                self.quitting = false
                sender.reply(toApplicationShouldTerminate: false)
                self.showFailure("VocalFix is still working.", "Wait for the current operation before quitting.")
            } else if state["pending"] == true {
                let alert = NSAlert()
                alert.messageText = "Discard the preview and quit?"
                alert.informativeText = "Accepted repairs are saved in the session."
                alert.addButton(withTitle: "Keep editing")
                alert.addButton(withTitle: "Discard and quit")
                alert.beginSheetModal(for: window) { choice in
                    let close = choice == .alertSecondButtonReturn
                    self.quitting = close
                    sender.reply(toApplicationShouldTerminate: close)
                }
            } else {
                sender.reply(toApplicationShouldTerminate: true)
            }
        }
        return .terminateLater
    }

    func applicationWillTerminate(_ notification: Notification) {
        quitting = true
        try? lifetime.fileHandleForWriting.close()
        if let urlFile { try? files.removeItem(at: urlFile) }
    }

    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        let panel = NSOpenPanel()
        panel.allowedContentTypes = [.audio]
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.canChooseDirectories = parameters.allowsDirectories
        guard let window else { completionHandler(nil); return }
        panel.beginSheetModal(for: window) { response in
            completionHandler(response == .OK ? panel.urls : nil)
        }
    }

    // macOS asks for microphone access itself. The page is our own local editor, so WebKit needn't ask again.
    func webView(_ webView: WKWebView, requestMediaCapturePermissionFor origin: WKSecurityOrigin,
                 initiatedByFrame frame: WKFrameInfo, type: WKMediaCaptureType,
                 decisionHandler: @escaping (WKPermissionDecision) -> Void) {
        let local = origin.host == engineURL?.host && origin.port == engineURL?.port
        decisionHandler(local && type == .microphone ? .grant : .deny)
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let alert = NSAlert()
        alert.messageText = message
        alert.addButton(withTitle: "Continue")
        alert.addButton(withTitle: "Cancel")
        guard let window else { completionHandler(false); return }
        alert.beginSheetModal(for: window) { completionHandler($0 == .alertFirstButtonReturn) }
    }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        let url = action.request.url
        let local = url?.scheme == "http" && url?.host == engineURL?.host && url?.port == engineURL?.port
        decisionHandler(local ? (action.shouldPerformDownload ? .download : .allow) : .cancel)
    }

    func webView(_ webView: WKWebView, decidePolicyFor response: WKNavigationResponse,
                 decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        decisionHandler(response.response.url?.path.contains("/download/") == true ? .download : .allow)
    }

    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
        download.delegate = self
    }

    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) {
        download.delegate = self
    }

    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse,
                  suggestedFilename: String, completionHandler: @escaping (URL?) -> Void) {
        let panel = NSSavePanel()
        panel.nameFieldStringValue = suggestedFilename
        let suffix = (suggestedFilename as NSString).pathExtension
        panel.allowedContentTypes = [UTType(filenameExtension: suffix.isEmpty ? "wav" : suffix) ?? .audio]
        guard let window else { completionHandler(nil); return }
        panel.beginSheetModal(for: window) { choice in
            guard choice == .OK, let destination = panel.url else { completionHandler(nil); return }
            // WebKit requires a new file. Save under a temporary name until the download finishes.
            let temporary = destination.deletingLastPathComponent().appendingPathComponent(".vocalfix-\(UUID().uuidString).\(destination.pathExtension)")
            self.destinations[ObjectIdentifier(download)] = destination
            self.temporaryFiles[ObjectIdentifier(download)] = temporary
            completionHandler(temporary)
        }
    }

    private var temporaryFiles: [ObjectIdentifier: URL] = [:]

    func downloadDidFinish(_ download: WKDownload) {
        let key = ObjectIdentifier(download)
        guard let temp = temporaryFiles.removeValue(forKey: key),
              let destination = destinations.removeValue(forKey: key) else { return }
        do {
            if files.fileExists(atPath: destination.path) {
                _ = try files.replaceItemAt(destination, withItemAt: temp)
            } else {
                try files.moveItem(at: temp, to: destination)
            }
        } catch {
            try? files.removeItem(at: temp)
            showFailure("Could not save the exported file.", error.localizedDescription)
        }
    }

    func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
        let key = ObjectIdentifier(download)
        destinations.removeValue(forKey: key)
        if let temporary = temporaryFiles.removeValue(forKey: key) { try? files.removeItem(at: temporary) }
        if (error as NSError).code != NSURLErrorCancelled {
            showFailure("Could not download the exported file.", error.localizedDescription)
        }
    }
}

// Files dragged out are copies: the other program must not move or delete ours.
final class Outgoing: NSObject, NSDraggingSource {
    func draggingSession(_ session: NSDraggingSession, sourceOperationMaskFor context: NSDraggingContext) -> NSDragOperation {
        .copy
    }
}

@main
struct Launch {
    // Some programs start the app's executable with a file instead of asking macOS to open it. If VocalFix is
    // already running, hand the file to that window rather than starting a second engine.
    static let clips = CommandLine.arguments.dropFirst().filter { FileManager.default.fileExists(atPath: $0) }

    static func handOver() -> Bool {
        guard !clips.isEmpty, let id = Bundle.main.bundleIdentifier,
              let running = NSRunningApplication.runningApplications(withBundleIdentifier: id)
                .first(where: { $0.processIdentifier != getpid() }), let app = running.bundleURL else { return false }
        let open = Process()
        open.executableURL = URL(fileURLWithPath: "/usr/bin/open")
        open.arguments = ["-a", app.path] + clips.map { URL(fileURLWithPath: $0).path }
        guard (try? open.run()) != nil else { return false }
        open.waitUntilExit()
        return open.terminationStatus == 0
    }

    @MainActor
    static func main() {
        if handOver() { return }
        let application = NSApplication.shared
        let delegate = VocalFix()
        delegate.handed = clips.map { URL(fileURLWithPath: $0) }
        application.delegate = delegate
        application.setActivationPolicy(.regular)
        withExtendedLifetime(delegate) { application.run() }
    }
}
