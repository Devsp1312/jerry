import SwiftUI

struct SearchView: View {
    @Environment(AppModel.self) private var model
    @Binding var showSettings: Bool
    @State private var query = ""
    @State private var results: [FactSummary] = []
    @State private var showedOffline = false
    @State private var error: String?
    @State private var loading = false

    var body: some View {
        VStack(spacing: 0) {
            OfflineBanner()
            List {
                if let error { Label(error, systemImage: "exclamationmark.triangle").foregroundStyle(.red).font(.subheadline) }
                if results.isEmpty && !loading {
                    Text(query.isEmpty ? "No facts yet. Record a purchase in Chat." : "No matches.")
                        .foregroundStyle(.secondary)
                }
                ForEach(results) { fact in
                    FactCard(fact: fact)
                        .listRowInsets(.init(top: 6, leading: 12, bottom: 6, trailing: 12))
                        .listRowSeparator(.hidden)
                }
            }
            .listStyle(.plain)
            .refreshable {
                await model.syncCache()
                await run()
            }
        }
        .navigationTitle("Search")
        .searchable(text: $query, prompt: "Merchant, item, brand, order #")
        .toolbar { SettingsButton(showSettings: $showSettings) }
        .task(id: query) {
            try? await Task.sleep(for: .milliseconds(300))
            if !Task.isCancelled { await run() }
        }
        .onChange(of: model.isOffline) { _, _ in Task { await run() } }
    }

    private func run() async {
        loading = true
        defer { loading = false }
        let outcome = await model.search(query)
        results = outcome.results
        showedOffline = outcome.offline
        error = outcome.error
    }
}
