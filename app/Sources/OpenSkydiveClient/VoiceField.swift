import AppKit
import Carbon
import OpenSkydiveCore

/// The AX element stays on the Mac. Only eligibility and optional click age leave the Mac.
struct VoiceField {
    var bounds: CGRect?
    let stillFocused: () -> Bool
    let replaceSelection: (String) -> Bool

    static func focus(privateMode: Bool, bound: ProcessIdentity?) -> VoiceField? {
        guard AXPermission.trusted, !IsSecureEventInputEnabled(),
              let pid = Apps.frontmost?.processIdentifier, pid != getpid(),
              let owner = ProcessIdentity.of(pid), !privateMode || owner == bound else { return nil }

        func focused() -> AXNode? {
            guard !IsSecureEventInputEnabled(), Apps.frontmost?.processIdentifier == pid,
                  ProcessIdentity.of(pid) == owner else { return nil }
            let app = AXNode.application(pid: pid)
            AXUIElementSetMessagingTimeout(app.element, 0.1)
            guard let node = app.focused, node.pid == pid else { return nil }
            AXUIElementSetMessagingTimeout(node.element, 0.1)
            return node
        }

        return bind(focused)
    }

    static func bind(_ focused: @escaping () -> AXNode?) -> VoiceField? {
        guard let node = focused(), editable(node),
              let range = selection(node.attr(kAXSelectedTextRangeAttribute)) else { return nil }
        return VoiceField(bounds: node.frame, stillFocused: {
            guard let current = focused(), CFEqual(current.element, node.element) else { return false }
            return editable(current) && selection(current.attr(kAXSelectedTextRangeAttribute)) == range
        }, replaceSelection: { text in
            node.set(kAXSelectedTextAttribute, text as CFString)
        })
    }

    // An editor can move the caret without a physical click or key event.
    // Keep only offsets locally, never the selected text.
    static func selection(_ raw: CFTypeRef?) -> NSRange? {
        guard let raw, CFGetTypeID(raw) == AXValueGetTypeID() else { return nil }
        var range = CFRange()
        guard AXValueGetValue(raw as! AXValue, .cfRange, &range),
              range.location >= 0, range.length >= 0 else { return nil }
        return NSRange(location: range.location, length: range.length)
    }

    private static func editable(_ node: AXNode) -> Bool {
        // Never read the value, selected text, or clipboard. A failed AX
        // query must not turn an unknown subrole into an ordinary field.
        var subrole: CFTypeRef?
        let status = AXUIElementCopyAttributeValue(node.element, kAXSubroleAttribute as CFString, &subrole)
        guard status == .success || status == .noValue || status == .attributeUnsupported else { return false }
        let role = node.role
        guard AXNode.textRoles.contains(role),
              !AXSearch.isSecure(role: role, subrole: subrole as? String ?? "") else { return false }
        var enabled: CFTypeRef?
        let result = AXUIElementCopyAttributeValue(node.element, kAXEnabledAttribute as CFString, &enabled)
        return permitsInsertion(role: role, status: result, enabled: enabled as? Bool,
                                writable: node.isSettable(kAXSelectedTextAttribute))
    }

    static func permitsInsertion(role: String, status: AXError, enabled: Bool?, writable: Bool) -> Bool {
        // AppKit NSTextView exposes writable AXSelectedText but no AXEnabled.
        // A timeout or an explicit disabled state still rejects the write.
        guard writable else { return false }
        if status == .attributeUnsupported { return role == kAXTextAreaRole }
        return status == .success && enabled == true
    }
}

extension Executor {
    /// A routed dictation cannot fall back to keys, an earlier click target,
    /// the entire field value, or anything other than the original selection.
    func dictate(_ command: Command, in field: VoiceField, cancelled: () -> Bool) -> ExecOutcome {
        guard case .type(let text) = command, mode != .guide, held.isEmpty,
              field.stillFocused(), !cancelled() else {
            return ExecOutcome(ok: false, error: "stale_target", via: "none")
        }
        if mode == .dryRun { return ExecOutcome(ok: true, via: "dry-run", postedAt: clock.now()) }
        guard field.replaceSelection(text) else {
            return ExecOutcome(ok: false, error: "dictation_failed", via: "none")
        }
        return ExecOutcome(ok: true, via: "ax-insert", postedAt: clock.now())
    }
}

/// A query never outlives a user edit, another utterance or this Live session.
final class WritingFocus {
    var probe = VoiceField.focus
    private var click: (point: CGPoint, at: Double)?
    private var id: String?
    private var started = 0.0
    private var field: VoiceField?
    // The input queue may still be rechecking AX when a click or a new
    // utterance arrives on main. Invalidate even an already dequeued draft.
    private let lock = NSLock()
    private var current: String?

    func reset() {
        lock.withLock { current = nil }
        id = nil
        field = nil
        click = nil
    }

    func edited(_ point: CGPoint?, at time: Double) {
        reset()
        if let point { click = (point, time) }
    }

    func begin(_ query: String, at time: Double) {
        lock.withLock { current = query }
        id = query
        started = time
        field = nil
    }

    func result(_ query: String, _ target: VoiceField?, at time: Double) -> AXResult {
        var reply = AXResult(queryID: query, app: nil, elements: [])
        reply.editable = false
        guard id == query, time - started <= 2, let target else { return reply }
        field = target
        reply.editable = true
        if let click, target.bounds?.contains(click.point) == true {
            reply.clicked_ago_s = max(0, Int(time - click.at))
        }
        return reply
    }

    func take(_ query: String, at time: Double) -> VoiceField? {
        guard id == query else { return nil }
        defer { id = nil; field = nil }
        guard time - started <= 60, let field else { return nil }
        return VoiceField(bounds: field.bounds, stillFocused: { [weak self] in
            guard let self, field.stillFocused() else { return false }
            return self.lock.withLock { self.current == query }
        }, replaceSelection: field.replaceSelection)
    }
}

extension ClientSession {
    /// A writing query must never fall through to regular UI element enumeration.
    func answerWriting(_ query: AXQuery) {
        guard !stopped, live != nil, capabilities.contains("live.writing") else { return }
        let id = query.query_id
        let restricted = config.captureMode == .app || config.targetApp != nil
        let bound = capturer?.bound
        let probe = writing.probe
        writing.begin(id, at: clock.now())
        axWork.async { [weak self] in
            let field = probe(restricted, bound)
            DispatchQueue.main.async {
                guard let self, !self.stopped, self.live != nil else { return }
                self.send(EventType.axResult, self.writing.result(id, field, at: self.clock.now()))
            }
        }
    }
}
