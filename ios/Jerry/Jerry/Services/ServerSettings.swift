import Foundation

/// Where the Mac service lives. Only the URL is kept in UserDefaults; the token is in the Keychain.
struct ServerSettings {
    static let baseURLKey = "jerry.baseURL"
    /// Dev's Mac over `tailscale serve`. Reachable only from devices on his tailnet; contains no secret.
    static let defaultBaseURL = "https://macbook-3.tail6ed71f.ts.net"

    let defaults: UserDefaults

    init(defaults: UserDefaults = .standard) { self.defaults = defaults }

    var baseURLString: String {
        get { defaults.string(forKey: Self.baseURLKey) ?? Self.defaultBaseURL }
        nonmutating set { defaults.set(newValue.trimmingCharacters(in: .whitespacesAndNewlines), forKey: Self.baseURLKey) }
    }

    var baseURL: URL? { try? Self.validate(baseURLString) }

    enum ValidationError: Error, Equatable, LocalizedError {
        case empty, notHTTPS, malformed

        var errorDescription: String? {
            switch self {
            case .empty: return "Enter the Mac's address."
            case .notHTTPS: return "Use the https:// address from tailscale serve (plain http works only for localhost)."
            case .malformed: return "That is not a valid address."
            }
        }
    }

    /// HTTPS is required, except plain HTTP to loopback for testing on a simulator.
    static func validate(_ raw: String) throws -> URL {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { throw ValidationError.empty }
        guard let url = URL(string: trimmed), let host = url.host(), !host.isEmpty,
              url.user == nil, url.query == nil, url.fragment == nil else { throw ValidationError.malformed }
        switch url.scheme?.lowercased() {
        case "https": return url
        case "http" where ["localhost", "127.0.0.1", "::1"].contains(host): return url
        default: throw ValidationError.notHTTPS
        }
    }
}
