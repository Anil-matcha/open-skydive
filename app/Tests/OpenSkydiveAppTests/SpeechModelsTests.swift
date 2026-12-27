import Foundation
import Testing
@testable import OpenSkydiveApp
@testable import OpenSkydiveCore

@MainActor
@Suite struct SpeechModelsTests {
    @Test func drainLinesKeepsTrailingOutputWithoutNewline() {
        var buffer = Data("parakeet:v3 missing\n\nerror final line".utf8)
        #expect(SpeechModels.drainLines(&buffer) == ["parakeet:v3 missing"])
        #expect(SpeechModels.drainLines(&buffer, flush: true) == ["error final line"])
        #expect(buffer.isEmpty)
    }

    @Test func needsRuntimeClearsStaleUnavailableFlag() {
        let models = SpeechModels()
        models.available = false
        models.applyStatusLine("needs-runtime")
        #expect(models.available == true)
        #expect(models.needsRuntime == true)
        #expect(models.state("parakeet:v3") == .unavailable)
    }

    @Test func unavailableStatusMarksBrainUnavailable() {
        let models = SpeechModels()
        models.applyStatusLine("unavailable")
        #expect(models.available == false)
        #expect(models.state("parakeet:v3") == .unavailable)
    }

    @Test func modelStatusMarksAvailableAndUpdatesState() {
        let models = SpeechModels()
        models.available = false
        models.applyStatusLine("parakeet:v3 missing")
        #expect(models.available == true)
        #expect(models.state("parakeet:v3") == .missing)
    }
}
