import Foundation

/// Where the app finds the service and the bearer token. The token is never compiled in:
/// it comes from the service's own `jerry.env` (the same file launchd reads) or the Keychain.
enum MacConfig {
    static let defaultBaseURL = "http://127.0.0.1:8787"
    static let baseURLKey = "jerry.mac.baseURL"
    static let keychainService = "com.devpatel.jerry.mac"

    static var envFileURL: URL {
        if let override = ProcessInfo.processInfo.environment["JERRY_ENV_FILE"], !override.isEmpty {
            return URL(fileURLWithPath: override)
        }
        return FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Application Support/Jerry/jerry.env")
    }

    static func parseToken(fromEnvFile contents: String) -> String? {
        for rawLine in contents.split(whereSeparator: \.isNewline) {
            var line = rawLine.trimmingCharacters(in: .whitespaces)
            if line.hasPrefix("#") { continue }
            if line.hasPrefix("export ") { line = String(line.dropFirst(7)) }
            guard let eq = line.firstIndex(of: "="),
                  line[..<eq].trimmingCharacters(in: .whitespaces) == "JERRY_API_TOKEN" else { continue }
            var value = line[line.index(after: eq)...].trimmingCharacters(in: .whitespaces)
            if value.count >= 2, let first = value.first, first == "\"" || first == "'", value.last == first {
                value = String(value.dropFirst().dropLast())
            }
            return value.isEmpty ? nil : value
        }
        return nil
    }

    enum TokenSource: String { case envFile = "jerry.env", keychain = "Keychain" }

    static func loadToken(
        envFile: URL = MacConfig.envFileURL,
        keychain: TokenStore = KeychainTokenStore(service: MacConfig.keychainService, account: "api-token")
    ) -> (token: String, source: TokenSource)? {
        if let contents = try? String(contentsOf: envFile, encoding: .utf8),
           let token = parseToken(fromEnvFile: contents) {
            return (token, .envFile)
        }
        if let token = keychain.readToken(), !token.isEmpty { return (token, .keychain) }
        return nil
    }

    static var baseURL: URL {
        let raw = UserDefaults.standard.string(forKey: baseURLKey) ?? defaultBaseURL
        return URL(string: raw.trimmingCharacters(in: .whitespacesAndNewlines)) ?? URL(string: defaultBaseURL)!
    }
}
