"""Process one explicitly exported encrypted review over a paired development cable."""
import argparse
import base64
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import time
from uuid import UUID

import httpx
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF


def transfer(device, direction, source, destination):
    args = ["xcrun", "devicectl", "device", "copy", direction, "--device", device,
            "--domain-type", "appDataContainer", "--domain-identifier", "com.miraylab.poppy",
            "--source", str(source), "--destination", str(destination), "--timeout", "10", "--quiet"]
    return subprocess.run(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0


def handle(envelope, key, pairing_key):
    identifier = envelope["id"]
    if str(UUID(identifier)) != identifier:
        raise ValueError("Invalid transfer identifier")
    salt = identifier.encode()
    peer = X25519PublicKey.from_public_bytes(base64.b64decode(envelope["key"], validate=True))
    shared = key.exchange(peer)
    def cipher(direction):
        info = b"poppy-signed-review-usb-v1/" + direction
        return AESGCM(HKDF(algorithm=hashes.SHA256(), length=32, salt=salt, info=info).derive(shared))
    sealed = base64.b64decode(envelope["sealed"], validate=True)
    if len(sealed) > 320000:
        raise ValueError("Oversized transfer")
    message = json.loads(cipher(b"request").decrypt(sealed[:12], sealed[12:], salt))
    if not time.time() < message["expires"] <= time.time()+245:
        raise ValueError("Expired transfer")
    job = json.loads(message["job"])
    if set(job) != {"operation_ref", "request"}:
        raise ValueError("Not a review")
    start = time.monotonic()
    with httpx.Client(trust_env=False, timeout=90) as client:
        response = client.post("http://127.0.0.1:4193/review", json=job,
                               headers={"Authorization":"Bearer " + pairing_key})
        response.raise_for_status()
        answer = response.json()
    elapsed = time.monotonic() - start
    if answer.get("status") not in {"generated", "no_grounded_output"} or time.time() >= message["expires"]:
        raise ValueError("No deliverable worker status")
    nonce = os.urandom(12)
    encrypted = nonce + cipher(b"reply").encrypt(nonce, response.content, salt)
    evidence = {"products":len(job["request"]["product_evidence"]), "mode":job["request"]["mode"],
                "worker_status":answer["status"], "worker_seconds":round(elapsed, 3)}
    return {"id":identifier, "sealed":base64.b64encode(encrypted).decode()}, evidence


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device", required=True)
    parser.add_argument("--key", type=Path, required=True)
    parser.add_argument("--pairing-key", type=Path, required=True)
    args = parser.parse_args()
    for path in (args.key, args.pairing_key):
        if path.stat().st_mode & 0o077:
            raise SystemExit("Expected private key file permissions")
    key = X25519PrivateKey.from_private_bytes(args.key.read_bytes())
    remote = "tmp/member-slm-exchange/"
    with TemporaryDirectory(prefix="poppy-checked-review-") as tmp:
        folder = Path(tmp)
        request = folder/"request.json"
        deadline = time.monotonic() + 240
        while time.monotonic() < deadline:
            if transfer(args.device, "from", remote+"request.json", request):
                envelope = json.loads(request.read_bytes())
                answer, evidence = handle(envelope, key, args.pairing_key.read_text().strip())
                reply = folder/"reply.json"
                reply.write_text(json.dumps(answer))
                if not transfer(args.device, "to", reply, remote+"reply.json"):
                    raise SystemExit("Could not deliver the encrypted reply")
                print(json.dumps(evidence))
                return
            time.sleep(2)
        raise SystemExit("No review was shared during the transfer window")


if __name__ == "__main__":
    main()
