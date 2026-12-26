import OpenSkydiveClient
import SwiftUI

/// The selection and window names live only in the menu for this session.
struct ReferencePicker: View {
    @ObservedObject var state: AppState
    let session: ClientSession
    @State private var windows: [ReferenceWindow] = []
    @State private var selected: ReferenceWindow?
    @State private var loading = false
    @State private var failed = false

    var body: some View {
        VStack(alignment: .leading, spacing: 5) {
            if let app = state.referenceApp {
                HStack {
                    Label("Sharing \(app)", systemImage: "macwindow.on.rectangle").lineLimit(1)
                    Spacer()
                    Button("Stop sharing window") { session.stopReference() }.buttonStyle(LinkButton())
                }
            } else if let selected {
                Text("Share all of \(selected.name) with \(state.referenceRecipient) during Live, even when covered? This can increase model costs.")
                    .fixedSize(horizontal: false, vertical: true)
                HStack {
                    Button("Share window") {
                        session.shareReference(selected)
                        self.selected = nil
                        windows = []
                    }.buttonStyle(PrimaryButton())
                    Button("Cancel") { self.selected = nil }.buttonStyle(LinkButton())
                }
            } else if !windows.isEmpty {
                HStack {
                    Menu("Choose a window") {
                        ForEach(windows) { w in Button(w.name) { selected = w } }
                    }
                    Button("Cancel") { windows = [] }.buttonStyle(LinkButton())
                }
            } else {
                Button(loading ? "Finding windows…" : "Add a background window…") {
                    loading = true
                    Task { @MainActor in
                        windows = (try? await ReferenceWindow.choices()) ?? []
                        failed = windows.isEmpty
                        loading = false
                    }
                }.buttonStyle(LinkButton()).disabled(loading)
                if failed { Text("Open a preview window and check Screen Recording access.") }
            }
        }
        .font(T.callout).foregroundStyle(P.ink2)
    }
}
