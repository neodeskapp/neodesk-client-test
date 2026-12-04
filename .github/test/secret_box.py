"""The app's local encryption of stored secrets (hbb_common
password_security.rs), for the macOS update test: a 2FA secret and an
unlock PIN planted in the old app's settings, and root's copies read back.

The key is the computer's IOPlatformUUID (machine-uid), cut or padded to 32
bytes; a value is "00" + base64(0x01 + nonce + secretbox).

  secret_box.py totp            prints the "2fa" option of a new TOTP secret
  secret_box.py same-2fa A B    exit 0 when two "2fa" values hold one secret
  secret_box.py pin FILE PIN    exit 0 when FILE's unlock_pin opens to PIN

Uses PyNaCl. Prints no secret.
"""
import base64
import json
import os
import re
import subprocess
import sys
import time

from nacl.secret import SecretBox
from nacl.utils import random


def key():
    out = subprocess.run(["ioreg", "-rd1", "-c", "IOPlatformExpertDevice"],
                         capture_output=True, text=True, check=True).stdout
    uuid = re.search(r'"IOPlatformUUID" = "([^"]+)"', out).group(1).encode()
    return (uuid + bytes(32))[:32]


def seal(data):
    box = SecretBox(key())
    nonce = random(SecretBox.NONCE_SIZE)
    sealed = box.encrypt(data, nonce)  # nonce + ciphertext
    return "00" + base64.b64encode(b"\x01" + bytes(sealed)).decode()


def open_value(value):
    if not value.startswith("00"):
        return value.encode()
    raw = base64.b64decode(value[2:])
    if raw[:1] != b"\x01":
        return None
    return SecretBox(key()).decrypt(raw[1 + SecretBox.NONCE_SIZE:], raw[1:1 + SecretBox.NONCE_SIZE])


def totp():
    info = {
        "name": "rename-e2e",
        "secret": list(seal(os.urandom(20)).encode()),
        "digits": 6,
        "created_at": int(time.time()),
    }
    print(json.dumps(info, separators=(",", ":")))


def totp_secret(value):
    return open_value(bytes(json.loads(value)["secret"]).decode())


def toml_string(path, name):
    text = open(path, encoding="utf-8").read()
    match = re.search(rf"^{re.escape(name)} = '([^']*)'$", text, re.M)
    return match.group(1) if match else ""


def main():
    command = sys.argv[1]
    if command == "totp":
        totp()
    elif command == "same-2fa":
        a, b = sys.argv[2:4]
        sys.exit(0 if a and b and totp_secret(a) == totp_secret(b) else 1)
    elif command == "pin":
        path, pin = sys.argv[2:4]
        stored = toml_string(path, "unlock_pin")
        sys.exit(0 if stored and open_value(stored) == pin.encode() else 1)
    else:
        sys.exit(f"unknown command {command}")


if __name__ == "__main__":
    main()
