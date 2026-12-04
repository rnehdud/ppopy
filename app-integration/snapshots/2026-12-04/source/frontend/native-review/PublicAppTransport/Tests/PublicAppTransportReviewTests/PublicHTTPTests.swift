import Foundation
import XCTest
@testable import PublicAppTransportReview

private final class Box<T>: @unchecked Sendable {
    private let lock = NSLock(); private var stored: T
    init(_ value: T) { stored = value }
    func get() -> T { lock.lock(); defer { lock.unlock() }; return stored }
    func set(_ value: T) { lock.lock(); stored = value; lock.unlock() }
}
private final class NoNetworkProtocol: URLProtocol {
    static let handler = Box<((NoNetworkProtocol) -> Void)?>(nil)
    static let requests = Box<[URLRequest]>([])
    static let bodies = Box<[Data]>([])
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        Self.requests.set(Self.requests.get() + [request])
        var body = request.httpBody ?? Data()
        if request.httpBody == nil, let stream = request.httpBodyStream {
            stream.open(); defer { stream.close() }; var buffer = [UInt8](repeating: 0, count: 4096)
            while true { let n = stream.read(&buffer, maxLength: buffer.count); if n <= 0 { break }; body.append(contentsOf: buffer.prefix(n)) }
        }
        Self.bodies.set(Self.bodies.get() + [body])
        guard let h = Self.handler.get() else { client?.urlProtocol(self, didFailWithError: URLError(.cancelled)); return }; h(self)
    }
    override func stopLoading() {}
    func emit(status: Int = 200, headers extra: [String: String] = [:], chunks: [Data] = [Data("{}".utf8)], finish: Bool = true) {
        let headers = ["Content-Type": "application/json", "Cache-Control": "no-store"].merging(extra) { _, v in v }
        client?.urlProtocol(self, didReceive: HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: "HTTP/1.1", headerFields: headers)!, cacheStoragePolicy: .notAllowed)
        for chunk in chunks { client?.urlProtocol(self, didLoad: chunk) }
        if finish { client?.urlProtocolDidFinishLoading(self) }
    }
}
final class PublicHTTPTests: XCTestCase {
    let origin = "https://abcdefghij.execute-api.ap-northeast-2.amazonaws.com"
    override func setUp() { NoNetworkProtocol.requests.set([]); NoNetworkProtocol.bodies.set([]); NoNetworkProtocol.handler.set { $0.emit() } }
    func review() throws -> [String: Any] {
        guard let path = ProcessInfo.processInfo.environment["POPPY_PUBLIC_NATIVE_REVIEW_FIXTURE"] else { throw PublicHTTPError.binding }
        return try JSONSerialization.jsonObject(with: Data(contentsOf: URL(fileURLWithPath: path))) as! [String: Any]
    }
    func testWeeklyPortfolioAcceptIsRestrictedToPortfolioOnly() throws {
        let binding = try PublicHTTPBinding(review: JSONSerialization.data(withJSONObject: review()))
        let headers = ["Authorization": "Bearer " + String(repeating: "a", count: 43), "Accept": "application/json; portfolio=1.3.0"]
        let get = PublicHTTPRequest(url: origin + "/api/v1/app/portfolio", method: "GET", headers: headers, body: nil, timeoutMilliseconds: 1000, maximumResponseBytes: 65536)
        XCTAssertNoThrow(try get.checked(binding))
        let wrong = PublicHTTPRequest(url: origin + "/api/v1/app/auth/session", method: "GET", headers: headers, body: nil, timeoutMilliseconds: 1000, maximumResponseBytes: 65536)
        XCTAssertThrowsError(try wrong.checked(binding))
    }
    func testCandidateRequiresCompleteBoundedPairAndSignedVersion() throws {
        let original = try review()
        var candidate = original
        var identity = original["binding"] as! [String: Any]
        let originalRoutes = original["routes"] as! [[String: Any]]
        let extra: [[String: Any]] = [("read", 2048), ("intake", 65536)].map { name, maximum in
            ["method":"POST","path":"/api/v1/app/kb/"+name,"maximum_request_bytes":maximum,"maximum_response_bytes":262144]
        }
        func parse(_ x: [String: Any]) throws -> PublicHTTPBinding {
            try PublicHTTPBinding(review: JSONSerialization.data(withJSONObject:x))
        }
        candidate["routes"] = originalRoutes + extra
        XCTAssertThrowsError(try parse(candidate))
        identity["route_contract_version"] = "poppy-kb-member-v1"
        candidate["binding"] = identity
        let binding = try parse(candidate)
        XCTAssertEqual(binding.wire.routes.count, 28)
        let headers = ["Authorization":"Bearer "+String(repeating:"a",count:43),
                       "Content-Type":"application/json","Accept":"application/json; active=pending-saves"]
        func overviewRequest(_ channel: String) -> PublicHTTPRequest {
            PublicHTTPRequest(url:origin+"/api/v1/app/kb/"+channel,method:"POST",headers:headers,
                              body:"{}",timeoutMilliseconds:1000,maximumResponseBytes:262144)
        }
        XCTAssertNoThrow(try overviewRequest("read").checked(binding))
        XCTAssertThrowsError(try overviewRequest("intake").checked(binding))
        candidate["routes"] = originalRoutes + [extra[0],extra[0]]
        XCTAssertThrowsError(try parse(candidate))
        var altered = extra
        altered[0]["maximum_request_bytes"] = 65536
        candidate["routes"] = originalRoutes + altered
        XCTAssertThrowsError(try parse(candidate))
    }
    func testMirrorRequiresCompleteMemberOnlyBoundedRoutes() throws {
        var candidate = try review()
        var identity = candidate["binding"] as! [String:Any]
        identity["route_contract_version"] = "poppy-kb-member-v1"
        candidate["binding"] = identity
        var routes = candidate["routes"] as! [[String:Any]]
        routes += [("read",2048),("intake",65536)].map { name,maximum in
            ["method":"POST","path":"/api/v1/app/kb/"+name,"maximum_request_bytes":maximum,"maximum_response_bytes":262144]
        }
        let members: [[String:Any]] = [("POST","approval"),("GET","devices"),("POST","revoke")].map { method,path in
            ["method":method,"path":"/api/v1/app/mirror/"+path,"maximum_request_bytes":2048,"maximum_response_bytes":65536]
        }
        func parse(_ extra:[[String:Any]]) throws -> PublicHTTPBinding {
            var value=candidate;value["routes"]=routes+extra
            return try PublicHTTPBinding(review:JSONSerialization.data(withJSONObject:value))
        }
        let binding=try parse(members)
        XCTAssertEqual(binding.wire.routes.count,31)
        for (method,path) in [("POST","approval"),("GET","devices"),("POST","revoke")] {
            var headers=["Authorization":"Bearer "+String(repeating:"a",count:43)]
            if method=="POST" { headers["Content-Type"]="application/json" }
            let request=PublicHTTPRequest(url:origin+"/api/v1/app/mirror/"+path,method:method,headers:headers,
                body:method=="POST" ? "{}" : nil,timeoutMilliseconds:1000,maximumResponseBytes:65536)
            XCTAssertNoThrow(try request.checked(binding))
        }
        XCTAssertThrowsError(try parse(Array(members.prefix(2))))
        for forbidden in ["authorization","token","read","session"] {
            var extra=members;extra[0]["path"]="/api/v1/app/mirror/"+forbidden
            XCTAssertThrowsError(try parse(extra))
        }
        var larger=members;larger[0]["maximum_request_bytes"]=65536
        XCTAssertThrowsError(try parse(larger))
    }
    func testPhotoLimitIsRestrictedToTheSignedDiscoveryRoute() throws {
        var candidate = try review()
        var identity = candidate["binding"] as! [String:Any]
        identity["route_contract_version"] = "poppy-kb-member-v1"
        candidate["binding"] = identity
        var routes = candidate["routes"] as! [[String:Any]]
        routes += [("read",2048),("intake",65536)].map { name,maximum in
            ["method":"POST","path":"/api/v1/app/kb/"+name,"maximum_request_bytes":maximum,"maximum_response_bytes":262144]
        }
        routes.append(["method":"POST","path":"/api/v1/app/products/discover","maximum_request_bytes":2800000,"maximum_response_bytes":65536])
        candidate["routes"] = routes
        func parse() throws -> PublicHTTPBinding { try PublicHTTPBinding(review:JSONSerialization.data(withJSONObject:candidate)) }
        let b = try parse()
        XCTAssertEqual(b.wire.routes.count,29)
        let imageBody = "{\"image_base64\":\""+String(repeating:"a",count:2000000)+"\"}"
        XCTAssertNoThrow(try PublicHTTPRequest(url:origin+"/api/v1/app/products/discover",method:"POST",headers:["Authorization":"Bearer "+String(repeating:"a",count:43),"Content-Type":"application/json"],body:imageBody,timeoutMilliseconds:1000,maximumResponseBytes:65536).checked(b))
        routes[0]["maximum_request_bytes"] = 2800000
        candidate["routes"] = routes
        XCTAssertThrowsError(try parse())
        routes[0]["maximum_request_bytes"] = 16384
        routes[routes.count-1]["maximum_request_bytes"] = 2800001
        candidate["routes"] = routes
        XCTAssertThrowsError(try parse())
    }
    func binding(_ edit: (inout [String: Any]) -> Void = { _ in }) throws -> PublicHTTPBinding {
        var r = try review(); edit(&r); return try PublicHTTPBinding(review: JSONSerialization.data(withJSONObject: r))
    }
    func request(path: String = "/api/v1/app/auth/session", method: String = "GET", body: String? = nil, timeout: Int = 1000, maximum: Int = 65536) -> PublicHTTPRequest {
        var headers = ["Authorization": "Bearer " + String(repeating: "t", count: 43)]
        if path.hasSuffix("protection-session") { headers = [:] }; if body != nil { headers["Content-Type"] = "application/json" }
        return PublicHTTPRequest(url: origin + path, method: method, headers: headers, body: body, timeoutMilliseconds: timeout, maximumResponseBytes: maximum)
    }
    func execute(_ request: PublicHTTPRequest, file: StaticString = #filePath, line: UInt = #line) throws -> Result<PublicHTTPResponse, PublicHTTPError> {
        let c = PublicNativeHTTPClient(binding: try binding(), testingProtocols: [NoNetworkProtocol.self])
        let result = Box<Result<PublicHTTPResponse, PublicHTTPError>?>(nil), done = expectation(description: "native task invalidated")
        done.assertForOverFulfill = true
        try c.send(request) { result.set($0); done.fulfill() }; wait(for: [done], timeout: 3)
        guard let r = result.get() else { XCTFail("no terminal result", file: file, line: line); return .failure(.network) }; return r
    }
    func assertFailure(_ r: Result<PublicHTTPResponse, PublicHTTPError>, file: StaticString = #filePath, line: UInt = #line) {
        if case .success = r { XCTFail("unexpected native acceptance", file: file, line: line) }
    }
    func testCompilerReviewContainsExactAll26PublicRoutesAndNativeBounds() throws {
        let b = try binding(); XCTAssertEqual(Set(b.wire.routes.map { $0.method + " " + $0.path }), PublicHTTPBinding.routePairs)
        for route in b.wire.routes {
            let r = request(path: route.path, method: route.method, body: ["POST", "PUT"].contains(route.method) ? "{\"original\":true}" : nil, maximum: route.maximum_response_bytes)
            if case .success(let result) = try execute(r) { XCTAssertEqual(result.body, "{}") } else { XCTFail("route not transported") }
        }
        XCTAssertEqual(NoNetworkProtocol.requests.get().count, 26)
    }
    func testEphemeralConfigurationHasNoCookieCacheCredentialOrConnectivityWait() {
        let c = PublicHTTPExchange.configuration(timeout: 1)
        XCTAssertNil(c.urlCache); XCTAssertNil(c.httpCookieStorage); XCTAssertNil(c.urlCredentialStorage)
        XCTAssertFalse(c.httpShouldSetCookies); XCTAssertEqual(c.httpCookieAcceptPolicy, .never); XCTAssertFalse(c.waitsForConnectivity)
        XCTAssertEqual(c.requestCachePolicy, .reloadIgnoringLocalAndRemoteCacheData); XCTAssertEqual(c.timeoutIntervalForResource, 1)
        XCTAssertEqual(c.tlsMinimumSupportedProtocolVersion, .TLSv12)
    }
    func testOriginalPostBytesAndNativeCookieFlagArePreserved() throws {
        let body = "{ \"original\": \"한글\" }"
        if case .success = try execute(request(path: "/api/v1/app/portfolio", method: "PUT", body: body)) {} else { XCTFail() }
        let r = try XCTUnwrap(NoNetworkProtocol.requests.get().first)
        XCTAssertEqual(NoNetworkProtocol.bodies.get().first, Data(body.utf8)); XCTAssertFalse(r.httpShouldHandleCookies)
        XCTAssertNil(r.value(forHTTPHeaderField: "Cookie")); XCTAssertEqual(r.value(forHTTPHeaderField: "Accept-Encoding"), "identity")
    }
    func testWrongOriginPathMethodHeadersAndBodyFailBeforeAnyTask() throws {
        let b = try binding()
        for path in ["/api/v1/app/loop/test-state", "/api/v1/app/auth/naver", "/api/v1/app/auth/session?x=1", "/a/../api/v1/app/auth/session"] {
            XCTAssertThrowsError(try request(path: path).checked(b))
        }
        XCTAssertThrowsError(try request(method: "DELETE", body: "{}").checked(b))
        XCTAssertThrowsError(try request(path: "/api/v1/app/portfolio", method: "PUT", body: "[]").checked(b))
        XCTAssertThrowsError(try request(path: "/api/v1/app/portfolio", method: "PUT", body: String(repeating: "x", count: 65537)).checked(b))
        for headers in [["Cookie": "synthetic"], ["Authorization": "Bearer synthetic\r\nsecret"], ["Authorization": "Bearer " + String(repeating: "t", count: 43), "authorization": "other"]] {
            XCTAssertThrowsError(try PublicHTTPRequest(url: origin + "/api/v1/app/auth/session", method: "GET", headers: headers, body: nil, timeoutMilliseconds: 10, maximumResponseBytes: 65536).checked(b))
        }
        XCTAssertEqual(NoNetworkProtocol.requests.get().count, 0)
    }
    func testBindingRejectsTestAliasMissingRouteUnknownFieldAndInflatedBounds() throws {
        for change in ["test", "alias", "route", "field", "size", "stage", "newline"] {
            XCTAssertThrowsError(try binding { r in
                var b = r["binding"] as! [String: Any]; var routes = r["routes"] as! [[String: Any]]
                if change == "test" { b["api_id"] = "j9xwsogwph"; b["origin"] = "https://j9xwsogwph.execute-api.ap-northeast-2.amazonaws.com" }
                if change == "alias" { b["auth_version_arn"] = "arn:aws:lambda:ap-northeast-2:000000000000:function:skinanalysis-public-synthetic-auth:$LATEST" }
                if change == "route" { routes.removeLast() }; if change == "field" { b["unknown"] = true }
                if change == "size" { routes[0]["maximum_response_bytes"] = 262145 }; if change == "stage" { b["api_stage"] = "test" }
                if change == "newline" { b["auth_version_arn"] = (b["auth_version_arn"] as! String) + "\n" }; r["binding"] = b; r["routes"] = routes
            })
        }
    }
    func testRejectsRedirectStatusesAndDoesNotIssueAnotherTask() throws {
        NoNetworkProtocol.handler.set { $0.emit(status: 302, headers: ["Location": "https://elsewhere.example"]) }
        assertFailure(try execute(request())); XCTAssertEqual(NoNetworkProtocol.requests.get().count, 1)
    }
    func testSetCookieEncodedOrCachedResponseRejected() throws {
        for headers in [["Set-Cookie": "synthetic=value"], ["Content-Encoding": "gzip"], ["Cache-Control": "no-store, public"], ["Content-Type": "text/html"]] {
            NoNetworkProtocol.handler.set { $0.emit(headers: headers) }; assertFailure(try execute(request()))
        }
        XCTAssertEqual(NoNetworkProtocol.requests.get().count, 4)
    }
    func testAnnouncedAndStreamingOversizeAreRejected() throws {
        NoNetworkProtocol.handler.set { $0.emit(headers: ["Content-Length": "65537"]) }; assertFailure(try execute(request()))
        NoNetworkProtocol.handler.set { $0.emit(chunks: [Data(repeating: 120, count: 40000), Data(repeating: 120, count: 40000)]) }
        let r = try execute(request()); assertFailure(r)
        if case .failure(let error) = r { XCTAssertEqual(error, .size) }
        XCTAssertEqual(NoNetworkProtocol.requests.get().count, 2)
    }
    func testWrongLengthInvalidUTF8AndExcessHeadersFail() throws {
        NoNetworkProtocol.handler.set { $0.emit(headers: ["Content-Length": "9"]) }; assertFailure(try execute(request()))
        NoNetworkProtocol.handler.set { $0.emit(chunks: [Data([255, 254])]) }; assertFailure(try execute(request()))
        NoNetworkProtocol.handler.set { $0.emit(headers: Dictionary(uniqueKeysWithValues: (0..<65).map { ("X-\($0)", "x") })) }; assertFailure(try execute(request()))
    }
    func testGeneric503IsReturnedOnceWithoutNativeReplay() throws {
        NoNetworkProtocol.handler.set { $0.emit(status: 503, chunks: [Data("{\"code\":\"temporarily_unavailable\"}".utf8)]) }
        if case .success(let r) = try execute(request()) { XCTAssertEqual(r.status, 503) } else { XCTFail() }
        XCTAssertEqual(NoNetworkProtocol.requests.get().count, 1)
    }
    func testUnknownNativeNetworkErrorIsClosedWithoutReplayOrRawError() throws {
        NoNetworkProtocol.handler.set { $0.client?.urlProtocol($0, didFailWithError: NSError(domain: "synthetic-private-value", code: -1)) }
        let r = try execute(request()); if case .failure(let e) = r { XCTAssertEqual(e, .network); XCTAssertFalse(String(describing: e).contains("private")) } else { XCTFail() }
        XCTAssertEqual(NoNetworkProtocol.requests.get().count, 1)
    }
    func testPartialResponseResourceDeadlineCancelsOneTask() throws {
        NoNetworkProtocol.handler.set { $0.emit(finish: false) }
        let r = try execute(request(timeout: 50)); if case .failure(let e) = r { XCTAssertEqual(e, .timeout) } else { XCTFail() }
        XCTAssertEqual(NoNetworkProtocol.requests.get().count, 1)
    }
    func testBusyCancelAndFreshRequestAfterInvalidation() throws {
        NoNetworkProtocol.handler.set { $0.emit(finish: false) }
        let c = PublicNativeHTTPClient(binding: try binding(), testingProtocols: [NoNetworkProtocol.self])
        let done = expectation(description: "one cancellation after invalidation"), result = Box<Result<PublicHTTPResponse, PublicHTTPError>?>(nil)
        done.assertForOverFulfill = true
        let x = try c.send(request()) { result.set($0); done.fulfill() }
        XCTAssertThrowsError(try c.send(request()) { _ in }) { XCTAssertEqual($0 as? PublicHTTPError, .busy) }
        x.cancel(); x.cancel(); wait(for: [done], timeout: 3)
        if case .failure(let e) = result.get() { XCTAssertEqual(e, .cancelled) } else { XCTFail() }
        NoNetworkProtocol.handler.set { $0.emit() }; let next = expectation(description: "fresh read")
        try c.send(request()) { r in if case .failure = r { XCTFail() }; next.fulfill() }; wait(for: [next], timeout: 3)
        XCTAssertEqual(c.testingSessionCreationCount, 1)
    }
    func testConnectionReuseKeepsEachBearerAndResponseIndependent() throws {
        let c = PublicNativeHTTPClient(binding: try binding(), testingProtocols: [NoNetworkProtocol.self])
        for (index, token) in [String(repeating: "A", count: 43), String(repeating: "B", count: 43)].enumerated() {
            let done = expectation(description: "independent response \(index)")
            let r = request()
            let own = PublicHTTPRequest(url: r.url, method: r.method, headers: ["Authorization": "Bearer " + token],
                body: nil, timeoutMilliseconds: r.timeoutMilliseconds, maximumResponseBytes: r.maximumResponseBytes)
            NoNetworkProtocol.handler.set { p in p.emit(chunks: [Data("{\"request\":\(index)}".utf8)]) }
            try c.send(own) { reply in
                if case .success(let response) = reply {
                    XCTAssertEqual(response.body, "{\"request\":\(index)}")
                } else { XCTFail("per-task response failed") }
                done.fulfill()
            }
            wait(for: [done], timeout: 3)
        }
        XCTAssertEqual(c.testingSessionCreationCount, 1)
        XCTAssertEqual(NoNetworkProtocol.requests.get().compactMap { $0.value(forHTTPHeaderField: "Authorization") },
                       ["Bearer " + String(repeating: "A", count: 43), "Bearer " + String(repeating: "B", count: 43)])
    }
}
