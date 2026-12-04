import Foundation
import XCTest
@testable import PublicAppTransportReview
final class PackagedMirrorBundleTests:XCTestCase {
 func testActualPackagedInfoAndCanonicalRuntimeRegisterTogether() throws {
  let path=try XCTUnwrap(ProcessInfo.processInfo.environment["POPPY_MIRROR_APP_BUNDLE"])
  let root=URL(fileURLWithPath:path)
  let info=try XCTUnwrap(try PropertyListSerialization.propertyList(from:Data(contentsOf:root.appendingPathComponent("Info.plist")),format:nil) as? [String:Any])
  let sha=try XCTUnwrap(info["PoppyPublicRuntimeResourceSHA256"] as? String)
  let client=try XCTUnwrap(info["GIDServerClientID"] as? String)
  let app=try XCTUnwrap(info["PoppyPublicKakaoAppID"] as? NSNumber)
  let bundle=try PublicNativeBundle(resource:Data(contentsOf:root.appendingPathComponent("poppy-public-runtime.json")),expectedSHA256:sha,bundleIdentifier:try XCTUnwrap(info["CFBundleIdentifier"] as? String),googleClientID:client,kakaoAppID:app.int64Value)
  XCTAssertEqual(bundle.transport.wire.routes.count,32)
  let urls=try XCTUnwrap(info["CFBundleURLTypes"] as? [[String:Any]])
  XCTAssertTrue(urls.contains{($0["CFBundleURLSchemes"] as? [String])?.contains("ppopy")==true})
 }
}
