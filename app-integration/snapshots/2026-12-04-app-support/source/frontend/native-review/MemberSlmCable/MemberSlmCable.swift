// Included only in the signed owner-device validation build.
#if DEBUG && SKINANALYSIS_MEMBER_SLM_CABLE
import Foundation
import Capacitor
import CryptoKit

@objc(MemberSlmCablePlugin)
public final class MemberSlmCablePlugin: CAPPlugin, CAPBridgedPlugin {
    public let identifier = "MemberSlmCablePlugin"
    public let jsName = "MemberSlmCable"
    public let pluginMethods: [CAPPluginMethod] = [
        CAPPluginMethod(name: "begin", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "receive", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "close", returnType: CAPPluginReturnPromise)
    ]
    private let queue = DispatchQueue(label: "com.miraylab.poppy.member-cable")
    private let directory = FileManager.default.temporaryDirectory.appendingPathComponent("member-slm-exchange", isDirectory: true)
    private var transfer: (id: String, reply: SymmetricKey, deadline: Date)?
    private func clean() {
        transfer = nil
        for name in ["request.json", "reply.json"] {
            try? FileManager.default.removeItem(at: directory.appendingPathComponent(name))
        }
    }
    @objc func begin(_ call: CAPPluginCall) {
        queue.async {
            do {
                self.clean()
                guard let value = call.getString("job"), value.utf8.count <= 262144,
                      let raw = Bundle.main.object(forInfoDictionaryKey: "PoppyCablePublicKey") as? String,
                      let key = Data(base64Encoded: raw), key.count == 32 else { throw CableError.invalid }
                let ephemeral = Curve25519.KeyAgreement.PrivateKey()
                let peer = try Curve25519.KeyAgreement.PublicKey(rawRepresentation: key)
                let shared = try ephemeral.sharedSecretFromKeyAgreement(with: peer)
                let id = UUID().uuidString.lowercased()
                let salt = Data(id.utf8)
                func derive(_ direction: String) -> SymmetricKey {
                    shared.hkdfDerivedSymmetricKey(using: SHA256.self, salt: salt,
                        sharedInfo: Data(("poppy-signed-review-usb-v1/" + direction).utf8), outputByteCount: 32)
                }
                let deadline = Date().addingTimeInterval(240)
                let packet = try JSONSerialization.data(withJSONObject: ["job":value, "expires":Int(deadline.timeIntervalSince1970)])
                let sealed = try AES.GCM.seal(packet, using: derive("request"), authenticating: salt)
                guard let ciphertext = sealed.combined else { throw CableError.invalid }
                let body = try JSONSerialization.data(withJSONObject: ["id":id, "key":ephemeral.publicKey.rawRepresentation.base64EncodedString(), "sealed":ciphertext.base64EncodedString()])
                try FileManager.default.createDirectory(at: self.directory, withIntermediateDirectories: true)
                try body.write(to: self.directory.appendingPathComponent("request.json"), options: [.atomic, .completeFileProtection])
                self.transfer = (id, derive("reply"), deadline)
                call.resolve(["id":id])
            } catch { self.clean(); call.reject("Could not prepare a review transfer.") }
        }
    }
    @objc func receive(_ call: CAPPluginCall) {
        queue.async {
            guard let job = self.transfer, call.getString("id") == job.id, Date() < job.deadline else {
                self.clean(); call.reject("Transfer expired."); return
            }
            let location = self.directory.appendingPathComponent("reply.json")
            guard FileManager.default.fileExists(atPath: location.path) else { call.resolve(["ready":false]); return }
            do {
                let data = try Data(contentsOf: location)
                guard data.count < 65536, let object = try JSONSerialization.jsonObject(with: data) as? [String:String],
                      object["id"] == job.id, let sealed = Data(base64Encoded: object["sealed"] ?? "") else { throw CableError.invalid }
                let plain = try AES.GCM.open(AES.GCM.SealedBox(combined: sealed), using: job.reply, authenticating: Data(job.id.utf8))
                guard let result = String(data:plain, encoding:.utf8) else { throw CableError.invalid }
                self.clean(); call.resolve(["ready":true, "answer":result])
            } catch { call.reject("Reply could not be verified.") }
        }
    }
    @objc func close(_ call: CAPPluginCall) {
        queue.async {
            if self.transfer?.id == call.getString("id") { self.clean() }
            call.resolve()
        }
    }
    private enum CableError: Error { case invalid }
}
#endif
