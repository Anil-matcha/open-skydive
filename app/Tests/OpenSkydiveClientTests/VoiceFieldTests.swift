import ApplicationServices
import Foundation
import Testing
@testable import OpenSkydiveClient
@testable import OpenSkydiveCore

/// Field checks are closures so no test needs Accessibility, a microphone or a real target.
@Suite struct VoiceFieldTests {
    private func session() -> ClientSession {
        var config = SessionConfig()
        config.liveWriting = true
        let s = ClientSession(config: config)
        s.handle(Envelope(type: EventType.liveState, ts: 0, data: ["on": true]))
        return s
    }

    @Test func textViewsCanLackEnabledButMustSupportWritingTheSelection() {
        let allowed = VoiceField.permitsInsertion
        #expect(allowed("AXTextArea", .attributeUnsupported, nil, true))
        #expect(!allowed("AXTextArea", .attributeUnsupported, nil, false))
        #expect(!allowed("AXTextArea", .cannotComplete, nil, true))
        #expect(!allowed("AXTextArea", .success, false, true))
        #expect(!allowed("AXTextField", .attributeUnsupported, nil, true))
        #expect(allowed("AXTextField", .success, true, true))
    }

    @Test func caretAndSelectionOffsetsMustMatchAndBeAvailable() {
        func range(_ start: Int, _ count: Int) -> NSRange? {
            var value = CFRange(location: start, length: count)
            return VoiceField.selection(AXValueCreate(.cfRange, &value))
        }
        #expect(range(3, 0) == NSRange(location: 3, length: 0))
        #expect(range(3, 3) != range(3, 0))
        #expect(range(3, 3) != range(4, 3))
        #expect(range(-1, 0) == nil)
        #expect(VoiceField.selection(nil) == nil)
        #expect(VoiceField.selection("unknown" as CFString) == nil)
    }

    @Test func optInAndClickAloneCannotWrite() {
        #expect(!ClientSession(config: SessionConfig()).capabilities.contains("live.writing"))
        var guide = SessionConfig()
        guide.mode = .guide
        guide.liveWriting = true
        #expect(!ClientSession(config: guide).capabilities.contains("live.writing"))
        let s = session()
        #expect(s.capabilities.contains("live.writing"))
        let focus = s.writing
        focus.edited(.zero, at: 0)
        #expect(focus.take("one", at: 0) == nil)
        focus.begin("one", at: 0)
        let result = focus.result("one", nil, at: 1)
        #expect(result.editable == false && result.elements.isEmpty && result.app == nil)
        #expect(result.clicked_ago_s == nil)
        #expect(focus.take("one", at: 1) == nil)
    }

    @Test func realClickConveysOnlyAgeAndOnlyInsideTheField() {
        let focus = WritingFocus()
        let tap = UserInputTap(clock: SessionClock())
        tap.onEdit = { focus.edited($0, at: 2) }
        let field = VoiceField(bounds: CGRect(x: 0, y: 0, width: 100, height: 100),
                               stillFocused: { true }, replaceSelection: { _ in false })
        for (tag, x, age) in [(OpenSkydive.eventTag, 25.0, nil), (0, 200, nil), (0, 25, 1)] {
            tap.handle(ObservedInput(kind: .mouseDown, userData: tag, time: 2, x: x, y: 3))
            focus.begin("id", at: 3)
            let answer = focus.result("id", field, at: 3)
            #expect(answer.editable == true && answer.clicked_ago_s == age)
            #expect(answer.elements.isEmpty && answer.app == nil)
            tap.handle(ObservedInput(kind: .keyDown, keyCode: 48, userData: 0, time: 4))
            #expect(focus.take("id", at: 4) == nil)
        }
    }

    @Test func lateProbesChangedFieldsAndEscapeCannotRedirectADraft() {
        let s = session()
        let focus = s.writing
        let field = VoiceField(stillFocused: { true }, replaceSelection: { _ in false })
        focus.begin("one", at: 0)
        focus.edited(.zero, at: 0.1)
        #expect(focus.result("one", field, at: 0.2).editable == false)
        focus.begin("two", at: 0)
        #expect(focus.result("two", field, at: 3).editable == false)
        focus.begin("three", at: 3)
        #expect(focus.result("three", field, at: 3).editable == true)
        #expect(focus.take("two", at: 3) == nil)
        #expect(focus.take("three", at: 64) == nil)
        focus.begin("four", at: 64)
        #expect(focus.result("four", field, at: 64).editable == true)
        s.userStop()
        #expect(focus.take("four", at: 64) == nil)
    }

    @Test func editWhileWaitingOnTheInputQueueCancelsEvenInTheSameField() throws {
        let focus = WritingFocus()
        let field = VoiceField(stillFocused: { true }, replaceSelection: { _ in false })
        focus.begin("one", at: 1)
        _ = focus.result("one", field, at: 1)
        let pending = try #require(focus.take("one", at: 2))
        #expect(pending.stillFocused())
        focus.edited(.zero, at: 2)
        #expect(!pending.stillFocused())
    }

    @MainActor @Test func privateQueryUsesBoundProcessOnlyAndNeverEnumeratesFields() async throws {
        var cfg = SessionConfig()
        cfg.captureMode = .app
        cfg.targetApp = "Test"
        cfg.liveWriting = true
        let s = ClientSession(config: cfg)
        s.handle(Envelope(type: EventType.liveState, ts: 0, data: ["on": true]))
        s.writing.probe = { restricted, bound in
            #expect(restricted && bound == nil)
            return nil
        }
        var reply: Envelope?
        s.connection.sentTap = { reply = $0 }
        s.handle(Envelope(type: EventType.axQuery, ts: 0, data: ["query_id": "w1", "writing": true]))
        for _ in 0..<100 where reply == nil { try await Task.sleep(for: .milliseconds(10)) }
        let result = try #require(try reply?.payload(AXResult.self))
        #expect(result.query_id == "w1" && result.editable == false && result.elements.isEmpty)
    }

    @MainActor @Test func routedCommandWritesJustOnceToTheBoundSelection() async throws {
        let s = session()
        var writes: [String] = []
        let field = VoiceField(stillFocused: { true }, replaceSelection: { writes.append($0); return true })
        s.writing.begin("id", at: s.clock.now())
        #expect(s.writing.result("id", field, at: s.clock.now()).editable == true)
        var cmd = WireCommand(cmdID: "a", line: "type \"明天见\"", mode: "background")
        cmd.field_id = "id"
        var outcomes: [Bool] = []
        s.events.commandDone = { _, out in outcomes.append(out.ok) }
        s.queue = [cmd, cmd]
        s.pump()
        for _ in 0..<100 where s.busy { try await Task.sleep(for: .milliseconds(10)) }
        #expect(outcomes == [true, false])
        #expect(writes == ["明天见"])
        #expect(s.executor.postedCount == 0)
    }

    @Test func noKeystrokeFallbackOrWriteOnCancellationFocusChangeOrNonActingModes() {
        let recorder = RecordingPoster()
        var writes = 0
        var focused = true
        let field = VoiceField(stillFocused: { focused }, replaceSelection: { _ in writes += 1; return false })
        let command = Command.type(text: "Test")
        for mode in [InputMode.dryRun, .guide, .drive, .background] {
            let executor = Executor(mode: mode, poster: recorder)
            focused = false
            #expect(!executor.dictate(command, in: field, cancelled: { false }).ok)
            focused = true
            #expect(!executor.dictate(command, in: field, cancelled: { true }).ok)
            #expect(!executor.dictate(.wait(ms: 1), in: field, cancelled: { false }).ok)
            let result = executor.dictate(command, in: field, cancelled: { false })
            #expect(result.ok == (mode == .dryRun))
        }
        #expect(writes == 2) // Only the two acting modes attempted the bound AX write.
        #expect(recorder.log.isEmpty)
    }
}
