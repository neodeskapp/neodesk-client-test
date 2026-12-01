#!/usr/bin/env python3
"""A stand-in for api.github.com and github.com on this machine (test repo
only), so a NeoDesk server in the job reads the test repository's private
releases without a token: the job downloads them with its own GITHUB_TOKEN
and this serves them the way GitHub does.

    fake_github.py make-cert <dir>
    fake_github.py serve <root> <dir> [port] [upstream address]

<root>/<owner>/<repo>/<tag>.json is a release as GET
/repos/<owner>/<repo>/releases/tags/<tag> answers it, and
<root>/<owner>/<repo>/<tag>/ holds its files. <dir> holds the certificate
make-cert wrote: ca.pem (to trust), server.pem and server.key (for
api.github.com and github.com). Every request is a line in <dir>/requests.log.

With an upstream address (the real api.github.com's, looked up before the
hosts file led the name here), every request for a repository that has no
releases in <root>, and every request that is not about releases, goes on
to the real API with its headers, token included. Run artifact lists come
back with each archive_download_url replaced by the signed address GitHub
redirects it to: the console downloads artifacts only from addresses that
are not on this machine.
"""

import datetime
import http.client
import http.server
import json
import re
import socket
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


class Upstream(http.client.HTTPSConnection):
    """A connection to the real api.github.com at an address looked up
    before the hosts file changed."""

    def __init__(self, address):
        super().__init__("api.github.com", 443, timeout=120, context=ssl.create_default_context())
        self.address = address

    def connect(self):
        sock = socket.create_connection((self.address, 443), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname="api.github.com")


# Headers that belong to one connection, not to the request or answer.
HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer",
       "transfer-encoding", "upgrade", "host", "accept-encoding", "content-length"}
ARTIFACTS = re.compile(r"^/repos/[^/]+/[^/]+/actions/runs/\d+/artifacts$")


class Handler(http.server.BaseHTTPRequestHandler):
    root: Path
    log_file: Path
    upstream = ""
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

    def upstream_request(self, method, path, body, headers):
        conn = Upstream(self.upstream)
        try:
            conn.request(method, path, body=body, headers=headers)
            resp = conn.getresponse()
            return resp.status, resp.getheaders(), resp.read()
        finally:
            conn.close()

    def forward(self):
        """The request as it came, answered by the real API."""
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else None
        headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP}
        headers["Host"] = "api.github.com"
        status, answer_headers, data = self.upstream_request(self.command, self.path, body, headers)
        path = self.path.split("?", 1)[0]
        if self.command == "GET" and status == 200 and ARTIFACTS.match(path):
            data = self.signed_archives(data, headers)
        self.send_response(status)
        for k, v in answer_headers:
            if k.lower() not in HOP:
                self.send_header(k, v)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def signed_archives(self, data, headers):
        listing = json.loads(data)
        for artifact in listing.get("artifacts", []):
            url = artifact.get("archive_download_url", "")
            if not url.startswith("https://api.github.com/"):
                continue
            status, answer_headers, _ = self.upstream_request("GET", url[len("https://api.github.com"):], None, headers)
            location = dict((k.lower(), v) for k, v in answer_headers).get("location", "")
            if 300 <= status < 400 and location.startswith("https://"):
                artifact["archive_download_url"] = location
        return json.dumps(listing).encode()

    def origin_form(self):
        """The request's path without scheme and host: the console's client
        builder sends its requests to GitHub in absolute form
        (https://api.github.com/repos/...)."""
        m = re.match(r"^https?://[^/]+(/.*)?$", self.path)
        if m:
            self.path = m.group(1) or "/"

    def do_POST(self):  # noqa: N802
        self.origin_form()
        if self.upstream:
            return self.forward()
        return self.send_json(404, {"message": "Not Found"})

    do_PUT = do_PATCH = do_DELETE = do_POST

    def do_GET(self):  # noqa: N802
        self.origin_form()
        path = self.path.split("?", 1)[0]
        parts = [p for p in path.split("/") if p]
        if self.upstream and not self.local(parts):
            return self.forward()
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

    def local(self, parts):
        """Whether this serves the request itself: the releases of a
        repository it has releases of, and their files."""
        if len(parts) >= 4 and parts[0] == "repos" and parts[3] == "releases":
            return (self.root / parts[1] / parts[2]).is_dir()
        if len(parts) == 6 and parts[2] == "releases" and parts[3] == "download":
            return ".." not in parts and (self.root / parts[0] / parts[1] / parts[4] / parts[5]).is_file()
        return False


def serve(root: Path, cert_dir: Path, port: int, upstream: str = "") -> None:
    Handler.root = root
    Handler.upstream = upstream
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
        serve(Path(sys.argv[2]), Path(sys.argv[3]), int(sys.argv[4]) if len(sys.argv) > 4 else 443, sys.argv[5] if len(sys.argv) > 5 else "")
    else:
        sys.exit(__doc__)
