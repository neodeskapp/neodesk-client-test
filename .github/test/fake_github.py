#!/usr/bin/env python3
"""A stand-in for api.github.com and github.com on this machine (test repo
only), so a NeoDesk server in the job reads the test repository's private
releases without a token: the job downloads them with its own GITHUB_TOKEN
and this serves them the way GitHub does.

    fake_github.py make-cert <dir>
    fake_github.py serve <root> <dir> [port]

<root>/<owner>/<repo>/<tag>.json is a release as GET
/repos/<owner>/<repo>/releases/tags/<tag> answers it, and
<root>/<owner>/<repo>/<tag>/ holds its files. <dir> holds the certificate
make-cert wrote: ca.pem (to trust), server.pem and server.key (for
api.github.com and github.com). Every request is a line in <dir>/requests.log.
"""

import datetime
import http.server
import json
import ssl
import sys
import threading
from pathlib import Path


def make_cert(out: Path) -> None:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    out.mkdir(parents=True, exist_ok=True)
    now = datetime.datetime.now(datetime.timezone.utc)
    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "NeoDesk test job CA (not GitHub)")])
    ca = (
        x509.CertificateBuilder()
        .subject_name(ca_name)
        .issuer_name(ca_name)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(hours=1))
        .not_valid_after(now + datetime.timedelta(days=2))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True, key_cert_sign=True, crl_sign=True, content_commitment=False,
                key_encipherment=False, data_encipherment=False, key_agreement=False,
                encipher_only=False, decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    cert = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "api.github.com")]))
        .issuer_name(ca_name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(hours=1))
        .not_valid_after(now + datetime.timedelta(days=2))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("api.github.com"), x509.DNSName("github.com")]), critical=False)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False
        )
        .sign(ca_key, hashes.SHA256())
    )
    pem = serialization.Encoding.PEM
    (out / "ca.pem").write_bytes(ca.public_bytes(pem))
    (out / "server.pem").write_bytes(cert.public_bytes(pem) + ca.public_bytes(pem))
    (out / "server.key").write_bytes(
        key.private_bytes(pem, serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption())
    )


class Handler(http.server.BaseHTTPRequestHandler):
    root: Path
    log_file: Path
    lock = threading.Lock()
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # noqa: A003
        with self.lock, self.log_file.open("a", encoding="utf-8") as f:
            f.write(f"{self.headers.get('Host', '')} {fmt % args} auth={'yes' if self.headers.get('Authorization') else 'no'}\n")

    def releases(self, owner, repo):
        folder = self.root / owner / repo
        out = []
        if folder.is_dir():
            for f in folder.glob("*.json"):
                out.append(json.loads(f.read_text(encoding="utf-8")))
        out.sort(key=lambda r: r.get("published_at") or r.get("created_at") or "", reverse=True)
        return out

    def send_json(self, status, value):
        body = json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802
        path = self.path.split("?", 1)[0]
        parts = [p for p in path.split("/") if p]
        if len(parts) >= 4 and parts[0] == "repos" and parts[3] == "releases":
            owner, repo = parts[1], parts[2]
            releases = self.releases(owner, repo)
            if len(parts) == 4:
                return self.send_json(200, releases)
            if len(parts) == 5 and parts[4] == "latest":
                for r in releases:
                    if not r.get("draft") and not r.get("prerelease"):
                        return self.send_json(200, r)
                return self.send_json(404, {"message": "Not Found"})
            if len(parts) == 6 and parts[4] == "tags":
                for r in releases:
                    if r.get("tag_name") == parts[5]:
                        return self.send_json(200, r)
                return self.send_json(404, {"message": "Not Found"})
        if len(parts) == 6 and parts[2] == "releases" and parts[3] == "download":
            file = self.root / parts[0] / parts[1] / parts[4] / parts[5]
            if ".." not in parts and file.is_file():
                size = file.stat().st_size
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(size))
                self.end_headers()
                with file.open("rb") as f:
                    while chunk := f.read(1 << 20):
                        self.wfile.write(chunk)
                return None
        return self.send_json(404, {"message": "Not Found"})


def serve(root: Path, cert_dir: Path, port: int) -> None:
    Handler.root = root
    Handler.log_file = cert_dir / "requests.log"
    Handler.log_file.write_text("", encoding="utf-8")
    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert_dir / "server.pem", cert_dir / "server.key")
    server.socket = context.wrap_socket(server.socket, server_side=True)
    (cert_dir / "ready").write_text("ready\n", encoding="utf-8")
    server.serve_forever()


if __name__ == "__main__":
    if sys.argv[1] == "make-cert":
        make_cert(Path(sys.argv[2]))
    elif sys.argv[1] == "serve":
        serve(Path(sys.argv[2]), Path(sys.argv[3]), int(sys.argv[4]) if len(sys.argv) > 4 else 443)
    else:
        sys.exit(__doc__)
