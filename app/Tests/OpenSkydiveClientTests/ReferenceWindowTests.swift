import Foundation
import Testing
@testable import OpenSkydiveClient
@testable import OpenSkydiveCore

/// Negotiation and framing only. No window enumeration or Screen Recording in tests.
@Suite struct ReferenceWindowTests {
    private func accept(_ s: ClientSession) {
        s.handle(Envelope(type: EventType.liveState, ts: 1, data: ["on": true, "reference_window": true]))
    }

    @Test func requiresLiveAgreementAndStopsWithSession() throws {
        let s = ClientSession(config: SessionConfig())
        var sent: Envelope?
        s.connection.sentTap = { sent = $0 }
        s.startLive(provider: "fake:")
        #expect(try sent?.payload(LiveStart.self).reference_window == true)
        #expect(!s.canShareReference)
        s.handle(Envelope(type: EventType.liveState, ts: 0, data: ["on": true]))
        #expect(!s.canShareReference)  // older brain
        accept(s)
        #expect(s.canShareReference)
        #expect(s.reference == nil && s.connection.sentFrames == 0) // requires an explicit selection
        s.handle(Envelope(type: EventType.liveState, ts: 2, data: ["on": false]))
        #expect(!s.canShareReference)
        accept(s)
        s.userStop()
        #expect(!s.canShareReference)
    }

    @Test func disabledOrRestrictedCaptureNeverAllowsAWindow() throws {
        var disabled = SessionConfig(), blank = SessionConfig(), app = SessionConfig(), target = SessionConfig()
        disabled.captureEnabled = false
        blank.blankFrames = true
        app.captureMode = .app
        target.targetApp = "Fixture"
        for config in [disabled, blank, app, target] {
            let s = ClientSession(config: config)
            var sent: Envelope?
            s.connection.sentTap = { sent = $0 }
            s.startLive()
            #expect(try sent?.payload(LiveStart.self).reference_window == nil)
            accept(s)
            #expect(!s.canShareReference)
            #expect(s.connection.sentFrames == 0)
        }
    }

    @Test func referenceAndClearHaveADistinctMediaKind() throws {
        for payload in [Data([0xff, 0xd8, 0xff, 0xd9]), Data()] {
            let frame = MediaFrame(kind: .liveReference, ts: 1, seq: 10, payload: payload)
            #expect(frame.encoded().first == 4)
            #expect(try MediaFrame.decode(frame.encoded()) == frame)
        }
    }
}
