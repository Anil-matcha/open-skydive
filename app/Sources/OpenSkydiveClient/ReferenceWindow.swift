import AppKit
import CoreImage
import OpenSkydiveCore
import ScreenCaptureKit

/// A choice lasts for one Live session. No title or application name goes on the wire.
public struct ReferenceWindow: Identifiable {
    public let id: CGWindowID
    public let name: String
    public let application: String
    let window: SCWindow
    let owner: ProcessIdentity

    public static func choices() async throws -> [ReferenceWindow] {
        let content = try await SCShareableContent.excludingDesktopWindows(true, onScreenWindowsOnly: true)
        return content.windows.compactMap { window in
            guard let app = window.owningApplication, app.processID != getpid(),
                  window.windowLayer == 0, window.isOnScreen,
                  window.frame.width >= 80, window.frame.height >= 80,
                  let identity = ProcessIdentity.of(app.processID) else { return nil }
            let title = window.title ?? ""
            let name = title.isEmpty || title == app.applicationName ? app.applicationName : "\(app.applicationName) — \(title)"
            return ReferenceWindow(id: window.windowID, name: "\(name) (#\(window.windowID))",
                                   application: app.applicationName, window: window, owner: identity)
        }.sorted { $0.name.localizedCaseInsensitiveCompare($1.name) == .orderedAscending }
    }

    /// A covered window remains on screen. A closed or minimized one must
    /// never be replaced by another window, even in the same application.
    func available() -> Bool {
        guard ProcessIdentity.of(owner.pid) == owner,
              let list = CGWindowListCopyWindowInfo(.optionIncludingWindow, id) as? [[String: Any]],
              let info = list.first else { return false }
        return info[kCGWindowNumber as String] as? CGWindowID == id
            && info[kCGWindowOwnerPID as String] as? pid_t == owner.pid
            && info[kCGWindowIsOnscreen as String] as? Bool == true
            && info[kCGWindowLayer as String] as? Int == 0
    }
}

/// Dedicated, low-rate capture. It never activates or moves the chosen window.
/// Stream lifecycle and delivery run on main. JPEG encoding stays off main.
final class ReferenceCapture: NSObject, SCStreamOutput, SCStreamDelegate {
    let source: ReferenceWindow
    private let queue = DispatchQueue(label: "openskydive.live.reference")
    private let context = CIContext(options: [.cacheIntermediates: false])
    private var stream: SCStream?
    private var watchdog: Timer?
    private var lastFrame = ProcessInfo.processInfo.systemUptime
    private var stopped = false
    /// The newest picture, re-sent while the window is unchanged. Only touched on `queue`.
    private var lastJPEG: Data?
    var onFrame: (Data) -> Void = { _ in }
    var onStop: () -> Void = {}

    init(_ source: ReferenceWindow) { self.source = source }

    @MainActor func start() async {
        guard !stopped, source.available() else { stop(); return }
        let center = NSWorkspace.shared.notificationCenter
        for name in [NSWorkspace.willSleepNotification, NSWorkspace.screensDidSleepNotification,
                     NSWorkspace.sessionDidResignActiveNotification] {
            center.addObserver(self, selector: #selector(locked), name: name, object: nil)
        }
        DistributedNotificationCenter.default().addObserver(self, selector: #selector(locked),
            name: Notification.Name("com.apple.screenIsLocked"), object: nil)
        let config = SCStreamConfiguration()
        let size = source.window.frame.size
        (config.width, config.height) = Mapping.frameSize(widthPt: size.width, heightPt: size.height, scale: 1, maxEdge: 480)
        config.minimumFrameInterval = CMTime(value: 1, timescale: 1)
        config.queueDepth = 3
        config.showsCursor = false
        config.capturesAudio = false
        config.ignoreShadowsSingleWindow = true
        let filter = SCContentFilter(desktopIndependentWindow: source.window)
        let capture = SCStream(filter: filter, configuration: config, delegate: self)
        stream = capture
        let timer = Timer(timeInterval: 1, target: self, selector: #selector(checkSource), userInfo: nil, repeats: true)
        RunLoop.main.add(timer, forMode: .common)
        watchdog = timer
        do {
            try capture.addStreamOutput(self, type: .screen, sampleHandlerQueue: queue)
            try await capture.startCapture()
            if stopped { try? await capture.stopCapture() }
        } catch { stop() }
    }

    @objc private func checkSource() {
        if !source.available() || ProcessInfo.processInfo.systemUptime - lastFrame > 5 { stop() }
    }

    @objc private func locked(_ note: Notification) {
        if Thread.isMainThread { stop() } else { DispatchQueue.main.async { [weak self] in self?.stop() } }
    }

    func stop() {
        guard !stopped else { return }
        stopped = true
        watchdog?.invalidate()
        NSWorkspace.shared.notificationCenter.removeObserver(self)
        DistributedNotificationCenter.default().removeObserver(self)
        let running = stream
        stream = nil
        onStop()
        Task { try? await running?.stopCapture() }
    }

    func stream(_ stream: SCStream, didStopWithError error: Error) {
        DispatchQueue.main.async { [weak self] in self?.stop() }
    }

    func stream(_ stream: SCStream, didOutputSampleBuffer sample: CMSampleBuffer, of type: SCStreamOutputType) {
        guard type == .screen, sample.isValid,
              let info = (CMSampleBufferGetSampleAttachmentsArray(sample, createIfNecessary: false) as? [[SCStreamFrameInfo: Any]])?.first,
              let raw = info[.status] as? Int, let status = SCFrameStatus(rawValue: raw) else { return }
        if status == .blank || status == .suspended || status == .stopped {
            DispatchQueue.main.async { [weak self] in self?.stop() }
            return
        }
        // A static window only reports idle: without this heartbeat the watchdog
        // would stop sharing it after a few seconds.
        if status == .complete, let buffer = sample.imageBuffer {
            lastJPEG = ScreenCapturer.jpeg(buffer, quality: 0.7, context: context).flatMap { $0.count <= 256 * 1024 ? $0 : nil }
        } else if status != .idle {
            return
        }
        guard let jpeg = lastJPEG else { return }
        let now = ProcessInfo.processInfo.systemUptime
        DispatchQueue.main.async { [weak self] in
            guard let self, !self.stopped, ProcessInfo.processInfo.systemUptime - now < 2 else { return }
            guard self.source.available() else { self.stop(); return }
            self.lastFrame = now
            self.onFrame(jpeg)
        }
    }
}

extension ClientSession {
    var allowsReference: Bool {
        config.captureEnabled && !config.blankFrames && config.captureMode == .screen && config.targetApp == nil
    }

    public var canShareReference: Bool {
        allowsReference && !stopped && live?.on == true && live?.reference_window == true
    }

    @MainActor public func shareReference(_ source: ReferenceWindow) {
        guard canShareReference, reference == nil else { return }
        guard source.available() else {
            overlay?.model.showError("Window unavailable. Choose it again.")
            return
        }
        let capture = ReferenceCapture(source)
        reference = capture
        capture.onFrame = { [weak self, weak capture] jpeg in
            guard let self, let capture, self.reference === capture, self.canShareReference else { return }
            self.sendReference(jpeg)
        }
        capture.onStop = { [weak self, weak capture] in
            guard let self, let capture, self.reference === capture else { return }
            self.stopReference()
            self.overlay?.model.showError("Window sharing stopped. Check the preview and try again.")
        }
        events.referenceChanged(source.application)
        Task { await capture.start() }
    }

    public func stopReference() {
        guard let capture = reference else { return }
        reference = nil  // discard callbacks queued by the old stream
        capture.stop()
        if live?.reference_window == true { sendReference(Data()) }
        events.referenceChanged(nil)
    }

    private func sendReference(_ jpeg: Data) {
        referenceSequence &+= 1
        connection.send(media: MediaFrame(kind: .liveReference, ts: clock.now(), seq: referenceSequence, payload: jpeg))
    }
}
