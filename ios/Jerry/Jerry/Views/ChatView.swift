import PhotosUI
import SwiftUI

struct ChatView: View {
    @Environment(AppModel.self) private var model
    @Binding var showSettings: Bool
    @State private var draft = ""
    @State private var mode: ChatMode = .record
    @State private var photo: PhotosPickerItem?
    @State private var scanning = false
    @FocusState private var focused: Bool

    var body: some View {
        VStack(spacing: 0) {
            OfflineBanner()
            ScrollViewReader { proxy in
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 12) {
                        if model.chat.isEmpty { EmptyChatHint() }
                        ForEach(model.chat) { entry in
                            ChatRow(entry: entry).id(entry.id)
                        }
                        if model.isSending {
                            HStack { ProgressView(); Text("Jerry is thinking… this can take up to a minute.").font(.footnote).foregroundStyle(.secondary) }
                                .id("busy")
                        }
                    }
                    .padding()
                }
                .scrollDismissesKeyboard(.interactively)
                .onChange(of: model.chat.count) { _, _ in
                    withAnimation { proxy.scrollTo(model.chat.last?.id, anchor: .bottom) }
                }
            }
            Divider()
            composer
        }
        .navigationTitle("Jerry")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar { SettingsButton(showSettings: $showSettings) }
        .onChange(of: photo) { _, item in
            guard let item else { return }
            Task { await scan(item) }
        }
    }

    private var composer: some View {
        VStack(spacing: 8) {
            Picker("Mode", selection: $mode) {
                ForEach(ChatMode.allCases) { Text($0.rawValue).tag($0) }
            }
            .pickerStyle(.segmented)
            HStack(alignment: .bottom, spacing: 8) {
                if mode == .record {
                    PhotosPicker(selection: $photo, matching: .images) {
                        Image(systemName: scanning ? "hourglass" : "doc.text.viewfinder").font(.title3)
                    }
                    .disabled(scanning)
                    .accessibilityLabel("Scan a receipt photo")
                }
                TextField(mode == .record ? "Paste a receipt or type a note" : "Ask about your records",
                          text: $draft, axis: .vertical)
                    .lineLimit(1...6)
                    .textFieldStyle(.roundedBorder)
                    .focused($focused)
                Button {
                    let text = draft
                    draft = ""
                    focused = false
                    Task { await model.send(text, mode: mode) }
                } label: {
                    Image(systemName: "arrow.up.circle.fill").font(.system(size: 32))
                }
                .disabled(draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || model.isSending)
                .accessibilityLabel("Send")
            }
        }
        .padding()
        .background(.bar)
    }

    private func scan(_ item: PhotosPickerItem) async {
        scanning = true
        defer { scanning = false; photo = nil }
        guard let data = try? await item.loadTransferable(type: Data.self),
              let image = UIImage(data: data),
              let text = try? await ReceiptScanner.recognizeText(in: image) else { return }
        draft = text
    }
}

private struct EmptyChatHint: View {
    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Record a purchase").font(.headline)
            Text("Paste a receipt or order email, or type a note such as \"oil change yesterday at Jiffy Lube $89\". The camera button reads a receipt photo on this phone and puts only the text in the box for you to check.")
            Text("Ask about your records").font(.headline).padding(.top, 4)
            Text("Switch to Ask: \"when was my oil change\", \"when does the headphone warranty end\".")
        }
        .font(.subheadline)
        .foregroundStyle(.secondary)
        .padding(.vertical)
    }
}

private struct ChatRow: View {
    let entry: ChatEntry

    var body: some View {
        switch entry.kind {
        case .user(let text, let mode):
            HStack {
                Spacer(minLength: 40)
                VStack(alignment: .trailing, spacing: 2) {
                    Text(text).padding(10).background(.tint, in: RoundedRectangle(cornerRadius: 14)).foregroundStyle(.white)
                    Text(mode.rawValue).font(.caption2).foregroundStyle(.secondary)
                }
            }
        case .assistant(let text):
            Bubble(text: text, tint: Color(.secondarySystemBackground))
        case .notice(let text):
            Label(text, systemImage: "hand.raised").font(.subheadline).padding(10)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(.yellow.opacity(0.2), in: RoundedRectangle(cornerRadius: 12))
        case .failure(let text):
            Label(text, systemImage: "exclamationmark.triangle").font(.subheadline).padding(10)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(.red.opacity(0.12), in: RoundedRectangle(cornerRadius: 12))
        case .fact(let fact, let proposals, let questionCount):
            VStack(alignment: .leading, spacing: 8) {
                FactCard(fact: fact, title: "Saved")
                if questionCount > 0 {
                    Label("\(questionCount) question\(questionCount == 1 ? "" : "s") waiting in Inbox", systemImage: "tray")
                        .font(.footnote).foregroundStyle(.secondary)
                }
                ForEach(proposals) { ProposalCard(proposal: $0) }
            }
        }
    }
}

private struct Bubble: View {
    let text: String
    let tint: Color
    var body: some View {
        HStack {
            Text(text).textSelection(.enabled).padding(10).background(tint, in: RoundedRectangle(cornerRadius: 14))
            Spacer(minLength: 40)
        }
    }
}
