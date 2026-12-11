#!/usr/bin/env python3
"""End-to-end test of the renamed apps against a console built from server
main (test repo only). One part per job:

    linux          release import, what the links hand out, an invite through
                   install.sh, quick support through run.sh, the Viewer
    win-desktop    an invite on Windows, a session from NeoDesk Desktop and
                   one from the Viewer
    win-companion  release import, quick support from the link's file with a
                   helper's session, the silent install from the console, and
                   the resource control rules the installed Companion applies:
                   drive rules, monitor rules on virtual screens, the disc
                   drive log with a mounted ISO
    win-rules      NeoDesk Headless of desktop_run (a neodesk-headless.yml
                   run), enrolled with a token, then the disk and usage rules
                   (neodeskapp/neodesk#708, #709) set, followed, checked on
                   the runner and lifted, and the uninstall with rules on
    linux-rules    the same on Linux with Headless's deb
    win-pair       a Companion installed by hand with its MSI and no SERVER,
                   joined with an invite in the Companion's setup
    win-rdp        the silent install, then a person signed in over Remote
                   Desktop while the console shows the sign-in screen: the
                   connection window, the bar and the tray in their session
    win-connect    the Companion's program .exe started without installing:
                   setup with an invite, the home under the note that it
                   isn't installed, then Install, which keeps its ID
    linux-pair     the Companion's Linux files put in place by hand, joined
                   without a token, approved from the console
    mac            quick support from the link's disk image
    mac-pair       the Companion's app copied to /Applications, joined
                   without a token, approved from the console
    win-update     a generic Companion of COMPANION_TAG installed with its
                   MSI through the console's Silent install (E2E_MODE=msi)
                   or with its exe (exe), updated by the server to
                   COMPANION_NEXT_TAG after the console imported it
    mac-update-embedded
                   win-update-embedded on macOS: the console's build of the
                   profile for this Mac, from its tar.gz to /Applications,
                   updated by the root service
    mac-update     a generic Companion of COMPANION_TAG copied from its dmg to
                   /Applications, its background service installed with
                   --install-service as root, updated by the root service
                   to COMPANION_NEXT_TAG after the console imported it
    win-update-embedded
                   an embedded Companion the console built at
                   COMPANION_TAG through GitHub Actions in E2E_CLIENT_REPO,
                   installed from its zip, updated to the console's build
                   at COMPANION_NEXT_TAG after the import
    win-desktop-wazuh
                   the device audit file with the real app on Windows:
                   NeoDesk Desktop of desktop_run joins by an invite; Wazuh
                   on the runner; through NeoDesk's API the connection with
                   its indexer, the setup, the content pack, the agent
                   installed on Desktop, the alert import; the connection's
                   audit file switch turns the file on; a Viewer session
                   that gets in raises the session rule on the device's own
                   agent, which NeoDesk imports and lists for the device's
                   Security tab; with neodesk-servers kept without this
                   server, a second session raises the unknown-server rule.
                   Inputs: desktop_run a non-publishing Desktop build of the
                   client (neodesk-desktop-release.yml with
                   platforms=windows-x86_64 and release=false),
                   companion_run a Companion release run of the client,
                   console_server_ref (main), require_device_audit, and the
                   matrix entry {"part":"win-desktop-wazuh","mode":"fresh",
                   "os":"windows-2022"}. The job takes about 20 minutes
                   after the server build.
                   Wazuh's manager and Filebeat run under WSL1
                   (wazuh-stack.sh), the indexer as OpenSearch for Windows
                   with its security plugin: Wazuh's indexer package is
                   Java, and Java under WSL1 starved the runner until
                   GitHub lost it with no log. NeoDesk takes an https
                   indexer only, and its import is the only way alerts
                   reach the Security tab.
                   E2E_MODE=switch-off leaves the connection's switch off:
                   the checks from the switch on fail, as they must (about
                   33 minutes, the failing checks wait out their time)

The pairing parts time the approval: from the console's Approve until the
server takes the device's key (online, takes sessions) and until the app
says it is approved.

E2E_MODE=upgrade makes the invite and the quick support link on the released
server (SERVER_OLD) first and then uses them on the new one, on the same
data folder.

The new server reads the releases of the test repository from
fake_github.py on this machine: the job downloaded them with its own token,
the server gets none.

E2E_BUILDS=runs: the stand-in serves the source repository's releases as
the build runs signed them (stand_in_release.py), and the server checks
them with its built-in keys.

Env: E2E_PART, E2E_MODE, SERVER_NEW, SERVER_OLD, RELEASES (the folder fake_github.py
serves), E2E_REPO (owner/name of the test repository), COMPANION_KEY and
DESKTOP_KEY (the public halves of the test repository's release keys), OUT.
The update parts: COMPANION_TAG and COMPANION_NEXT_TAG, NEXT_RELEASES (the
next release, laid out as RELEASES), and for win-update-embedded
E2E_CLIENT_REPO and E2E_GITHUB_TOKEN (allowed to dispatch its workflows).
"""

import base64
import hashlib
import http.cookiejar
import io
import json
import os
import random
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import uuid
import urllib.request
import zipfile
from contextlib import contextmanager
from pathlib import Path

PART = os.environ["E2E_PART"]
MODE = os.environ.get("E2E_MODE", "fresh")
OUT = Path(os.environ["OUT"])
HERE = Path(__file__).resolve().parent
WORK = Path(os.environ.get("RUNNER_TEMP", "/tmp")) / "console-e2e"
RELEASES = Path(os.environ["RELEASES"])
REPO = os.environ["E2E_REPO"]
COMPANION_TAG = os.environ.get("COMPANION_TAG", "companion-v0.0.13")
DESKTOP_TAG = os.environ.get("DESKTOP_TAG", "desktop-v1.6.0-rc.1")
OLD_COMPANION_TAG = "support-v0.0.12"
# The published releases of the source repository, read from GitHub itself
# with the keys the server has built in (no stand-in, no key settings).
REAL = os.environ.get("E2E_REAL", "") == "1"
# The releases of the build runs, through the stand-in, with the server's
# built-in keys: no key settings, no old release.
RUNS = os.environ.get("E2E_BUILDS", "") == "runs"
PAIRING = PART in ("win-pair", "win-connect", "linux-pair", "mac-pair", "linux-rules-https", "mac-rules-https")
# win-desktop: sessions between an old and a new app in both directions and
# the key exchange version each one ran (neodeskapp/neodesk#728). KX_OLD_SETUP
# is the setup file of the old release, KX_NEW_PORTABLE the folder of the new
# build's portable program.
KX = os.environ.get("E2E_KX", "") == "1"
WINDOWS = os.name == "nt"
MAC = sys.platform == "darwin"
CONSOLE = "http://127.0.0.1:3375"
API = "http://127.0.0.1:21114"
FILE_HOST = "127.0.0.1_3375_http"
ADMIN_PASS = f"E2e-Console-{random.randrange(10**8, 10**9)}!x"
HOSTS = Path(r"C:\Windows\System32\drivers\etc\hosts") if WINDOWS else Path("/etc/hosts")
HOSTS_LINE = "127.0.0.1 api.github.com github.com # neodesk-fake-github"
HOSTS_API_LINE = "127.0.0.1 api.github.com # neodesk-fake-github"
CA_NAME = "NeoDesk test job CA (not GitHub)"

OUT.mkdir(parents=True, exist_ok=True)
WORK.mkdir(parents=True, exist_ok=True)
RESULTS = OUT / "results.txt"
RESULTS.write_text("", encoding="utf-8")
(WORK / "admin-password").write_text(ADMIN_PASS, encoding="utf-8")


def record(kind, name, detail=""):
    line = mask(f"{kind}\t{name}\t{' '.join(str(detail).split())[:1500]}")
    with RESULTS.open("a", encoding="utf-8") as f:
        f.write(line + "\n")
    print(line, flush=True)
    # While the output is held for the secret scan, the log still shows how
    # far the run got: the kind and the name, never the detail
    if HELD is not None:
        sys.__stdout__.write(mask(f"{kind}\t{name}") + "\n")
        sys.__stdout__.flush()


def check(name, ok, detail=""):
    record("PASS" if ok else "FAIL", name, detail)
    return bool(ok)


def info(name, detail=""):
    record("INFO", name, detail)


class Skip(Exception):
    """Leaves a section that is not this part's."""


@contextmanager
def section(name):
    """One part of the run: what goes wrong in it fails it and the run goes on."""
    print(f"== {name}", flush=True)
    try:
        yield
    except Skip:
        pass
    except Exception as err:  # noqa: BLE001
        traceback.print_exc()
        record("FAIL", f"{name}: stopped", repr(err))


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def run(cmd, timeout=120, **kw):
    """Runs a command; (exit code, output), -1 when it ran too long."""
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=timeout, **kw)
        text = (p.stdout or b"").decode("utf-8", "replace") + (p.stderr or b"").decode("utf-8", "replace")
        return p.returncode, text
    except subprocess.TimeoutExpired as err:
        text = ((err.stdout or b"") + (err.stderr or b"")).decode("utf-8", "replace")
        return -1, text + f"\n(still running after {timeout} s)"


def wait_for(test, seconds, every=3):
    deadline = time.time() + seconds
    while True:
        try:
            value = test()
        except Exception:  # noqa: BLE001
            value = None
        if value:
            return value
        if time.time() >= deadline:
            return None
        time.sleep(every)


# --- HTTP ---------------------------------------------------------------

class Console:
    """A signed-in browser as far as the API goes: cookies and the CSRF token."""

    def __init__(self, base=CONSOLE):
        self.base = base
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.csrf = ""

    def raw(self, method, path, body=None, timeout=120):
        headers = {"Accept": "application/json"}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        if self.csrf:
            headers["X-CSRF-Token"] = self.csrf
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with self.opener.open(req, timeout=timeout) as resp:
                return resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers, err.read()

    def json(self, method, path, body=None, timeout=120):
        status, _, data = self.raw(method, path, body, timeout)
        try:
            return status, json.loads(data.decode("utf-8", "replace"))
        except ValueError:
            return status, {"_text": data.decode("utf-8", "replace")[:400]}

    def login(self, user="admin", password=ADMIN_PASS):
        # NeoDesk 4.0.0 names it csrf_token; older servers csrfToken
        _, page = self.json("GET", "/api/auth/login-page")
        self.csrf = page.get("csrf_token") or page.get("csrfToken", "")
        status, answer = self.json("POST", "/api/auth/login", {"username": user, "password": password})
        _, page = self.json("GET", "/api/auth/login-page")
        self.csrf = page.get("csrf_token") or page.get("csrfToken", self.csrf)
        return status == 200 and answer.get("success") is True


def fetch(url, method="GET", body=None, headers=None, timeout=300):
    """A request without a session: (status, headers, body)."""
    data = None
    headers = dict(headers or {})
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    # The API port of the TLS parts, with the job's test CA
    context = TLS_CONTEXT if url.startswith("https://localhost:") else None
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=context) as resp:
            return resp.status, resp.headers, resp.read()
    except urllib.error.HTTPError as err:
        return err.code, err.headers, err.read()


def fetch_json(url, **kw):
    status, _, data = fetch(url, **kw)
    try:
        return status, json.loads(data.decode("utf-8", "replace"))
    except ValueError:
        return status, {"_text": data.decode("utf-8", "replace")[:300]}


def file_name_of(headers):
    m = re.search(r'filename="([^"]+)"', headers.get("Content-Disposition", "") or "")
    return m.group(1) if m else ""


# --- the server ----------------------------------------------------------

SRV = WORK / "server"


class Server:
    def __init__(self, binary, label, extra_env=None):
        self.binary, self.label, self.extra = str(binary), label, dict(extra_env or {})
        self.proc = None
        self.log = OUT / f"server-{label}.log"

    def start(self):
        SRV.mkdir(parents=True, exist_ok=True)
        env = {k: v for k, v in os.environ.items() if k not in ("GH_TOKEN", "GITHUB_TOKEN", "NEODESK_GITHUB_TOKEN", "E2E_GITHUB_TOKEN", "COMPANION_KEY", "DESKTOP_KEY", "OUT", "RELEASES")}
        env.update({"DATA_DIR": str(SRV / "console"), "METRICS_PUBLIC": "Y"})
        env.update(self.extra)
        self.out = self.log.open("ab")
        self.proc = subprocess.Popen(
            # The relay the server names is its public address, which a runner
            # cannot reach itself: the one on this machine instead.
            [self.binary, "-init-admin-pass", ADMIN_PASS, "-db", "db.sqlite3", "-key-file", "id_ed25519", "-relay-servers", "127.0.0.1"],
            cwd=SRV, env=env, stdout=self.out, stderr=subprocess.STDOUT,
        )
        global KEYS
        KEYS = KeyLog(self.log)
        up = wait_for(lambda: fetch(API + "/api/health", timeout=5)[0] == 200, 120, 1)
        console = wait_for(lambda: fetch(CONSOLE + "/api/auth/login-page", timeout=5)[0] == 200, 120, 1)
        check(f"the {self.label} server answers on its API port and its console", bool(up and console))
        _, version = run([self.binary, "-version"], 30)
        info(f"{self.label} server", version.strip())
        if not (up and console):
            raise RuntimeError(f"the {self.label} server did not start")

    def stop(self):
        if not self.proc:
            return
        self.proc.terminate()
        try:
            self.proc.wait(30)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(30)
        self.out.close()
        self.proc = None
        wait_for(lambda: fetch(API + "/api/health", timeout=3)[0] != 200, 20, 1)
        time.sleep(2)


def server_key():
    return (SRV / "id_ed25519.pub").read_text(encoding="utf-8").strip()


class KeyLog(threading.Thread):
    """Reads the server's log as it grows and notes when it took a device's
    key ("PK registered for <id>"): from then on the device is online and
    takes sessions."""

    def __init__(self, path):
        super().__init__(daemon=True)
        self.path, self.seen = Path(path), {}
        self.start()

    def run(self):
        pos, rest = 0, b""
        while True:
            try:
                with self.path.open("rb") as f:
                    f.seek(pos)
                    chunk = f.read()
            except OSError:
                chunk = b""
            if chunk:
                pos += len(chunk)
                lines = (rest + chunk).split(b"\n")
                rest = lines.pop()
                now = time.monotonic()
                for line in lines:
                    m = re.search(rb"PK registered for (\S+)", line)
                    if m:
                        self.seen.setdefault(m.group(1).decode(), []).append(now)
            time.sleep(0.25)

    def first(self, device_id, since):
        """When the server took the device's key after `since` (monotonic), or None."""
        return next((t for t in self.seen.get(str(device_id), []) if t >= since), None)


KEYS = None  # the KeyLog of the server running now


def api_token():
    """A token of the server's own API (port 21114), for its peer records."""
    _, answer = fetch_json(API + "/api/auth/login", method="POST", body={"username": "admin", "password": ADMIN_PASS})
    return answer.get("token") or answer.get("access_token") or ""


def peer(device_id):
    token = api_token()
    status, answer = fetch_json(API + f"/api/peers/{device_id}", headers={"Authorization": f"Bearer {token}"})
    return answer if status == 200 else None


def online(device_id, seconds=150):
    """The server saw the device online in the last two minutes."""
    import datetime

    def seen():
        record_ = peer(device_id)
        if not record_ or not record_.get("last_online"):
            return False
        stamp = datetime.datetime.fromisoformat(str(record_["last_online"]).replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=datetime.timezone.utc)
        return (datetime.datetime.now(datetime.timezone.utc) - stamp).total_seconds() < 120

    return bool(wait_for(seen, seconds, 3))


# --- the stand-in for GitHub ---------------------------------------------

FAKE = WORK / "fake-github"
fake_proc = None


def fake_github_on(upstream=False):
    """The stand-in for GitHub on this machine. With upstream only
    api.github.com leads here, and what the stand-in has no releases for
    goes on to the real API (the console's client builder); github.com
    stays the real one, for the builder's git clone and the tag lookup."""
    global fake_proc
    code, out = run([sys.executable, str(HERE / "fake_github.py"), "make-cert", str(FAKE)], 120)
    if code != 0:
        raise RuntimeError(f"make-cert: {out[-400:]}")
    extra = {}
    address = []
    if upstream:
        import socket

        address = [socket.gethostbyname("api.github.com")]
    if WINDOWS:
        code, out = run(["certutil", "-addstore", "-f", "Root", str(FAKE / "ca.pem")], 60)
        info("certutil -addstore", f"exit {code}")
        with HOSTS.open("a", encoding="ascii") as f:
            f.write("\n" + (HOSTS_API_LINE if upstream else HOSTS_LINE) + "\n")
        run(["ipconfig", "/flushdns"], 30)
        fake_proc = subprocess.Popen(
            [sys.executable, str(HERE / "fake_github.py"), "serve", str(RELEASES), str(FAKE), "443", *address],
            stdout=(OUT / "fake-github.log").open("ab"), stderr=subprocess.STDOUT,
        )
    else:
        if MAC:
            code, out = run(["sudo", "security", "add-trusted-cert", "-d", "-r", "trustRoot", "-k", "/Library/Keychains/System.keychain", str(FAKE / "ca.pem")], 60)
            info("security add-trusted-cert", f"exit {code} {out.strip()[-200:]}")
        else:
            bundle = FAKE / "bundle.pem"
            bundle.write_bytes(Path("/etc/ssl/certs/ca-certificates.crt").read_bytes() + b"\n" + (FAKE / "ca.pem").read_bytes())
            extra["SSL_CERT_FILE"] = str(bundle)
        run(["sudo", "sh", "-c", f"echo '{HOSTS_API_LINE if upstream else HOSTS_LINE}' >> /etc/hosts"], 30)
        if MAC:
            run(["sudo", "dscacheutil", "-flushcache"], 30)
        fake_proc = subprocess.Popen(
            ["sudo", "python3", str(HERE / "fake_github.py"), "serve", str(RELEASES), str(FAKE), "443", *address],
            stdout=(OUT / "fake-github.log").open("ab"), stderr=subprocess.STDOUT,
        )
    wait_for(lambda: (FAKE / "ready").exists(), 30, 1)
    # The names lead here now, with a certificate this job trusts.
    import ssl

    context = ssl.create_default_context(cafile=str(FAKE / "ca.pem"))
    try:
        with urllib.request.urlopen(f"https://api.github.com/repos/{REPO}/releases?per_page=30", timeout=20, context=context) as resp:
            tags = [r.get("tag_name") for r in json.loads(resp.read())]
    except Exception as err:  # noqa: BLE001
        tags = repr(err)
    check("api.github.com on this machine serves the test repository's releases", isinstance(tags, list) and COMPANION_TAG in tags, tags)
    return extra


def fake_github_off():
    global fake_proc
    try:
        text = HOSTS.read_text(encoding="utf-8", errors="replace")
        kept = "\n".join(line for line in text.splitlines() if "neodesk-fake-github" not in line) + "\n"
        if kept != text:
            if WINDOWS:
                HOSTS.write_text(kept, encoding="ascii", errors="replace")
                run(["certutil", "-delstore", "Root", CA_NAME], 60)
            elif MAC:
                run(["sudo", "sed", "-i", "", "/neodesk-fake-github/d", "/etc/hosts"], 30)
                run(["sudo", "security", "delete-certificate", "-c", CA_NAME, "/Library/Keychains/System.keychain"], 60)
            else:
                run(["sudo", "sed", "-i", "/neodesk-fake-github/d", "/etc/hosts"], 30)
    except Exception as err:  # noqa: BLE001
        info("hosts file not put back", repr(err))
    if fake_proc:
        if WINDOWS:
            fake_proc.kill()
        else:
            run(["sudo", "pkill", "-f", "fake_github.py"], 30)
        fake_proc = None
    log = FAKE / "requests.log"
    if log.exists():
        shutil.copy(log, OUT / "fake-github-requests.log")


def fake_requests():
    log = FAKE / "requests.log"
    return log.read_text(encoding="utf-8", errors="replace").splitlines() if log.exists() else []


# --- the releases the job fetched ----------------------------------------

def release_dir(tag):
    return RELEASES / REPO / tag


def companion_manifest():
    return json.loads((release_dir(COMPANION_TAG) / "manifest.json").read_text(encoding="utf-8"))


def companion_asset(platform, arch, ext):
    """The manifest's entry of the Companion's file for a system: (name, sha256)."""
    arch = {"x64": "x86_64", "arm64": "aarch64"}.get(arch, arch)
    for a in companion_manifest()["assets"]:
        if a.get("platform") == platform and a.get("arch") == arch and a["name"].lower().endswith("." + ext):
            return a["name"], a["sha256"].lower()
    return "", ""


def desktop_sums():
    out = {}
    for line in (release_dir(DESKTOP_TAG) / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if len(parts) == 2:
            out[parts[1].lstrip("*")] = parts[0].lower()
    return out


DESKTOP_FILES = {
    ("windows", "x64", "exe"): r"^neodesk-.*-windows-x86_64\.exe$",
    ("windows", "arm64", "exe"): r"^neodesk-.*-windows-aarch64\.exe$",
    ("macos", "arm64", "dmg"): r"^neodesk-.*-macos-aarch64\.dmg$",
    ("macos", "x64", "dmg"): r"^neodesk-.*-macos-x86_64\.dmg$",
    ("linux", "x64", "deb"): r"^neodesk-.*-linux-x86_64\.deb$",
    ("linux", "x64", "rpm"): r"^neodesk-.*-linux-x86_64\.rpm$",
    ("linux", "arm64", "deb"): r"^neodesk-.*-linux-aarch64\.deb$",
    ("linux", "arm64", "rpm"): r"^neodesk-.*-linux-aarch64\.rpm$",
}


def desktop_asset(system, arch, fmt):
    pattern = DESKTOP_FILES.get((system, arch, fmt))
    for name, digest in desktop_sums().items():
        if pattern and re.match(pattern, name):
            return name, digest
    return "", ""


# --- what both systems do through the console -----------------------------

def sign_in(label):
    c = Console()
    ok = wait_for(c.login, 30, 3)
    check(f"the first admin signs in to the {label} console", bool(ok))
    return c


def make_invite(c, name):
    status, answer = c.json("POST", "/api/onboard/invites", {"name": name, "lifetime_hours": 24, "uses": 1})
    check(f"the console makes an invite ({name})", status == 201 and answer.get("code"), f"HTTP {status} link {answer.get('link')} deep link {answer.get('deep_link')}")
    return answer


def make_support(c, name):
    status, answer = c.json("POST", "/api/support/sessions", {"name": name})
    check(f"the console makes a quick support link ({name})", status == 201 and answer.get("code"), f"HTTP {status} link {answer.get('link')} deep link {answer.get('deep_link')}")
    return answer


def old_server_phase(old_binary, want_release):
    """The released server on the fresh data folder: an invite, a quick
    support link and, where the part imports releases, the Support Agent
    release through the old path."""
    made = {}
    old = Server(old_binary, "old")
    old.start()
    try:
        c = sign_in("old")
        made["invite"] = make_invite(c, "Old invite")
        made["support"] = make_support(c, "Old link person")
        for kind in ("invite", "support"):
            status, page = fetch_json(f"{CONSOLE}/api/onboard/public/{made[kind]['code']}")
            info(f"old server: the {kind} link's page", f"HTTP {status} kind {page.get('kind')} files {[d.get('file') for d in page.get('downloads', [])][:3]}")
        if want_release:
            status, answer = c.json("POST", "/api/agent-releases/sync", {}, timeout=900)
            check("old server: imports the Support Agent release through /api/agent-releases/sync", status == 201 and answer.get("tag") == OLD_COMPANION_TAG, f"HTTP {status} {answer.get('tag') or answer.get('error')}")
        info("old server: data folder", sorted(p.name for p in (SRV / "console").rglob("*") if p.is_dir())[:40])
    finally:
        old.stop()
    return made


def sync_release(c, timeout=900):
    """POST /api/companion-releases/sync and wait for the import's end. A
    server before 4.0.0 answers 201 with the tag and the manifest once the
    import is done. NeoDesk 4.0.0 answers 202 once the release's tag is
    checked and downloads the files after the answer, one import at a time
    (409 import_running while another runs): GET auto-import says importing
    until it ended and last_result, last_import, last_error after. Either
    way this returns what the old server answered: 201 with tag and
    manifest, 409 for a release imported already, else the failure."""
    status, answer = c.json("POST", "/api/companion-releases/sync", {}, timeout=timeout)
    if status == 409 and answer.get("code") == "import_running":
        tag = ""
    elif status == 202:
        tag = answer.get("tag", "")
    else:
        return status, answer
    deadline = time.time() + timeout
    while True:
        state = auto_import(c)
        if state and not state.get("importing"):
            break
        if time.time() > deadline:
            return 504, {"error": f"the import still runs after {timeout} s"}
        time.sleep(3)
    tag = tag or state.get("last_import", "")
    result = state.get("last_result")
    if result == "imported" and state.get("last_import") == tag:
        _, listed = c.json("GET", "/api/companion-releases")
        release = next((r for r in listed.get("releases", []) if r.get("tag") == tag), {})
        return 201, {"success": True, "tag": tag, "manifest": release.get("manifest") or {}}
    if result == "up_to_date":
        return 409, {"success": False, "error": f"generic_agent_release_already_imported:{tag}"}
    return 502, {"success": False, "error": state.get("last_error") or f"the import ended {result}"}


def import_old_release(c):
    """c, the old names: the public support-v0.0.12 from GitHub, checked with
    the key the server has built in."""
    status, answer = sync_release(c)
    manifest = answer.get("manifest") or {}
    check("c: the console imports the public support-v0.0.12 (old tag, old sku, old file names)",
          status == 201 and answer.get("tag") == OLD_COMPANION_TAG and manifest.get("sku") == "neodesk-support",
          f"HTTP {status} tag {answer.get('tag')} sku {manifest.get('sku')} error {answer.get('error')} files {[a.get('name') for a in manifest.get('assets', [])][:4]}")
    status, signing = c.json("GET", "/api/companion-releases/signing-status")
    info("release key before the test key is set", signing)


def listed_releases(c):
    status, answer = c.json("GET", "/api/companion-releases")
    return [r.get("tag") for r in answer.get("releases", [])] if status == 200 else []


def import_new_release(c):
    """c, the new names: the test repository's companion-v0.0.13, checked
    with its own key (NEODESK_COMPANION_RELEASE_REPO and _PUBLIC_KEY)."""
    before = listed_releases(c)
    if not (REAL or RUNS) or MODE == "upgrade":
        check("c: the release imported before is still listed after the restart", OLD_COMPANION_TAG in before, before)
    status, signing = c.json("GET", "/api/companion-releases/signing-status")
    info("release key with NEODESK_COMPANION_RELEASE_PUBLIC_KEY set", signing)
    seen = 0 if REAL else len(fake_requests())
    status, answer = sync_release(c)
    manifest = answer.get("manifest") or {}
    check(f"c: the console imports {COMPANION_TAG} (new tag, sku neodesk-companion, NeoDesk-Companion file names)",
          status == 201 and answer.get("tag") == COMPANION_TAG and manifest.get("sku") == "neodesk-companion",
          f"HTTP {status} tag {answer.get('tag')} sku {manifest.get('sku')} error {answer.get('error')}")
    names = sorted(a.get("name", "") for a in manifest.get("assets", []))
    check("c: the imported manifest lists the twelve NeoDesk-Companion files",
          len(names) == 12 and all(n.startswith("NeoDesk-Companion-") for n in names), names)
    asked = [] if REAL else fake_requests()[seen:]
    if not REAL:
        check("c: the import read the release from the stand-in for GitHub, without a token",
              any("/releases?per_page=30" in line for line in asked) and not any("auth=yes" in line for line in asked),
              f"{len(asked)} requests, first: {asked[:2]}")
    tags = listed_releases(c)
    if not (REAL or RUNS) or MODE == "upgrade":
        check("c: both releases are listed, the new one first", tags[:2] == [COMPANION_TAG, OLD_COMPANION_TAG], tags)
    else:
        check("c: the published release is listed", tags[:1] == [COMPANION_TAG], tags)
    status, again = sync_release(c, timeout=300)
    check("c: a second import of the same release is refused (409)", status == 409, f"HTTP {status} {again.get('error')}")
    status, _ = c.json("GET", "/api/agent-releases")
    check("the old path /api/agent-releases is gone (console and CLI only)", status == 404, f"HTTP {status}")
    status, setup = c.json("GET", "/api/panel/companion/setup")
    release = setup.get("release") or {}
    check("the Silent install tab offers the MSI of the new release",
          release.get("tag") == COMPANION_TAG and any(p.get("name", "").startswith("NeoDesk-Companion-") and p.get("name", "").endswith("-x64.msi") for p in release.get("packages", [])),
          f"{release} server {setup.get('server')}")
    status, portal = c.json("GET", "/api/portal/installers")
    urls = [i.get("url", "") for i in portal.get("installers", [])]
    check("the download page lists the new release's files under /downloads/companion/",
          portal.get("release") == COMPANION_TAG and urls and all(f"/downloads/companion/{COMPANION_TAG}/NeoDesk-Companion-" in u for u in urls),
          f"release {portal.get('release')} {len(urls)} files, first {urls[:1]}")
    name, digest = companion_asset("windows", "x86_64", "exe")
    for path, what in ((f"/downloads/companion/{COMPANION_TAG}/{name}", "the new download address"),
                       (f"/downloads/generic-agent/{COMPANION_TAG}/{name}", "the old download address /downloads/generic-agent/ (links people saved)"),
                       (f"/downloads/generic-agent/{OLD_COMPANION_TAG}/NeoDesk-Support-0.0.12-x64.exe", "the old address of an old release's file")):
        if OLD_COMPANION_TAG in path and (REAL or RUNS) and MODE != "upgrade":
            continue  # no old release was imported
        status, _, body = fetch(CONSOLE + path)
        ok = status == 200 and (OLD_COMPANION_TAG in path or sha256(body) == digest)
        check(f"{what} serves the file", ok, f"HTTP {status} {len(body)} bytes {path}")
    return portal


def wait_for_releases(code_support, code_join):
    """A server that kept releases from before the restart serves them while
    it looks again; wait until the links name the test releases."""
    def fresh():
        _, support = fetch_json(f"{CONSOLE}/api/onboard/public/{code_support}")
        _, join = fetch_json(f"{CONSOLE}/api/onboard/public/{code_join}")
        s = {d.get("version") for d in support.get("downloads", []) if d.get("os") == "windows"}
        j = {d.get("version") for d in join.get("downloads", [])}
        return s == {COMPANION_TAG.split("-v", 1)[1]} and j == {DESKTOP_TAG.split("-v", 1)[1]}
    return bool(wait_for(fresh, 120, 5))


def support_page(code, label, systems=None):
    """d: what the quick support link hands out, file by file."""
    status, page = fetch_json(f"{CONSOLE}/api/onboard/public/{code}")
    check(f"d: {label}'s page answers as a quick support link", status == 200 and page.get("kind") == "support", f"HTTP {status} {page.get('kind')} {page.get('release_error', '')}")
    files = {}
    version = COMPANION_TAG.split("-v", 1)[1]
    for d in page.get("downloads", []):
        system, arch, fmt = d.get("os"), d.get("arch"), d.get("format")
        if systems and system not in systems:
            continue
        status, headers, body = fetch(CONSOLE + d["url"])
        name = file_name_of(headers)
        want_name, want_sha = companion_asset(system, arch, fmt)
        ok = (status == 200 and name == f"NeoDesk-QuickSupport-{FILE_HOST}-{code}.{fmt}" and want_sha
              and sha256(body) == want_sha and d.get("version") == version)
        check(f"d: {label} hands out the Companion's file for {system} {arch} under the quick support name", ok,
              f"HTTP {status} served as {name}, {len(body)} bytes, is {want_name or 'no Companion file'}: {sha256(body) == want_sha}, version {d.get('version')}")
        files[(system, arch, fmt)] = (name, body)
    wanted = {("windows", "x64", "exe"), ("windows", "arm64", "exe"), ("macos", "arm64", "dmg"), ("macos", "x64", "dmg"),
              ("linux", "x64", "tar.gz"), ("linux", "arm64", "tar.gz")}
    if not systems:
        check("d: the link offers Windows, macOS and Linux, each for x64 and arm64", set(files) == wanted, sorted(files))
    info(f"d: {label}", f"run command {page.get('run_command')} deep link {page.get('deep_link')}")
    return page, files


def invite_page(code, label, system, arch, fmt):
    """a: the invite's page and its package for this system."""
    status, page = fetch_json(f"{CONSOLE}/api/onboard/public/{code}")
    check(f"a: {label}'s page answers as an invite", status == 200 and page.get("kind") == "join", f"HTTP {status} {page.get('kind')} {page.get('release_error', '')}")
    info(f"a: {label} offers", [f"{d.get('os')}/{d.get('arch')}/{d.get('format')} {d.get('version')}" for d in page.get("downloads", [])])
    for d in page.get("downloads", []):
        if (d.get("os"), d.get("arch"), d.get("format")) != (system, arch, fmt):
            continue
        status, headers, body = fetch(CONSOLE + d["url"])
        name = file_name_of(headers)
        want_name, want_sha = desktop_asset(system, arch, fmt)
        check(f"a: {label} hands out NeoDesk Desktop for {system} {arch} under the setup name",
              status == 200 and name == f"NeoDesk-Setup-{FILE_HOST}-{code}.{fmt}" and want_sha and sha256(body) == want_sha,
              f"HTTP {status} served as {name}, {len(body)} bytes, is {want_name}: {sha256(body) == want_sha}, version {d.get('version')}")
        return page, name, body
    check(f"a: {label} offers a package for {system} {arch} {fmt}", False)
    return page, "", b""


def device_of(c, device_id):
    status, answer = c.json("GET", f"/api/devices/{device_id}")
    if status != 200:
        return None
    return answer.get("data") or answer.get("device") or answer


def device_listed(c, device_id):
    status, answer = c.json("GET", "/api/devices")
    devices = (answer.get("data") or {}).get("devices") or answer.get("devices") or []
    return next((d for d in devices if str(d.get("id")) == str(device_id)), None)


def short(value, keys=("id", "hostname", "display_name", "note", "status", "status_tier", "online", "device_type", "platform", "version", "folder_id", "approved", "banned")):
    if not isinstance(value, dict):
        return value
    return {k: value[k] for k in keys if k in value}


def viewer_session(device_id, device_password, label):
    """f: the Viewer in a browser. Returns what viewer.py reports."""
    pw = WORK / f"{label}-device-password"
    pw.write_text(device_password, encoding="utf-8")
    code, out = run([sys.executable, str(HERE / "viewer.py"), CONSOLE, "admin", str(WORK / "admin-password"), str(device_id), str(pw), str(OUT), label], 420)
    (OUT / f"{label}.json").write_text(out, encoding="utf-8")
    try:
        report = json.loads(out.strip().splitlines()[-1])
    except (ValueError, IndexError):
        info(f"{label}: viewer.py", f"exit {code} {out[-600:]}")
        return {}
    info(f"{label}: notes", report.get("notes"))
    info(f"{label}: the page said", report.get("text", "")[:500])
    info(f"{label}: remote sessions in the console during the session", report.get("sessions"))
    return report


def code_limit_pause():
    """The console takes 20 requests with a code per address and minute, and
    the checks of pages and downloads count: wait the minute out before an
    app redeems its code from the same address."""
    time.sleep(62)


# --- timing ----------------------------------------------------------------

# The option the app keeps what the server last said about the device in,
# as JSON; empty once it is approved and the signal server took its key.
# The window's "Waiting for an admin" line reads it.
STANDING = "neodesk-device-standing"
# An approval has to reach the app within this many seconds of Approve.
APPROVED_WITHIN = 10
# How long the timing waits, so slow apps still get a number.
APPROVAL_WATCH = 240


class Until(threading.Thread):
    """Seconds from t0 (monotonic) until test() first holds, tried every
    `every` seconds in a thread of its own; None when it did not within
    `seconds`."""

    def __init__(self, test, t0, seconds, every=1.0):
        super().__init__(daemon=True)
        self.test, self.t0, self.seconds, self.every = test, t0, seconds, every
        self.after = None
        self.start()

    def run(self):
        while time.monotonic() < self.t0 + self.seconds:
            try:
                ok = self.test()
            except Exception:  # noqa: BLE001
                ok = False
            if ok:
                self.after = time.monotonic() - self.t0
                return
            time.sleep(self.every)

    def result(self):
        self.join()
        return self.after


def seconds_text(value, limit=APPROVAL_WATCH):
    return f"{value:.0f} s" if value is not None else f"more than {limit} s"


def key_taken_after(device_id, t0, wait=15):
    """Seconds from t0 until the server took the device's key, or None."""
    if not device_id or KEYS is None:
        return None
    at = wait_for(lambda: KEYS.first(device_id, t0), wait, 1)
    return at - t0 if at else None


def standing_by(read):
    """The app's neodesk-device-standing as read(option) prints it: the
    JSON, "" when it is empty, None when the read failed (a failed read
    prints nothing too, so an empty answer counts only when the app's key
    reads back as this server's)."""
    value = read(STANDING)
    if value.startswith("{"):
        # Since neodeskapp/neodesk#716 the app also keeps there that the
        # server has added it (added_id, added_server); that alone is no
        # waiting
        try:
            if all(k.startswith("added_") for k in json.loads(value)):
                return ""
        except ValueError:
            pass
        return value
    if value == "" and read("key") == server_key():
        return ""
    return None


def standing_clear(value):
    """True when the app's neodesk-device-standing says nothing stands in
    its way: empty, as apps up to NeoDesk Desktop 1.6.0-rc.2 and Companion
    0.0.15 leave it, or only the note which device ID and server the server
    approved (added_id, added_server), which later apps keep. Pending,
    rejected, banned and a refused key all leave other fields."""
    if value == "":
        return True
    if not value or not value.startswith("{"):
        return False
    try:
        fields = json.loads(value)
    except ValueError:
        return False
    return isinstance(fields, dict) and set(fields) <= {"added_id", "added_server"}


def time_approval(prefix, device_id, activate, standing, waiting_in_window=None):
    """Approves the waiting device through activate() and times, from that
    call, (a) the server taking the device's key, so that it is online and
    takes sessions, and (b) the app saying it is approved: its
    neodesk-device-standing clear (standing_clear) and, where the window can be read
    (waiting_in_window() is True or False), the window no longer waiting.
    Checks that (b) comes within APPROVED_WITHIN seconds."""
    # A device that waits: its own enrollment check has answered pending,
    # not only the signal server (an approval before that first check would
    # reach the app with that check, whatever its pace).
    before = wait_for(lambda: (value := standing()) and '"enrollment":"pending"' in value and value, 150, 2) or standing()
    check(f"{prefix}: before Approve the app's {STANDING} says its enrollment waits", bool(before) and '"enrollment":"pending"' in before, before)
    if waiting_in_window:
        check(f"{prefix}: before Approve the window says it waits for an admin", waiting_in_window() is True)
    t0 = time.monotonic()
    if not activate():
        return None
    keys = Until(lambda: KEYS is not None and KEYS.first(device_id, t0), t0, APPROVAL_WATCH, 0.5)
    app = Until(lambda: standing_clear(standing()), t0, APPROVAL_WATCH, 1)
    window = Until(lambda: waiting_in_window() is False, t0, APPROVAL_WATCH, 1) if waiting_in_window else None
    to_app = app.result()
    to_window = window.result() if window else None
    to_online = KEYS.first(device_id, t0) - t0 if keys.result() is not None else None
    if window:
        said = max(to_app, to_window) if to_app is not None and to_window is not None else None
        window_text = f"{seconds_text(to_window)} to the window ({seconds_text(to_app)} to {STANDING} clear)"
    else:
        said = to_app
        window_text = f"{seconds_text(to_app)} to {STANDING} clear, which the window shows (the window itself is not read on this system)"
    info(f"{prefix}: approval", f"{seconds_text(to_online)} to online, {window_text}")
    check(f"{prefix}: the app says it is approved within {APPROVED_WITHIN} s of Approve", said is not None and said <= APPROVED_WITHIN,
          f"{seconds_text(said)}; standing now {standing()!r}")
    return {"online": to_online, "window": to_window, "standing": to_app}


def approve_waiting(c, prefix, device_id, standing, waiting_in_window=None, how=""):
    """The Companion waits in the console's approval list (managed mode);
    approves it the way the console's QR scan does, timed (time_approval)."""
    def pending():
        _, answer = c.json("GET", "/api/enrollment/pending")
        return device_id in json.dumps(answer) and answer

    waiting = wait_for(pending, 150, 3)
    check(f"{prefix}: {how + ', ' if how else ''}the Companion waits for approval in the console (managed mode)", bool(waiting), json.dumps(waiting)[:400] if waiting else "")
    if not waiting:
        return None
    shot(f"{PART}-waiting")

    def activate():
        status, answer = c.json("POST", "/api/companion-pairing/activate", {"device_id": device_id, "display_name": "E2E Companion"})
        check(f"{prefix}: /api/companion-pairing/activate approves the waiting Companion under a name", status == 200 and answer.get("success") is True, f"HTTP {status} {answer}")
        return status == 200

    timing = time_approval(prefix, device_id, activate, standing, waiting_in_window)
    shot(f"{PART}-approved")
    if timing is None:
        return None
    listed = wait_for(lambda: device_listed(c, device_id), 60, 3)
    check(f"{prefix}: the Companion is in the device list under the name it was approved with", bool(listed) and "E2E Companion" in json.dumps(listed), short(listed))
    info(f"{prefix}: the device as the console shows it", short(device_of(c, device_id)))
    _, still = c.json("GET", "/api/enrollment/pending")
    check(f"{prefix}: it no longer waits for approval", device_id not in json.dumps(still))
    return timing


def companion_file(portal, system, arch, ext, what):
    """The Companion's file for a system as the console's download page
    serves it from the imported release, checked against the manifest."""
    name, digest = companion_asset(system, arch, ext)
    url = next((i["url"] for i in portal.get("installers", []) if i.get("url", "").endswith("/" + name)), "") if name else ""
    url = url or (f"{CONSOLE}/downloads/companion/{COMPANION_TAG}/{name}" if name else "")
    status, _, body = fetch(url) if url else (0, None, b"")
    ok = status == 200 and sha256(body) == digest
    check(f"b: the console serves the Companion's {what} from the imported release", ok, f"HTTP {status} {url}")
    if not ok:
        return None
    file = WORK / name
    file.write_bytes(body)
    return file


# --- Windows -------------------------------------------------------------

PF = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
# The device audit file the Wazuh agent reads (hbb_common audit/file.rs): in
# the 64-bit Program Files
AUDIT_FILE = Path(os.environ.get("ProgramW6432") or os.environ.get("ProgramFiles", r"C:\Program Files")) / "NeoDesk Audit" / "device-audit.json"
# Where it was before neodeskapp/neodesk-client#270's re-check: a folder there
# must be left alone
OLD_AUDIT_DIR = Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "NeoDesk Audit"
# The checks of the device audit file fail for a build without it only when asked
REQUIRE_DEVICE_AUDIT = os.environ.get("E2E_REQUIRE_DEVICE_AUDIT", "") == "1"


def tree_of(path):
    """Every file under `path` with its bytes, to tell that nothing was touched."""
    p = Path(path)
    if not p.exists():
        return None
    return sorted((str(f.relative_to(p)), f.read_bytes()) for f in p.rglob("*") if f.is_file())


def server_log_text():
    folder = Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "NeoDesk Desktop" / "log" / "server"
    return "".join(f.read_text("utf-8", "replace") for f in sorted(folder.glob("*.log"))) if folder.is_dir() else ""


def audit_lines():
    """The device audit file's lines as JSON objects; a line that isn't JSON comes back as None."""
    try:
        text = AUDIT_FILE.read_text("utf-8")
    except OSError:
        return []
    out = []
    for line in text.splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            out.append(None)
    return out


def audit_of(lines, kind):
    """The audit lines of one event type."""
    return [l for l in lines if l and l.get("neodesk", {}).get("event", {}).get("type") == kind]


def audit_text():
    try:
        return AUDIT_FILE.read_text("utf-8", "replace")
    except OSError:
        return ""


def acl_of(path):
    """Owner, whether the list is protected, and its entries as identity|rights|type|inherited."""
    out = ps(f"$a = Get-Acl -LiteralPath '{path}'; $a.Owner; $a.AreAccessRulesProtected; "
             "$a.Access | ForEach-Object { \"$($_.IdentityReference.Value)|$($_.FileSystemRights)|$($_.AccessControlType)|$($_.IsInherited)\" }")
    lines = [l.strip() for l in out.splitlines() if l.strip()]
    return (lines[0] if lines else ""), (len(lines) > 1 and lines[1] == "True"), sorted(lines[2:])


def audit_type(l):
    return (l or {}).get("neodesk", {}).get("event", {}).get("type")


def device_audit_windows(folder, device_id):
    """w: the device audit file of the build under test (neodeskapp/neodesk-client#270)."""
    audit_dir = AUDIT_FILE.parent
    forged = b'{"integration":"neodesk","neodesk":{"forged":true}}\n'
    # A folder at the old ProgramData path, where every user may create one:
    # the app must not use or touch it
    OLD_AUDIT_DIR.mkdir(parents=True, exist_ok=True)
    (OLD_AUDIT_DIR / "device-audit.json").write_bytes(forged)
    old_before = tree_of(OLD_AUDIT_DIR)
    # A wrong folder at the new path, made by an administrator (inherited
    # rights, not the app's): the app writes nothing, changes nothing and says why
    audit_dir.mkdir(parents=True, exist_ok=True)
    AUDIT_FILE.write_bytes(forged)
    # An elevated runner account owns what it makes; the folder must be
    # owned by Administrators so only its rights are wrong
    code, out = run(["icacls", str(audit_dir), "/setowner", "*S-1-5-32-544"], 60)
    info("w: icacls /setowner Administrators on the planted folder", f"exit {code} {out.strip()[-200:]}")
    planted_acl = acl_of(audit_dir)
    check("w: the planted folder is owned by Administrators", planted_acl[0] == "BUILTIN\\Administrators", planted_acl[0])
    planted_before = tree_of(audit_dir)
    info("w: neodesk.exe --option nd-audit-file Y", cli(folder, "--option", "nd-audit-file", "Y"))
    said = wait_for(lambda: "audit file unavailable: wrong_rights" in server_log_text(), 60, 3)
    time.sleep(10)
    check("w: a wrong folder at the path is left exactly as it was and nothing is written",
          tree_of(audit_dir) == planted_before and acl_of(audit_dir) == planted_acl
          and not [p for p in audit_dir.parent.glob("NeoDesk Audit.untrusted-*")], str(tree_of(audit_dir))[:300])
    check("w: the app says why: audit file unavailable: wrong_rights", bool(said),
          [l for l in server_log_text().splitlines() if "device audit" in l][-3:])
    # The administrator removes it; the app looks again within a minute
    shutil.rmtree(audit_dir)
    first = wait_for(lambda: [l for l in audit_lines() if audit_type(l) == "client.audit_changed"], 120, 5)
    owner, protected, entries = acl_of(audit_dir)
    info("w: the folder's owner and rights", f"{owner} protected={protected} {entries}")
    check("w: the folder belongs to Administrators, its list is protected and grants SYSTEM and Administrators only",
          owner == "BUILTIN\\Administrators" and protected and entries == [
              "BUILTIN\\Administrators|FullControl|Allow|False",
              "NT AUTHORITY\\SYSTEM|FullControl|Allow|False",
          ], f"{owner} {protected} {entries}")
    lines = audit_lines()
    check("w: the trail starts with switching on, in a fresh file",
          bool(first) and lines and audit_type(lines[0]) == "client.audit_changed"
          and lines[0]["neodesk"]["change"]["new"] == "on" and forged.decode().strip() not in AUDIT_FILE.read_text("utf-8"),
          json.dumps(lines[:2])[:400])
    check("w: the folder at the old ProgramData path is untouched", tree_of(OLD_AUDIT_DIR) == old_before)
    baseline = len(lines)

    password = f"Nd-e2e-{random.randrange(10**6, 10**7)}"
    cli(folder, "--password", password)
    changed = wait_for(lambda: [l for l in audit_lines()[baseline:] if audit_type(l) == "client.unattended_changed"
                                and l["neodesk"].get("change", {}).get("setting") == "permanent_password"], 30, 2)
    check("w: the permanent password's change is written, without it",
          bool(changed) and password not in audit_text(), json.dumps(changed)[:400])

    viewer = subprocess.Popen([str(folder / "neodesk.exe"), "--connect", device_id, "--password", password])
    cm = wait_for(lambda: [p for p in processes() if "--cm" in p], 60, 3)
    time.sleep(12)
    check("w: NeoDesk Desktop --connect opens a session", bool(cm), cm)
    kill_tree(viewer.pid)
    for line in processes():
        if "--connect" in line or "--cm" in line:
            kill_tree(line.split("/", 1)[0])
    ended = wait_for(lambda: [l for l in audit_lines()[baseline:] if audit_type(l) == "client.session.ended"], 60, 3)
    new = audit_lines()[baseline:]
    info("w: the lines after the baseline", json.dumps(new)[-4000:])
    check("w: every line is whole JSON from the device", all(l and l.get("integration") == "neodesk"
          and l["neodesk"]["event"].get("origin") == "device" for l in audit_lines()))
    started = [l for l in new if audit_type(l) == "client.session.started"]
    s = (started[-1]["neodesk"].get("session") if started else None) or {}
    ev = (started[-1]["neodesk"].get("event") if started else None) or {}
    check("w: the start: remote, permanent password, unattended, through the server, seen by the service",
          s.get("kind") == "remote" and s.get("auth") == "permanent_password" and s.get("unattended") == "yes"
          and s.get("route") in ("relay", "p2p") and str(s.get("rendezvous_server", "")).startswith("127.0.0.1")
          and ev.get("observed_by") == "service", json.dumps(started[-1:])[:600])
    check("w: the start names the peer as it claimed itself and the address it came from",
          s.get("from_id") == device_id and bool(s.get("from_ip")), json.dumps(s))
    e = ended[-1]["neodesk"] if ended else {}
    check("w: the end has the same session and a duration above zero",
          bool(ended) and e.get("session", {}).get("id") == s.get("id") and isinstance(e.get("session", {}).get("duration_s"), int)
          and e["session"]["duration_s"] > 0, json.dumps(e)[:600])
    check("w: no line holds the password", password not in audit_text())

    # The service restarts with the file on: its stop and start lines
    mark = len(audit_lines())
    info("w: Restart-Service", ps("Restart-Service -Name 'NeoDesk Desktop' -Force; (Get-Service -Name 'NeoDesk Desktop').Status", 180))
    restarted = wait_for(lambda: [l for l in audit_lines()[mark:] if audit_type(l) == "client.service.started"], 90, 3)
    kinds = [audit_type(l) for l in audit_lines()[mark:]]
    check("w: a service restart writes its stop and then its start",
          bool(restarted) and "client.service.stopped" in kinds
          and kinds.index("client.service.stopped") < kinds.index("client.service.started"), kinds)

    info("w: neodesk.exe --option nd-audit-file N", cli(folder, "--option", "nd-audit-file", "N"))
    def switched_off():
        lines = audit_lines()
        last = (lines[-1] if lines else None) or {}
        return last if last.get("neodesk", {}).get("change", {}).get("new") == "off" else None
    off = wait_for(switched_off, 30, 2)
    count = len(audit_lines())
    # Nothing follows "off": not the service, not a session
    viewer = subprocess.Popen([str(folder / "neodesk.exe"), "--connect", device_id, "--password", password])
    time.sleep(10)
    kill_tree(viewer.pid)
    for line in processes():
        if "--connect" in line or "--cm" in line:
            kill_tree(line.split("/", 1)[0])
    time.sleep(8)
    check("w: switching off is the last line and nothing follows it",
          bool(off) and len(audit_lines()) == count, json.dumps(audit_lines()[count - 1:])[:600])
    return password


def ps(script, timeout=120):
    return run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], timeout)[1].strip()


def shot(name):
    if WINDOWS:
        ps("Add-Type -AssemblyName System.Windows.Forms, System.Drawing; "
           "$b = [System.Windows.Forms.SystemInformation]::VirtualScreen; "
           "$bmp = New-Object System.Drawing.Bitmap $b.Width, $b.Height; "
           "$g = [System.Drawing.Graphics]::FromImage($bmp); "
           "$g.CopyFromScreen($b.Left, $b.Top, 0, 0, $bmp.Size); "
           f"$bmp.Save('{OUT / (name + '.png')}', [System.Drawing.Imaging.ImageFormat]::Png)", 60)
    elif MAC:
        run(["screencapture", "-x", str(OUT / f"{name}.png")], 60)
    else:
        run(["import", "-display", ":77", "-window", "root", str(OUT / f"{name}.png")], 60)


def service(name):
    return ps(f"(Get-Service -Name '{name}' -ErrorAction SilentlyContinue).Status")


def windows():
    return ps("Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowTitle -and ($_.ProcessName -like 'neodesk*') } | "
              "ForEach-Object { \"$($_.ProcessName):$($_.MainWindowTitle)\" }").splitlines()


def processes():
    return ps("Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object { $_.Name -like 'neodesk*' -and $_.Name -notlike 'neodesk-server*' } | "
              "ForEach-Object { \"$($_.ProcessId)/s$($_.SessionId) $($_.CommandLine)\" }").splitlines()


def cli(folder, *args, timeout=60):
    code, out = run([str(Path(folder) / "neodesk.exe"), *args], timeout)
    lines = [line.strip() for line in out.splitlines() if line.strip()]
    return lines[-1] if lines else ""


def ui(action, title, name="", text="", index=0, x=None, y=None):
    cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(HERE / "ui.ps1"), "-Action", action, "-Title", title]
    if name:
        cmd += ["-Name", name]
    if text:
        cmd += ["-Text", text]
    if index:
        cmd += ["-Index", str(index)]
    if x is not None:
        cmd += ["-X", str(x), "-Y", str(y)]
    return run(cmd, 90)


def ui_dump(title, file):
    """The window's elements as accessibility names them, kept as a file."""
    code, out = ui("dump", title)
    (OUT / file).write_text(out, encoding="utf-8")
    names = []
    for line in out.splitlines()[1:]:
        parts = line.split("\t")
        if len(parts) >= 2 and parts[1].strip() and parts[1] not in names:
            names.append(parts[1].strip()[:80])
    info(f"window {title!r} as accessibility reads it ({file})", f"{len(names)} texts: {names[:60]}")
    return names


def ui_click(title, name, x, y):
    """Clicks the element of that name, or the place it has in the window
    when accessibility does not name it."""
    code, out = ui("click", title, name)
    if code != 0:
        code, out2 = ui("clickat", title, x=x, y=y)
        out = out.strip() + " / " + out2
    return " ".join(out.split())


def kill_tree(pid):
    run(["taskkill", "/PID", str(pid), "/T", "/F"], 30)


def win_desktop(c, invite, label):
    """a on Windows: the invite's setup file installs NeoDesk Desktop, which
    joins; then f: a session from Desktop and one from the Viewer."""
    code = invite["code"]
    page, name, body = invite_page(code, label, "windows", "x64", "exe")
    if not body:
        return
    setup = WORK / name
    setup.write_bytes(body)
    code_limit_pause()
    exit_code, out = run([str(setup), "--silent-install"], 420)
    info("a: setup file --silent-install", f"exit {exit_code} {out[-300:]}")
    folder = PF / "NeoDesk Desktop"
    check("a: the setup file installs NeoDesk Desktop with its service",
          bool(wait_for(lambda: service("NeoDesk Desktop") == "Running", 90, 3)) and (folder / "neodesk.exe").exists(),
          f"service {service('NeoDesk Desktop')}")
    time.sleep(8)
    device_id = cli(folder, "--get-id")
    info("a: this computer's ID", device_id)
    listed = device_listed(c, device_id)
    info("a: in the device list right after the silent install", short(listed))
    if not listed:
        # A silent install hands the invite to nobody; the installed app joins with it.
        exit_code, out = run([str(folder / "neodesk.exe"), "--join", invite["link"]], 180)
        info("a: neodesk.exe --join <invite link>", f"exit {exit_code} {out.strip()[-400:]}")
    listed = wait_for(lambda: device_listed(c, device_id), 60, 3)
    check("a: the computer shows up in the console's device list", bool(listed), short(listed))
    device = device_of(c, device_id)
    info("a: the device as the console shows it", short(device))
    rendezvous, key, api = cli(folder, "--option", "custom-rendezvous-server"), cli(folder, "--option", "key"), cli(folder, "--option", "api-server")
    check("a: the app took the server from the invite (ID server, key)",
          rendezvous.startswith("127.0.0.1") and key == server_key(), f"ID server {rendezvous} API {api} key matches: {key == server_key()}")
    check("a: the server sees the computer online", online(device_id), short(peer(device_id), ("id", "last_online", "status", "hostname")))
    status, detail = c.json("GET", f"/api/onboard/invites/{invite['invite']['id']}")
    used = detail.get("invite") or {}
    check("a: the invite is used up and names the computer", used.get("uses_left") == 0 and device_id in json.dumps(detail), f"HTTP {status} uses left {used.get('uses_left')}")
    subprocess.Popen([str(folder / "neodesk.exe")])
    time.sleep(15)
    titles = windows()
    check("a: the installed app's window says NeoDesk Desktop", any("NeoDesk Desktop" in t for t in titles), titles)
    shot(f"{label.replace(' ', '-')}-desktop-joined")
    ui_dump("NeoDesk Desktop", "ui-desktop-joined.txt")

    with section("f: a session from NeoDesk Desktop"):
        password = f"Nd-e2e-{random.randrange(10**6, 10**7)}"
        info("f: neodesk.exe --password", cli(folder, "--password", password))
        _, before = c.json("GET", f"/api/devices/{device_id}/connection-sessions")
        mark = (OUT / "server-new.log").stat().st_size if (OUT / "server-new.log").exists() else 0
        viewer = subprocess.Popen([str(folder / "neodesk.exe"), "--connect", device_id, "--password", password])
        cm = wait_for(lambda: [p for p in processes() if "--cm" in p], 60, 3)
        time.sleep(12)
        titles = windows()
        info("f: windows during the session", titles)
        info("f: processes during the session", processes())
        shot("desktop-session")
        _, live = c.json("GET", "/api/remote/sessions")
        _, after = c.json("GET", f"/api/devices/{device_id}/connection-sessions")
        info("f: the console's remote sessions during the session", live)
        info("f: the device's connection sessions before", json.dumps(before)[:300])
        info("f: the device's connection sessions after", json.dumps(after)[:700])
        log = (OUT / "server-new.log").read_bytes()[mark:].decode("utf-8", "replace")
        lines = [line for line in log.splitlines() if device_id in line or "relay" in line.lower() or "punch" in line.lower()]
        info("f: server log during the session", lines[-12:])
        check("f: NeoDesk Desktop --connect opens a session: the computer shows its connection window", bool(cm), cm)
        check("f: the remote window of NeoDesk Desktop is open", any(device_id in t for t in titles), titles)
        check("f: the server recorded the session for the device", json.dumps(after) != json.dumps(before), json.dumps(after)[:300])
        remote_title = next((t.split(":", 1)[1] for t in titles if device_id in t), "")
        texts = ui_dump(remote_title, "ui-desktop-session.txt") if remote_title else []
        check("f: the remote window shows no connection error", bool(cm) and not any("error" in t.lower() or "failed" in t.lower() for t in texts), texts[:8])
        kill_tree(viewer.pid)
        for line in processes():
            if "--connect" in line or "--cm" in line:
                kill_tree(line.split("/", 1)[0])
        time.sleep(5)

    with section("f: a session from the Viewer"):
        password = f"Nd-e2e-{random.randrange(10**6, 10**7)}"
        cli(folder, "--password", password)
        _, before = c.json("GET", f"/api/devices/{device_id}/connection-sessions")
        report = viewer_session(device_id, password, "viewer-desktop")
        _, after = c.json("GET", f"/api/devices/{device_id}/connection-sessions")
        check("f: /remote loads", report.get("loaded"))
        check("f: the Viewer signs in", report.get("signed_in"))
        check("f: the Viewer asks for the device password", report.get("password_asked"))
        check("f: the Viewer shows the computer's screen", report.get("frame"), report.get("notes", [])[-3:])
        info("f: the device's connection sessions after the Viewer", json.dumps(after)[:700])
        check("f: the server recorded the Viewer's session for the device", "panel-web-remote" in json.dumps(after) and json.dumps(after) != json.dumps(before))
        shot("viewer-desktop-target")

    if KX:
        with section("k: key exchange versions with the old release on the computer"):
            kx_old_device(c, folder, device_id)

    with section("g: paused connections show as paused (neodeskapp/neodesk#433)"):
        # The invite hands out the release; the pause needs the build of desktop_run
        setups = sorted(Path(os.environ.get("RUN_DESKTOP", "")).glob("neodesk-*.exe")) if os.environ.get("RUN_DESKTOP") else []
        if setups:
            exit_code, out = run([str(setups[0]), "--silent-install"], 420)
            info("g: the Desktop of desktop_run installed over it", f"{setups[0].name} exit {exit_code} {out[-200:]}")
            wait_for(lambda: service("NeoDesk Desktop") == "Running", 90, 3)
            back = wait_for(lambda: (peer(device_id) or {}).get("live_online") is True, 120, 3)
            check("g: online again with the build of desktop_run", bool(back), short(peer(device_id), ("id", "live_online", "version", "last_online")))
            time.sleep(20)
        info("g: neodesk.exe --option stop-service Y", cli(folder, "--option", "stop-service", "Y"))
        paused = wait_for(lambda: (peer(device_id) or {}).get("paused") is True and peer(device_id), 90, 3)
        check("g: paused, the server says paused and not online", bool(paused) and paused.get("live_online") is False,
              short(peer(device_id), ("id", "live_online", "paused", "status_text", "last_online")))
        listed = device_of(c, device_id)
        check("g: paused, the console's device says paused", bool(listed) and listed.get("paused") is True and not listed.get("no_signal"),
              short(listed, ("id", "online", "paused", "no_signal", "last_online")))
        time.sleep(40)
        still = peer(device_id) or {}
        check("g: still paused after its next heartbeats", still.get("paused") is True and still.get("live_online") is False,
              short(still, ("id", "live_online", "paused", "status_text", "last_online")))
        info("g: neodesk.exe --option stop-service N", cli(folder, "--option", "stop-service", "N"))
        back = wait_for(lambda: (peer(device_id) or {}).get("live_online") is True and peer(device_id), 120, 3)
        check("g: Accept connections, online again and not paused", bool(back) and not back.get("paused"),
              short(peer(device_id), ("id", "live_online", "paused", "status_text", "last_online")))

    # The build under test has the device audit file (neodeskapp/neodesk-client#270):
    # one without it fails here, it isn't skipped
    if setups:
        with section("w: the device audit file of the build under test"):
            knows_audit = any(b"nd-audit-file" in f.read_bytes() for f in [folder / "neodesk.exe", *folder.glob("*.dll")])
            if knows_audit:
                device_audit_windows(folder, device_id)
            elif REQUIRE_DEVICE_AUDIT:
                check("w: the build under test has the device audit file", False)
            else:
                info("w: the build under test has no device audit file; not required")

    # The build under test refuses its permanent password when the server
    # switches unattended access off (neodeskapp/neodesk#1017); a build
    # without it fails here, it isn't skipped
    if setups and (folder / "neodesk.exe").exists():
        with section("v: unattended access off in the server's policy (neodeskapp/neodesk#1017)"):
            knows_ua = any(b"nd-unattended-access" in f.read_bytes() for f in [folder / "neodesk.exe", *folder.glob("*.dll")])
            if check("v: the build under test knows the server's unattended access", knows_ua):
                info("v: neodesk.exe --option nd-audit-file Y", cli(folder, "--option", "nd-audit-file", "Y"))
                time.sleep(10)
                unattended_policy(c, device_id, lambda p: info("v: neodesk.exe --password", cli(folder, "--password", p)), folder)

    if KX:
        with section("k: key exchange versions with the new build on the computer"):
            time.sleep(15)
            kx_new_device(c, folder, device_id)


# --- unattended access off in the server's policy (neodeskapp/neodesk#1017) ---

UA_NOTED = "The server's unattended access for this device: {}"
UA_REFUSED = "The permanent password was not tried: the server switched unattended access off"


def ua_log_text():
    """The computer's own log (the Windows service's)."""
    return server_log_text()


def ua_audit_starts():
    """The auth of every session start in the device audit file, oldest first."""
    lines = audit_lines()
    return [((l["neodesk"].get("session") or {}).get("auth")) for l in lines if audit_type(l) == "client.session.started"]


def ua_wait_noted(state, since):
    """Waits for the computer to take the server's decision from a sealed
    heartbeat (its log line), at most five minutes."""
    want = UA_NOTED.format(state)
    seen = wait_for(lambda: want in ua_log_text()[since:], 300, 5)
    check(f"v: the computer took unattended access {state} from the server's sealed answer", bool(seen),
          [l for l in ua_log_text().splitlines() if "unattended access for this device" in l][-3:])
    return bool(seen)


def ua_viewer(device_id, password, label, gets_in):
    """A session from the Viewer with the permanent password: whether it
    shows the screen, and how the computer's audit file says it got in."""
    log_mark, starts = len(ua_log_text()), len(ua_audit_starts())
    report = viewer_session(device_id, password, f"ua-{label}")
    time.sleep(5)
    new = ua_audit_starts()[starts:]
    refused = UA_REFUSED in ua_log_text()[log_mark:]
    if gets_in:
        check(f"v: {label}: the Viewer gets in by the permanent password", bool(report.get("frame")) and "permanent_password" in new,
              f"frame {report.get('frame')} starts {new} {report.get('notes', [])[-3:]}")
    else:
        check(f"v: {label}: the permanent password lets the Viewer in no more", not report.get("frame") and "permanent_password" not in new,
              f"frame {report.get('frame')} starts {new} {report.get('notes', [])[-3:]}")
        check(f"v: {label}: the computer's log says why", refused,
              [l for l in ua_log_text().splitlines() if "permanent password" in l.lower()][-3:])


# The connection window's button that lets the caller in: with the scam
# warning "I understand, allow", else "Allow" (older builds "Accept")
UA_ALLOW_BUTTONS = ("I understand, allow", "Allow", "Accept")


def ua_click_accept(seconds=60):
    """Clicks the connection window's allow button: the person at the
    computer lets the caller in."""
    t0 = time.monotonic()
    seen = {}
    while time.monotonic() - t0 < seconds:
        for w in windows():
            title = w.split(":", 1)[1] if ":" in w else ""
            if not title:
                continue
            code, out = ui("dump", title)
            seen[title] = [l.split("\t")[1] for l in out.splitlines()[1:] if len(l.split("\t")) > 1][:40]
            button = next((b for b in UA_ALLOW_BUTTONS if f"\t{b}\t" in out), None)
            if button:
                code, out = ui("click", title, button)
                info(f"v: the person clicks {button}", f"{title}: {' '.join(out.split())[:160]}")
                if code == 0:
                    return True
        time.sleep(3)
    info("v: no allow button in the windows", seen)
    return False


def ua_app_accept(folder, device_id, password, label):
    """Windows: NeoDesk Desktop --connect with the permanent password is
    refused and told why; connecting again without a password, as the
    refusal says, the person clicks Allow and the caller is in."""
    starts = len(ua_audit_starts())

    def end_sessions():
        for line in processes():
            if "--connect" in line or "--cm" in line:
                kill_tree(line.split("/", 1)[0])
        time.sleep(5)

    viewer = subprocess.Popen([str(folder / "neodesk.exe"), "--connect", device_id, "--password", password])
    try:
        time.sleep(15)
        check(f"v: {label}: the permanent password doesn't let the app in", "permanent_password" not in ua_audit_starts()[starts:],
              ua_audit_starts()[starts:])
        title = next((w.split(":", 1)[1] for w in windows() if device_id in w), "")
        _, dump = ui("dump", title) if title else (1, "")
        (OUT / f"ui-ua-{label.replace(' ', '-')}.txt").write_text(dump, encoding="utf-8")
        said = "takes no permanent password" in dump
        if not said:
            # Some dialogs don't name their text for accessibility: the
            # computer's log then says what it answered
            said = "The permanent password was not tried" in ua_log_text()
        check(f"v: {label}: the app says why, or the computer logs the refusal", said,
              " ".join(dump.split())[:400])
        shot(f"ua-{label.replace(' ', '-')}-refused")
    finally:
        kill_tree(viewer.pid)
        end_sessions()
    viewer = subprocess.Popen([str(folder / "neodesk.exe"), "--connect", device_id])
    try:
        cm = wait_for(lambda: [p for p in processes() if "--cm" in p], 60, 3)
        time.sleep(8)
        clicked = ua_click_accept()
        shot(f"ua-{label.replace(' ', '-')}")
        let_in = wait_for(lambda: "click" in ua_audit_starts()[starts:], 30, 2)
        check(f"v: {label}: without a password the person's Allow lets the caller in", bool(cm) and clicked and bool(let_in),
              f"cm {bool(cm)} clicked {clicked} starts {ua_audit_starts()[starts:]}")
    finally:
        kill_tree(viewer.pid)
        end_sessions()


# The computer's line when it ends such sessions (neodeskapp/neodesk#1040)
UA_ENDING = "The server switched unattended access off: ending"
# What the caller is told, as the app's box shows it
UA_ENDED_TEXT = "switched unattended access off"


def ua_open_session_ends(folder, device_id, password, rule):
    """v: a session the permanent password let in, still open when the
    server switches unattended access off, ends: the computer's log says
    so, the device audit file writes its end with the reason policy, and
    the caller's box says why (neodeskapp/neodesk#1040). Switches the
    access rule on again."""
    lines = audit_lines()
    starts, ends = len(ua_audit_starts()), len(audit_of(lines, "client.session.ended"))
    viewer = subprocess.Popen([str(folder / "neodesk.exe"), "--connect", device_id, "--password", password])
    try:
        got_in = wait_for(lambda: "permanent_password" in ua_audit_starts()[starts:], 90, 3)
        check("v: open session: the app gets in by the permanent password", bool(got_in), ua_audit_starts()[starts:])
        if not got_in:
            return
        time.sleep(5)
        mark = len(ua_log_text())
        t0 = time.monotonic()
        rule(False)
        ended = wait_for(lambda: UA_ENDING in ua_log_text()[mark:], 300, 3)
        check("v: open session: the computer ends the session the permanent password let in", bool(ended),
              [l for l in ua_log_text()[mark:].splitlines() if "unattended access" in l][-4:])
        if ended:
            info("v: open session: ended after", f"{time.monotonic() - t0:.0f} s")
        reasons = wait_for(lambda: [(l["neodesk"].get("event") or {}).get("reason")
                                    for l in audit_of(audit_lines(), "client.session.ended")[ends:]] or None, 30, 3) or []
        check("v: open session: the device audit file writes its end with the reason policy", "policy" in reasons, reasons)
        said = None
        for _ in range(10):
            for w in windows():
                title = w.split(":", 1)[1] if ":" in w else ""
                if device_id in title:
                    _, dump = ui("dump", title)
                    (OUT / "ui-ua-open-session-ended.txt").write_text(dump, encoding="utf-8")
                    if UA_ENDED_TEXT in dump:
                        said = title
            if said:
                break
            time.sleep(3)
        shot("ua-open-session-ended")
        check("v: open session: the caller's box says unattended access was switched off", bool(said), windows())
    finally:
        kill_tree(viewer.pid)
        for line in processes():
            if "--connect" in line or "--cm" in line:
                kill_tree(line.split("/", 1)[0])
        mark = len(ua_log_text())
        rule(True)
        ua_wait_noted("on", mark)


def ua_device_token(device_id):
    """The device token NeoDesk Desktop keeps for its server (a LocalConfig
    option in a _local.toml of the service's profiles), for the device's
    own requests; "" when none is found. Never logged: the logs are public."""
    roots = [Path(os.environ.get("APPDATA", "")), Path(os.environ.get("ProgramData", r"C:\ProgramData")),
             Path(r"C:\Windows\ServiceProfiles\LocalService\AppData\Roaming"),
             Path(r"C:\Windows\System32\config\systemprofile\AppData\Roaming")]
    for root in roots:
        for file in sorted(root.glob("NeoDesk*/config/*_local.toml")) if root.is_dir() else []:
            try:
                text = file.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            values = dict(re.findall(r"""^\s*['"]?(neodesk-device-token(?:-id)?)['"]?\s*=\s*['"]([^'"]*)['"]""", text, re.M))
            if values.get("neodesk-device-token") and values.get("neodesk-device-token-id", device_id) == device_id:
                return values["neodesk-device-token"]
    return ""


def ua_own_password_report(device_id, password):
    """Round 2 of neodeskapp/neodesk#1017: the device's own password report
    (POST /api/devices/self/access-policy with password_set, what older
    clients send) makes an access-policy row with unattended access off, but
    no administrator saved it: the server says nothing, and the permanent
    password still lets the Viewer in."""
    token = ua_device_token(device_id)
    if not check("v: the harness finds the device's token for its own password report", bool(token)):
        return
    status, answer = fetch_json(API + "/api/devices/self/access-policy", method="POST",
                                body={"device_id": device_id, "device_token": token, "password_set": True})
    check("v: the device reports that it keeps a permanent password", status in (200, 204), f"HTTP {status} {json.dumps(answer)[:200]}")
    _, policy = api_json("GET", f"/api/peers/{device_id}/access-policy")
    info("v: the access policy after the device's own report", json.dumps(policy)[:300])
    mark = len(ua_log_text())
    # A few heartbeats (every 15 s): a server that took the row for a rule
    # would answer "off" within them
    time.sleep(75)
    lines = [l for l in ua_log_text()[mark:].splitlines() if "unattended access for this device" in l]
    check("v: own password report only: the computer takes no decision from it", not lines, lines[-3:])
    ua_viewer(device_id, password, "own password report only", gets_in=True)


def unattended_policy(c, device_id, set_password, folder=None):
    """v: the server's access policy switches unattended access off, first
    by the device's access rule, then by the organization's connection mode
    "Ask always"; each time the permanent password lets nobody in, the
    person's Accept does (Windows), and switched on again the permanent
    password works. The computer runs the build under test, with the device
    audit file on."""
    password = f"Nd-e2e-{random.randrange(10**6, 10**7)}"
    set_password(password)

    def rule(on):
        status, answer = api_json("PUT", f"/api/peers/{device_id}/access-policy", {"unattended_enabled": on})
        check(f"v: the access rule's unattended access {'on' if on else 'off'}", status == 200, f"HTTP {status} {json.dumps(answer)[:200]}")

    try:
        ua_own_password_report(device_id, password)
        mark = len(ua_log_text())
        rule(False)
        if ua_wait_noted("off", mark):
            ua_viewer(device_id, password, "access rule off", gets_in=False)
            if folder:
                ua_app_accept(folder, device_id, password, "access rule off")
        mark = len(ua_log_text())
        rule(True)
        if ua_wait_noted("on", mark):
            ua_viewer(device_id, password, "access rule on", gets_in=True)
            if folder:
                ua_open_session_ends(folder, device_id, password, rule)

        status, org = api_json("POST", "/api/org", {"name": "E2E unattended", "slug": f"e2e-unattended-{random.randrange(10**6)}"})
        org_id = (org or {}).get("id") or (org or {}).get("ID")
        check("v: an organization for the device", status == 201 and bool(org_id), f"HTTP {status} {json.dumps(org)[:200]}")
        if not org_id:
            return
        status, answer = api_json("POST", f"/api/org/{org_id}/devices", {"device_id": device_id})
        check("v: the device joins the organization", status in (200, 201), f"HTTP {status} {json.dumps(answer)[:200]}")

        def mode(value):
            status, answer = api_json("PUT", f"/api/org/{org_id}/policy/connection", {"mode": value})
            check(f"v: the organization's connection mode {value}", status == 200, f"HTTP {status} {json.dumps(answer)[:200]}")

        mark = len(ua_log_text())
        mode("ask_always")
        if ua_wait_noted("off", mark):
            ua_viewer(device_id, password, "ask always", gets_in=False)
            if folder:
                ua_app_accept(folder, device_id, password, "ask always")
        mark = len(ua_log_text())
        mode("unattended")
        if ua_wait_noted("on", mark):
            ua_viewer(device_id, password, "unattended mode", gets_in=True)
    finally:
        info("v: the computer's lines about it", [l for l in ua_log_text().splitlines()
                                                   if "unattended access" in l or "permanent password" in l.lower()][-12:])


# --- key exchange versions (neodeskapp/neodesk#728) ---------------------------

KX_LINE = r"key exchange version|Secure TCP established"


def kx_log_lines(limit=60):
    """The lines every app and the server under test wrote about key
    exchange versions, from every folder the apps log to."""
    roots = [Path(os.environ.get("APPDATA", "")), Path(os.environ.get("ProgramData", r"C:\ProgramData")),
             Path(r"C:\Windows\ServiceProfiles\LocalService\AppData\Roaming"),
             Path(r"C:\Windows\System32\config\systemprofile\AppData\Roaming")]
    lines = []
    for root in roots:
        for file in sorted(root.glob("*/log/**/*")) if root.is_dir() else []:
            try:
                if file.is_file():
                    lines += [f"{file.parent.name}: {line.strip()[:240]}" for line in
                              file.read_text(encoding="utf-8", errors="replace").splitlines() if re.search(KX_LINE, line)]
            except OSError:
                continue
    return lines[-limit:]


def kx_server_lines(limit=20):
    log = OUT / "server-new.log"
    if not log.exists():
        return []
    return [line for line in log.read_text(encoding="utf-8", errors="replace").splitlines() if re.search(KX_LINE, line)][-limit:]


def kx_session(exe, device_id, password, label):
    """A session from the program exe to the computer: whether the computer
    opened its connection window and the remote window opened, and the
    key exchange lines written meanwhile."""
    before = set(kx_log_lines(400))
    viewer = subprocess.Popen([str(exe), "--connect", device_id, "--password", password])
    cm = wait_for(lambda: [p for p in processes() if "--cm" in p], 60, 3)
    time.sleep(12)
    titles = windows()
    shot(f"kx-{label}")
    lines = [line for line in kx_log_lines(400) if line not in before]
    info(f"k: {label}: key exchange lines", lines)
    check(f"k: {label}: the session opens (connection window and remote window)",
          bool(cm) and any(device_id in t for t in titles), titles)
    kill_tree(viewer.pid)
    for line in processes():
        if "--connect" in line or "--cm" in line:
            kill_tree(line.split("/", 1)[0])
    time.sleep(5)
    return lines


def kx_expect(lines, label, side, version):
    """side: "Peer connection" (the controller's line) or "Controller
    connection" (the computer's line)."""
    want = f"{side} secured with key exchange version {version}"
    check(f"k: {label}: {side.lower()} ran version {version}", any(want in line for line in lines), lines[-6:])


def kx_viewer(c, folder, device_id, label):
    password = f"Nd-e2e-{random.randrange(10**6, 10**7)}"
    cli(folder, "--password", password)
    before = set(kx_log_lines(400))
    report = viewer_session(device_id, password, f"kx-{label}")
    lines = [line for line in kx_log_lines(400) if line not in before]
    info(f"k: {label}: key exchange lines", lines)
    check(f"k: {label}: the Viewer shows the computer's screen", report.get("frame"), report.get("notes", [])[-3:])
    return lines


def kx_signal_tcp(folder, device_id, label, app_logs_version):
    """The computer registers over TCP (disable-udp), which runs the secure
    handshake with the signal server: what the server and, when
    app_logs_version, the app say about its key exchange version. With a
    server of neodeskapp/neodesk#728 a new app runs 1 and an old one 0; an
    older server says nothing and the new app runs 0."""
    def server_lines():
        log = OUT / "server-new.log"
        return log.read_text(encoding="utf-8", errors="replace").splitlines() if log.exists() else []
    mark, before = len(server_lines()), set(kx_log_lines(400))
    cli(folder, "--option", "disable-udp", "Y")
    ps("Restart-Service -Name 'NeoDesk Desktop' -Force -ErrorAction Continue", 120)
    online = wait_for(lambda: (peer(device_id) or {}).get("live_online") is True, 120, 3)
    time.sleep(20)
    secured = [line for line in server_lines()[mark:] if "Secure TCP established" in line or "picked key exchange" in line]
    app = [line for line in kx_log_lines(400) if line not in before and "Connection secured" in line]
    info(f"k: {label}: the server's secure TCP lines", secured[-6:])
    info(f"k: {label}: the app's lines", app[-6:])
    check(f"k: {label}: online over TCP with a secured signal channel", bool(online) and bool(secured), short(peer(device_id), ("id", "live_online", "version")))
    new_server = any("key exchange version" in line for line in secured)
    if new_server:
        want = f"key exchange version {1 if app_logs_version else 0}"
        check(f"k: {label}: the server ran {want}", any(want in line for line in secured), secured[-3:])
    if app_logs_version:
        want = f"Connection secured with key exchange version {1 if new_server else 0}"
        check(f"k: {label}: the app ran {want[len('Connection secured with '):]}", any(want in line for line in app), app[-3:])
    cli(folder, "--option", "disable-udp", "N")
    ps("Restart-Service -Name 'NeoDesk Desktop' -Force -ErrorAction Continue", 120)
    wait_for(lambda: (peer(device_id) or {}).get("live_online") is True, 120, 3)
    time.sleep(10)


# --- unencrypted sessions (neodeskapp/neodesk#786) -----------------------------

UNENCRYPTED_LINE = r"Refused an unencrypted connection|The connection is not encrypted: asking the operator"


def log_lines_matching(pattern, limit=400):
    """kx_log_lines for another pattern."""
    roots = [Path(os.environ.get("APPDATA", "")), Path(os.environ.get("ProgramData", r"C:\ProgramData")),
             Path(r"C:\Windows\ServiceProfiles\LocalService\AppData\Roaming"),
             Path(r"C:\Windows\System32\config\systemprofile\AppData\Roaming")]
    lines = []
    for root in roots:
        for file in sorted(root.glob("*/log/**/*")) if root.is_dir() else []:
            try:
                if file.is_file():
                    lines += [f"{file.parent.name}: {line.strip()[:240]}" for line in
                              file.read_text(encoding="utf-8", errors="replace").splitlines() if re.search(pattern, line)]
            except OSError:
                continue
    return lines[-limit:]


def kx_direct_ip(folder, exe, password, label, refused):
    """A direct IP session (never encrypted) from the program exe to this
    computer, with direct IP access on. refused: the computer is an
    installed app of neodeskapp/neodesk#786, which ends it; otherwise the
    old release takes it and only a controller of #786 asks the operator
    first. Returns the new lines."""
    cli(folder, "--option", "direct-server", "Y")
    time.sleep(5)
    before = set(log_lines_matching(UNENCRYPTED_LINE))
    viewer = subprocess.Popen([str(exe), "--connect", "127.0.0.1", "--password", password])
    time.sleep(20)
    cm = [p for p in processes() if "--cm" in p]
    shot(f"direct-ip-{label}")
    lines = [line for line in log_lines_matching(UNENCRYPTED_LINE) if line not in before]
    info(f"u: {label}: lines", lines)
    if refused:
        check(f"u: {label}: the computer refuses the unencrypted connection",
              any("Refused an unencrypted connection" in line for line in lines), lines[-4:])
    else:
        check(f"u: {label}: the computer takes it as before",
              not any("Refused an unencrypted connection" in line for line in lines), lines[-4:])
    check(f"u: {label}: no session window on the computer", not cm, cm[:3])
    kill_tree(viewer.pid)
    for line in processes():
        if "--connect" in line or "--cm" in line:
            kill_tree(line.split("/", 1)[0])
    cli(folder, "--option", "direct-server", "N")
    time.sleep(5)
    return lines


def kx_old_device(c, folder, device_id):
    """The old release on the computer: a session from the new build's
    portable program (new controller, old computer) and from the Viewer.
    Keeps a copy of the old program for kx_new_device."""
    setups = sorted(Path(os.environ["KX_OLD_SETUP"]).glob("neodesk-*.exe"))
    exit_code, out = run([str(setups[0]), "--silent-install"], 420)
    info("k: the old release installed", f"{setups[0].name} exit {exit_code} {out[-200:]}")
    wait_for(lambda: service("NeoDesk Desktop") == "Running", 90, 3)
    back = wait_for(lambda: (peer(device_id) or {}).get("live_online") is True and peer(device_id), 120, 3)
    # The version the server shows lags a heartbeat behind the install
    check("k: online after the old release's install", bool(back), short(peer(device_id), ("id", "live_online", "version")))
    time.sleep(15)
    shutil.copytree(folder, WORK / "kx-old-app", dirs_exist_ok=True)
    info("k: the computer's own lines so far (signal server channel)", kx_log_lines(10))
    info("k: the server's lines so far", kx_server_lines())
    password = f"Nd-e2e-{random.randrange(10**6, 10**7)}"
    cli(folder, "--password", password)
    new = Path(os.environ["KX_NEW_PORTABLE"])
    exe = next(iter(sorted(new.glob("neodesk*.exe")) or sorted(new.glob("rustdesk*.exe"))), None)
    check("k: the new build's portable program is there", exe is not None, sorted(p.name for p in new.iterdir())[:20])
    if exe:
        lines = kx_session(exe, device_id, password, "new app to old computer")
        kx_expect(lines, "new app to old computer", "Peer connection", 0)
        lines = kx_direct_ip(folder, exe, password, "new app to old computer by IP", refused=False)
        check("u: new app to old computer by IP: the new app asks before it goes on unencrypted",
              any("asking the operator" in line for line in lines), lines[-4:])
    kx_viewer(c, folder, device_id, "Viewer to old computer")
    kx_signal_tcp(folder, device_id, "old app to the signal server", False)


def kx_new_device(c, folder, device_id):
    """The new build on the computer: a session from itself (new to new),
    from the copy of the old release (old controller, new computer) and from
    the Viewer, and the version the signal server channel ran."""
    info("k: the computer's lines (signal server channel)", kx_log_lines(10))
    info("k: the server's lines", kx_server_lines())
    password = f"Nd-e2e-{random.randrange(10**6, 10**7)}"
    cli(folder, "--password", password)
    lines = kx_session(folder / "neodesk.exe", device_id, password, "new app to new computer")
    kx_expect(lines, "new app to new computer", "Peer connection", 1)
    kx_expect(lines, "new app to new computer", "Controller connection", 1)
    old = WORK / "kx-old-app" / "neodesk.exe"
    if old.exists():
        lines = kx_session(old, device_id, password, "old app to new computer")
        kx_expect(lines, "old app to new computer", "Controller connection", 0)
    kx_direct_ip(folder, folder / "neodesk.exe", password, "new app to new computer by IP", refused=True)
    if old.exists():
        kx_direct_ip(folder, old, password, "old app to new computer by IP", refused=True)
    lines = kx_viewer(c, folder, device_id, "Viewer to new computer")
    info("k: the Viewer's version on the new computer: 1 with a server of neodeskapp/neodesk#728, 0 with an older one",
         [line for line in lines if "Controller connection" in line])
    kx_signal_tcp(folder, device_id, "new app to the signal server", True)
    kx_minimum(c, folder, device_id)


# --- the server's oldest key exchange at version 1 --------------------------

KX_TOO_OLD = r"needs a newer app|is too old for this server|below the minimum"
KX_MINIMUM_NOTED = "Oldest key exchange version the server accepts: 1"


def kx_minimum(c, folder, device_id):
    """m: Settings, Joining, Oldest key exchange at version 1. The old
    release's program (it knows only version 0) is refused by the signal
    server and says why; the new app to the new computer and the Viewer
    still connect with version 1. The setting goes back to version 0 after,
    also when a check fails. A server without the setting skips it."""
    status, answer = c.json("GET", "/api/settings/key-exchange")
    if status != 200:
        info("m: the server has no Oldest key exchange setting, skipped", f"HTTP {status}")
        return
    data = lambda a: a.get("data") if isinstance(a.get("data"), dict) else a
    info("m: the devices on older versions before", json.dumps(data(answer))[:800])
    status, answer = c.json("PUT", "/api/settings/key-exchange", {"min_version": 1})
    check("m: the console sets the oldest key exchange to version 1",
          status == 200 and data(answer).get("min_version") == 1, f"HTTP {status} {json.dumps(answer)[:300]}")
    try:
        # The computer's app takes the minimum from its next sealed heartbeat
        # (seen after 83 s on a runner), which its log says
        noted = wait_for(lambda: any(KX_MINIMUM_NOTED in line for line in log_lines_matching(KX_MINIMUM_NOTED)), 240, 5)
        check("m: the computer's app took the minimum 1 from the server", bool(noted), log_lines_matching(r"Oldest key exchange version")[-3:])
        password = f"Nd-e2e-{random.randrange(10**6, 10**7)}"
        cli(folder, "--password", password)
        old = WORK / "kx-old-app" / "neodesk.exe"
        if old.exists():
            log = OUT / "server-new.log"
            mark = log.stat().st_size if log.exists() else 0
            before = set(log_lines_matching(KX_TOO_OLD))
            viewer = subprocess.Popen([str(old), "--connect", device_id, "--password", password])
            time.sleep(25)
            cm = [p for p in processes() if "--cm" in p]
            titles = windows()
            shot("kx-minimum-old-app")
            new_lines = log.read_bytes()[mark:].decode("utf-8", "replace").splitlines() if log.exists() else []
            server = [line for line in new_lines if "below the minimum" in line]
            # An old app without the server's key in its settings talks to the
            # signal server without the secure channel at all; then only the
            # computer can refuse it
            secure = any("(key exchange version 0)" in line for line in new_lines)
            lines = [line for line in log_lines_matching(KX_TOO_OLD) if line not in before]
            info("m: old app at minimum 1: the server's lines", server[-4:])
            info("m: old app at minimum 1: the app's lines", lines[-6:])
            info("m: old app at minimum 1: windows", titles)
            if secure:
                check("m: old app to new computer at minimum 1: the server refuses the old app's version 0 channel",
                      any("key exchange version 0, below the minimum 1: refused" in line for line in server), server[-3:])
            else:
                info("m: old app at minimum 1: no secure channel to the signal server (no server key in its settings), the computer decides",
                     [line for line in new_lines if "Non-secure TCP" in line][-3:])
                check("m: old app to new computer at minimum 1: the computer refuses the version 0 controller",
                      any("Refused the controller" in line for line in lines), lines[-4:])
            check("m: old app to new computer at minimum 1: no session on the computer", not cm, cm[:3])
            # The old app shows the computer's close reason (or the server's
            # refusal) in its Connection error box but doesn't log it: the
            # shot kx-minimum-old-app has it. Its window is still open now.
            check("m: old app to new computer at minimum 1: the old app's window is open to show why",
                  any(device_id in t for t in titles), titles)
            kill_tree(viewer.pid)
            for line in processes():
                if "--connect" in line or "--cm" in line:
                    kill_tree(line.split("/", 1)[0])
            time.sleep(5)
        lines = kx_session(folder / "neodesk.exe", device_id, password, "new app to new computer at minimum 1")
        kx_expect(lines, "new app to new computer at minimum 1", "Peer connection", 1)
        kx_expect(lines, "new app to new computer at minimum 1", "Controller connection", 1)
        kx_viewer(c, folder, device_id, "Viewer to new computer at minimum 1")
        status, answer = c.json("GET", "/api/settings/key-exchange")
        info("m: the devices on older versions after", json.dumps(data(answer))[:800])
    finally:
        status, answer = c.json("PUT", "/api/settings/key-exchange", {"min_version": 0})
        check("m: the oldest key exchange back to version 0", status == 200 and data(answer).get("min_version") == 0,
              f"HTTP {status} {json.dumps(answer)[:300]}")


def win_quick_support(c, support, label):
    """d on Windows: the link's file started as it is."""
    code, session_id = support["code"], support["session"]["id"]
    page, files = support_page(code, label)
    name, body = files.get(("windows", "x64", "exe"), ("", b""))
    if not body:
        return
    file = WORK / name
    file.write_bytes(body)
    code_limit_pause()
    t0 = time.monotonic()
    app = subprocess.Popen([str(file)])
    window_watch = Until(lambda: any(t.endswith(":NeoDesk Companion") for t in windows()), t0, 180, 1)

    def state():
        _, answer = c.json("GET", f"/api/support/sessions/{session_id}")
        return answer.get("session") or {}

    opened = wait_for(lambda: state().get("status") not in (None, "", "waiting") and state(), 120, 3)
    to_session = time.monotonic() - t0 if opened else None
    info("d: the session once the app took the link", short(opened, ("status", "device_id", "hostname", "platform", "redeemed_at", "consent_at", "password_ready")))
    check("d: the file starts a quick support session that registers with the server", bool(opened) and opened.get("status") in ("opened", "asking", "allowed"), short(state(), ("status", "redeemed_at")))
    time.sleep(6)
    titles = windows()
    check("d: the quick support window says NeoDesk Companion", any(t.endswith(":NeoDesk Companion") for t in titles), titles)
    to_window = window_watch.result()
    info("d: processes", processes())
    shot("quick-support-consent")
    texts = ui_dump("NeoDesk Companion", "ui-quick-support.txt")
    if texts:
        check("d: the window asks for the helper by name and offers Allow and Decline", "Allow" in texts and "Decline" in texts and any("wants to see your screen" in t for t in texts), texts[:6])
    check("d: nothing is installed by the start", not (PF / "NeoDesk Companion").exists() and not service("NeoDesk Companion"),
          f"folder {(PF / 'NeoDesk Companion').exists()} service {service('NeoDesk Companion')!r}")
    _, page_state = fetch_json(f"{CONSOLE}/api/onboard/public/{code}/state")
    info("d: the link's page state", page_state)

    with section("d: the person allows, a helper connects"):
        info("d: click on Allow", ui_click("NeoDesk Companion", "Allow", 0.5, 582))
        allowed = wait_for(lambda: state().get("status") == "allowed" and state(), 60, 3)
        check("d: after Allow in the window the console shows the session as allowed", bool(allowed), short(state(), ("status", "device_id", "hostname", "platform", "consent_at", "password_ready")))
        shot("quick-support-allowed")
        if not allowed:
            return
        ready = wait_for(lambda: state().get("password_ready") and state(), 60, 3)
        device_id = state().get("device_id")
        check("d: the session names its device and has its one-time password ready", bool(ready) and bool(device_id), short(state(), ("status", "device_id", "hostname", "platform", "password_ready")))
        info("d: quick support", f"{seconds_text(to_session, 120)} from the start to the session at the server, "
             f"{seconds_text(key_taken_after(device_id, t0), 180)} to online (after Allow), {seconds_text(to_window, 180)} to the window")
        check("d: the quick support device is online at the server", online(device_id, 60), short(peer(device_id), ("id", "last_online", "hostname")))
        # Connect in the browser: the Viewer asks the console for the
        # session's one-time password itself, so the test hands it none.
        report = viewer_session(device_id, "not-the-password", "viewer-quick-support")
        check("d: a helper's session from the Viewer shows the person's screen", report.get("frame"), report.get("notes", [])[-3:])
        check("d: the Viewer got in without the helper typing a password", report.get("frame") and not report.get("password_asked"))
        _, sessions_after = c.json("GET", f"/api/devices/{device_id}/connection-sessions")
        info("d: the device's connection sessions", json.dumps(sessions_after)[:500])
        status, taken = c.json("POST", f"/api/support/sessions/{session_id}/password", {})
        info("d: the one-time password after the Viewer took it", f"HTTP {status} {taken.get('error') or len(taken.get('password', ''))}")
        shot("quick-support-in-session")
        ui_dump("NeoDesk Companion", "ui-quick-support-session.txt")
        info("d: windows during the helper's session", windows())

    with section("d: the helper ends the session"):
        status, _ = c.json("DELETE", f"/api/support/sessions/{session_id}")
        ended = wait_for(lambda: state().get("status") == "ended", 30, 3)
        check("d: ending the session in the console ends it", status in (200, 204) and bool(ended), f"HTTP {status} {short(state(), ('status', 'ended_by'))}")
        time.sleep(8)
        shot("quick-support-ended")
        ui_dump("NeoDesk Companion", "ui-quick-support-ended.txt")
    kill_tree(app.pid)
    for line in processes():
        if str(WORK) in line or "QuickSupport" in line:
            kill_tree(line.split("/", 1)[0])
    time.sleep(3)


def win_silent_install(c):
    """e: the zip of the Silent install tab, run as it is."""
    status, made = c.json("POST", "/api/panel/tokens", {"name": "e2e silent install"})
    token = made.get("token") or (made.get("data") or {}).get("token") or ""
    check("e: the console makes a device token for the install", status in (200, 201) and bool(token), f"HTTP {status} fields {sorted(made)} {sorted((made.get('data') or {}))}")
    status, headers, body = c.raw("POST", "/api/panel/companion/installer", {"token": token}, timeout=300)
    name = file_name_of(headers)
    check("e: the console builds the silent install package", status == 200 and name == "neodesk-companion-127.0.0.1.zip", f"HTTP {status} {name} {len(body)} bytes {body[:200] if status != 200 else ''}")
    if status != 200:
        return
    status, old = c.json("POST", "/api/panel/receiver/installer", {"token": token})
    check("the old path /api/panel/receiver/installer is gone (console and CLI only)", status == 404, f"HTTP {status}")
    archive = zipfile.ZipFile(io.BytesIO(body))
    msi_name, msi_sha = companion_asset("windows", "x86_64", "msi")
    names = archive.namelist()
    check("e: the package holds install.cmd and neodesk-companion.msi, the release's MSI unchanged",
          sorted(names) == ["install.cmd", "neodesk-companion.msi"] and sha256(archive.read("neodesk-companion.msi")) == msi_sha, f"{names} is {msi_name}")
    script = archive.read("install.cmd").decode("utf-8", "replace")
    info("e: install.cmd", script.replace(token, "<token>"))
    folder = WORK / "silent"
    folder.mkdir(exist_ok=True)
    archive.extractall(folder)
    t0 = time.monotonic()
    exit_code, out = run(["cmd", "/c", "install.cmd"], 600, cwd=folder)
    to_installed = time.monotonic() - t0
    info("e: install.cmd ran", f"exit {exit_code} {out.replace(token, '<token>')[-400:]}")
    app = PF / "NeoDesk Companion"
    check("e: NeoDesk Companion is installed with its service", bool(wait_for(lambda: service("NeoDesk Companion") == "Running", 120, 3)) and (app / "neodesk.exe").exists(), f"service {service('NeoDesk Companion')}")
    install_file = app / "neodesk-install.txt"
    text = install_file.read_text(encoding="utf-8", errors="replace") if install_file.exists() else ""
    info("e: neodesk-install.txt", text.replace(token, "<token>"))
    check("e: the install wrote companion=Y and this server", "companion=Y" in text and "127.0.0.1" in text)
    time.sleep(10)
    device_id = cli(app, "--get-id")
    info("e: this computer's ID", device_id)
    listed = wait_for(lambda: device_listed(c, device_id), 150, 5)
    check("e: the Companion appears in the console's device list, enrolled by its token", bool(listed), short(listed))
    info("e: the device as the console shows it", short(device_of(c, device_id)))
    check("e: the server sees the Companion online", online(device_id), short(peer(device_id), ("id", "last_online", "hostname")))
    info("e: silent install", f"{seconds_text(key_taken_after(device_id, t0), 600)} from install.cmd to online (install.cmd took {to_installed:.0f} s)")
    # The server logs that it took the key as it answers the app, and the
    # option read here can still hold the answer before ({"signal":"pending"},
    # run 46908410839): give it APPROVED_WITHIN seconds, as an approval gets
    read_standing = lambda: standing_by(lambda option: cli(app, "--option", option))  # noqa: E731
    cleared = Until(lambda: standing_clear(read_standing()), time.monotonic(), APPROVED_WITHIN)
    after = cleared.result()
    standing = read_standing()
    check(f"e: the Companion does not say it waits ({STANDING} clear within {APPROVED_WITHIN} s)", after is not None, f"{seconds_text(after, APPROVED_WITHIN)}, now {standing!r}")
    _, pending = c.json("GET", "/api/enrollment/pending")
    check("e: it does not wait for approval", device_id not in json.dumps(pending), json.dumps(pending)[:200])
    _, tokens = c.json("GET", "/api/panel/tokens")
    info("e: device tokens after the install", re.sub(r'"token":\s*"[^"]+"', '"token":"<token>"', json.dumps(tokens))[:500])
    check("e: the token is bound to the computer", device_id in json.dumps(tokens))
    subprocess.Popen([str(app / "neodesk.exe")])
    time.sleep(15)
    titles = windows()
    check("e: the installed app's window says NeoDesk Companion", any(t.endswith(":NeoDesk Companion") for t in titles), titles)
    info("e: processes", processes())
    shot("companion-silent-install")
    ui_dump("NeoDesk Companion", "ui-companion-installed.txt")
    return device_id

RC_VALUES = {
    "USBSTOR": (r"HKLM:\SYSTEM\CurrentControlSet\Services\USBSTOR", "Start"),
    "UASPStor": (r"HKLM:\SYSTEM\CurrentControlSet\Services\UASPStor", "Start"),
    "Deny_Read": (r"HKLM:\SOFTWARE\Policies\Microsoft\Windows\RemovableStorageDevices\{53f56308-b6bf-11d0-94f2-00a0c91efb8b}", "Deny_Read"),
    "Deny_Write": (r"HKLM:\SOFTWARE\Policies\Microsoft\Windows\RemovableStorageDevices\{53f56308-b6bf-11d0-94f2-00a0c91efb8b}", "Deny_Write"),
}


def rc_values():
    """The registry values the resource control rules change, "" for none."""
    out = {}
    for label, (key, name) in RC_VALUES.items():
        out[label] = ps(f"(Get-ItemProperty -Path '{key}' -Name '{name}' -ErrorAction SilentlyContinue).'{name}'")
    return out


def rc_restart(service_name):
    """The app reads its rules when it starts: restart the service instead of
    waiting for the next five-minute read."""
    info("h: restart the service", ps(f"Restart-Service -Name '{service_name}' -Force -ErrorAction Continue; (Get-Service -Name '{service_name}').Status", 120))


def win_resource_rules(c, app, device_id, service_name):
    """h: USB storage and optical drives blocked by the server's default
    rules, the report in the console, and everything put back when the
    rules go (neodeskapp/neodesk#481)."""
    before = rc_values()
    info("h: the registry before any rule", before)
    rules = {"usb": {"storage_policy": "blocked"}, "optical": {"policy": "blocked"}, "monitors": {"max_count": 1}}
    status, answer = c.json("PUT", "/api/panel/resource-control/org-policy", rules)
    check("h: the console saves default rules that block USB storage and optical drives", status == 200, f"HTTP {status} {json.dumps(answer)[:300]}")
    rc_restart(service_name)
    blocked = wait_for(lambda: rc_values()["USBSTOR"] == "4", 240, 5)
    now = rc_values()
    info("h: the registry with the rules", now)
    check("h: USBSTOR's start type is 4 (disabled)", bool(blocked), now)
    check("h: UASPStor's start type is 4 where Windows has it", now["UASPStor"] == ("4" if before["UASPStor"] else ""), now)
    check("h: the CD and DVD deny policies are set", now["Deny_Read"] == "1" and now["Deny_Write"] == "1", now)

    def reported():
        _, summary = c.json("GET", "/api/panel/resource-control/compliance")
        states = (summary.get("devices") or {}).get(device_id)
        return states == {"usb": "compliant", "optical": "compliant", "monitors": "compliant"} and summary
    summary = wait_for(reported, 180, 5)
    _, last = c.json("GET", "/api/panel/resource-control/compliance")
    info("h: the console's summary", json.dumps(last)[:600])
    # The runner has one screen here, so at most one screen on is followed (#707)
    check("h: the console shows the USB, optical and monitor rules followed", bool(summary), json.dumps((last.get("devices") or {}).get(device_id)))
    check("h: the device counts as following its rules", bool(summary) and summary.get("compliant", 0) >= 1, json.dumps(last)[:300])

    status, answer = c.json("PUT", "/api/panel/resource-control/org-policy", {})
    check("h: the console drops the default rules", status == 200, f"HTTP {status} {json.dumps(answer)[:200]}")
    rc_restart(service_name)
    back = wait_for(lambda: rc_values() == before, 240, 5)
    after = rc_values()
    info("h: the registry after the rules went", after)
    check("h: without rules the registry is as before", bool(back), f"before {before} after {after}")
    info("h: the app's log about the rules", app_log_lines(r"resource"))


DISPLAYS = HERE / "displays.ps1"


def screens():
    """The screens of this session, as displays.ps1 lists them."""
    out = ps(f". '{DISPLAYS}'; Get-NdScreens", 60)
    try:
        data = json.loads(out or "[]")
    except ValueError:
        info("screens unreadable", out[:300])
        return []
    return [s for s in (data if isinstance(data, list) else [data]) if s.get("On")]


def screens_text(list_):
    return ", ".join(f"{s['Name']} {s['Width']}x{s['Height']} at {s['X']},{s['Y']}" for s in list_) or "none"


def fits(screen, cap=(1920, 1080)):
    w, h = screen["Width"], screen["Height"]
    return max(w, h) <= max(cap) and min(w, h) <= min(cap)


def device_report(c, device_id, kind):
    """What the device last reported on its rule of this kind ({} for none)."""
    _, answer = c.json("GET", f"/api/panel/resource-control/policies/{device_id}")
    return (answer.get("reports") or {}).get(kind) or {}


def set_rules(c, rules, service_name, label):
    status, answer = c.json("PUT", "/api/panel/resource-control/org-policy", rules)
    check(f"{label}: the console saves the default rules {json.dumps(rules)}", status == 200, f"HTTP {status} {json.dumps(answer)[:300]}")
    rc_restart(service_name)


def win_monitor_rules(c, device_id, service_name):
    """j: the monitor rule on Windows (neodeskapp/neodesk#707): two virtual
    screens next to the runner's own, the extra ones switched off and the
    one left capped at 1920x1080, held when a person raises it again, and
    everything as before when the rule goes."""
    info("j: virtual screens", ps(f". '{DISPLAYS}'; Add-NdVirtualScreens 2; 'added'", 240))
    for s in screens():
        # Above 1920x1080: 1600x1200 on the runner's screen, 2560x1440 on a virtual one
        size = "1600x1200" if "Virtual" not in s["Kind"] else "2560x1440"
        if size in s.get("Sizes", []):
            w, h = size.split("x")
            info(f"j: {s['Name']} set to {size} by hand", ps(f". '{DISPLAYS}'; Set-NdScreen '{s['Name']}' {w} {h}", 60))
    before = screens()
    info("j: the screens before the rule", screens_text(before))
    check("j: more than one screen, and one above 1920x1080, before the rule", len(before) >= 2 and any(not fits(s) for s in before), screens_text(before))
    set_rules(c, {"monitors": {"max_count": 1, "resolution": "1920x1080", "brightness_percent": 50, "power_schedule": ""}}, service_name, "j")
    held = wait_for(lambda: (lambda now: len(now) == 1 and all(fits(s) for s in now) and now)(screens()), 240, 5)
    now = screens()
    info("j: the screens with the rule", screens_text(now))
    check("j: one screen stays on, the primary one", len(now) == 1 and now[0]["X"] == 0 and now[0]["Y"] == 0, screens_text(now))
    check("j: it runs at 1920x1080 or less", bool(held), screens_text(now))
    report = wait_for(lambda: (lambda r: r.get("state") == "partial" and r)(device_report(c, device_id, "monitors")), 180, 5)
    last = device_report(c, device_id, "monitors")
    info("j: the device's report", json.dumps(last))
    detail = last.get("detail", "")
    check("j: the report says partly followed: screens held, brightness not settable on these screens",
          bool(report) and "1 of at most 1 screens on" in detail and "Screens run at 1920x1080 or less" in detail
          and "No screen of this computer lets NeoDesk set its brightness" in detail, json.dumps(last))
    if now:
        primary = now[0]
        if "1600x1200" in primary.get("Sizes", []):
            info("j: the person sets 1600x1200 again", ps(f". '{DISPLAYS}'; Set-NdScreen '{primary['Name']}' 1600 1200", 60))
            again = wait_for(lambda: (lambda n: n and all(fits(s) for s in n) and n)(screens()), 90, 3)
            check("j: a size above the cap set by hand goes back within the rule's next check", bool(again), screens_text(screens()))
    set_rules(c, {}, service_name, "j")
    key = lambda list_: sorted((s["Name"], s["Width"], s["Height"]) for s in list_)
    back = wait_for(lambda: key(screens()) == key(before), 240, 5)
    after = screens()
    info("j: the screens after the rule went", screens_text(after))
    check("j: without the rule the screens are on again at their sizes from before", bool(back), f"before {screens_text(before)}; after {screens_text(after)}")
    gone = wait_for(lambda: not device_report(c, device_id, "monitors"), 120, 5)
    check("j: no report on monitors without a rule", bool(gone), json.dumps(device_report(c, device_id, "monitors")))
    info("j: the app's log about the screens", app_log_lines(r"monitor|screen|resource"))


def disc_events(c, device_id):
    _, answer = c.json("GET", "/api/panel/security-audit/events?action=disc_drive_used&limit=100")
    return [e for e in (answer.get("events") or []) if e.get("target") == device_id]


def win_disc_log(c, device_id, service_name):
    """k: Log disc drive use on Windows (neodeskapp/neodesk#710): an ISO
    mounted as a disc drive is under Activity as Disc drive used, allowed
    or blocked as the rule says, and nothing is logged with the switch off."""
    iso = WORK / "holiday.iso"
    info("k: the disc image", ps(f". '{DISPLAYS}'; New-NdDiscImage '{iso}' 'HOLIDAY_2026'; (Get-Item '{iso}').Length", 120))
    mount = lambda: ps(f"Mount-DiskImage -ImagePath '{iso}' | Out-Null; Start-Sleep 2; (Get-DiskImage -ImagePath '{iso}' | Get-Volume).DriveLetter", 60)
    dismount = lambda: ps(f"Dismount-DiskImage -ImagePath '{iso}' | Out-Null; 'out'", 60)
    for label, rule, want in (("allowed", {"policy": "allowed", "audit_log": True}, "allowed"),
                              ("blocked", {"policy": "blocked", "audit_log": True}, "blocked"),
                              ("switch off", {"policy": "allowed", "audit_log": False}, None)):
        set_rules(c, {"optical": rule}, service_name, f"k {label}")
        followed = wait_for(lambda: device_report(c, device_id, "optical").get("state") == "compliant", 180, 5)
        check(f"k {label}: the device reports the optical rule followed", bool(followed), json.dumps(device_report(c, device_id, "optical")))
        seen = len(disc_events(c, device_id))
        # The watcher's first look after a start only notes the drives that
        # are there (nothing is saved before the first rule that logs):
        # give it two looks (5 s each) before the disc goes in
        time.sleep(12)
        info(f"k {label}: the disc goes in", mount())
        if want:
            new = wait_for(lambda: disc_events(c, device_id)[: len(disc_events(c, device_id)) - seen] or None, 120, 5)
            events = disc_events(c, device_id)
            info(f"k {label}: Activity", json.dumps(events[:3])[:600])
            details = (new or [{}])[0].get("details") or {}
            check(f"k {label}: the disc is under Activity as Disc drive used, {want}", bool(new) and details.get("result") == want, json.dumps(details))
            if want == "allowed":
                check("k: with the disc's name", details.get("label") == "HOLIDAY_2026", json.dumps(details))
        else:
            # Twice the drive watcher's and the sync loop's period, and some
            wait_for(lambda: len(disc_events(c, device_id)) > seen, 30, 5)
            check("k switch off: nothing is logged with the switch off", len(disc_events(c, device_id)) == seen, json.dumps(disc_events(c, device_id)[:2])[:400])
        info(f"k {label}: the disc goes out", dismount())
        # The watcher sees the drive empty before the next one goes in
        time.sleep(12)
    set_rules(c, {}, service_name, "k")
    info("k: the app's log about drives", app_log_lines(r"drive event|resource"))


# --- Disk and usage rules (neodeskapp/neodesk#708, #709) ------------------

def rc_reports(c, device_id):
    """The device's last report per kind, as the console's rules editor
    reads it: {kind: {"state", "detail"}}."""
    _, answer = c.json("GET", f"/api/panel/resource-control/policies/{device_id}")
    return answer.get("reports") or (answer.get("data") or {}).get("reports") or {}


def rc_rules(c, prefix, rules, restart):
    """Saves `rules` as the default rules and has the app read them now."""
    status, answer = c.json("PUT", "/api/panel/resource-control/org-policy", rules)
    check(f"{prefix}: the console saves the rules {json.dumps(rules)[:200]}", status == 200, f"HTTP {status} {json.dumps(answer)[:300]}")
    restart()


def rc_report(c, prefix, device_id, kind, states, seconds=240, contains=""):
    """Waits for the device's report on `kind` in one of `states`."""
    def reported():
        report = rc_reports(c, device_id).get(kind)
        return report if report and report.get("state") in states and contains in report.get("detail", "") else None
    report = wait_for(reported, seconds, 5)
    last = rc_reports(c, device_id).get(kind)
    check(f"{prefix}: the device reports {kind} as {' or '.join(states)}{' saying ' + repr(contains) if contains else ''}", bool(report), json.dumps(last))
    return report or last or {}


WIN_RC = {
    "Deny_Write disks": (r"HKLM:\SOFTWARE\Policies\Microsoft\Windows\RemovableStorageDevices\{53f5630d-b6bf-11d0-94f2-00a0c91efb8b}", "Deny_Write"),
    "NoDrives": (r"HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\Explorer", "NoDrives"),
}


def win_rc_values():
    return {label: ps(f"(Get-ItemProperty -Path '{key}' -Name '{name}' -ErrorAction SilentlyContinue).'{name}'") for label, (key, name) in WIN_RC.items()}


def diskpart(lines):
    script = WORK / "diskpart.txt"
    script.write_text("\n".join(lines) + "\n", encoding="ascii")
    return run(["diskpart", "/s", str(script)], 300)


def can_write(path):
    try:
        Path(path).write_text("NeoDesk e2e", encoding="utf-8")
        Path(path).unlink()
        return True
    except OSError as err:
        info("j: the write failed", f"{path}: {err}")
        return False


def cpu_seconds(pids):
    out = ps(f"(Get-Process -Id {','.join(str(p) for p in pids)} -ErrorAction SilentlyContinue | Measure-Object CPU -Sum).Sum")
    try:
        return float(out.replace(",", "."))
    except ValueError:
        return 0.0


def cpu_over(pids, seconds=10):
    before = cpu_seconds(pids)
    time.sleep(seconds)
    return cpu_seconds(pids) - before


HEADLESS_WIN = PF / "NeoDesk Headless"


def win_headless(c):
    """j: NeoDesk Headless of desktop_run (a neodesk-headless.yml run of
    the branch under test, fetched before the test: during it
    api.github.com is the stand-in) from its zip with install.ps1, enrolled
    with a device token. Its service runs as SYSTEM and follows the server's rules
    over plain HTTP."""
    folder = WORK / "headless-win"
    archive = next(iter(sorted(Path(os.environ.get("RUN_HEADLESS", "run-headless")).glob("*.zip"))), None)
    check("j: the Headless build's zip is there", bool(archive), os.environ.get("RUN_HEADLESS", ""))
    if not archive:
        return None
    zipfile.ZipFile(archive).extractall(folder / "zip")
    script = next(iter(sorted((folder / "zip").rglob("install.ps1"))), None)
    code, out = run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)], 300)
    info("j: install.ps1", f"exit {code} {out.strip()[-300:]}")
    check("j: NeoDesk Headless is installed with its service", service("NeoDesk Headless") == "Running", service("NeoDesk Headless"))
    status, made = c.json("POST", "/api/panel/tokens", {"name": "e2e headless"})
    token = made.get("token") or (made.get("data") or {}).get("token") or ""
    remember_secret(token)
    code, out = run([str(HEADLESS_WIN / "neodesk.exe"), "--enroll", "--server", "127.0.0.1", "--key", server_key(), "--token", token, "--api", API], 120)
    info("j: neodesk --enroll", f"exit {code} {out.replace(token, '<token>').strip()[-300:]}")
    device_id = wait_for(lambda: (lambda i: i if re.fullmatch(r"\d{6,}", i) else None)(cli(HEADLESS_WIN, "--get-id")), 90, 3) or ""
    listed = wait_for(lambda: device_listed(c, device_id), 150, 5) if device_id else None
    check("j: Headless is in the console's device list, enrolled by its token", bool(listed), f"ID {device_id} {short(listed)}")
    return device_id if listed else None


def win_disk_and_usage_rules(c, device_id, service_name):
    """j: the disk and usage rules on the installed Companion: read-only
    removable disks, hidden drives, disk health, CPU limit, allowed programs
    and disk space per user. Each rule is set as the server's default rule,
    its report and its effect checked, then lifted, and the computer checked
    to be as before."""
    restart = lambda: rc_restart(service_name)  # noqa: E731
    before = win_rc_values()
    info("j: the registry before any rule", before)
    # A VHD as R:, which the read-only and hidden rules act on
    vhd = WORK / "rb-disk.vhdx"
    code, out = diskpart([f"create vdisk file={vhd} maximum=256 type=expandable", "attach vdisk", "create partition primary",
                          "format fs=ntfs quick label=RBTEST", "assign letter=R"])
    info("j: a VHD as R:", f"exit {code} {out.strip()[-300:]}")
    check("j: R: takes files before any rule", can_write(r"R:\before.txt"))
    info("j: R: as Windows sees it", ps("Get-Disk | Where-Object { $_.Location -like '*rb-disk*' } | Select-Object Number,BusType,IsBoot,IsSystem | ConvertTo-Json -Compress"))

    with section("j: read-only removable disks, hidden drives and disk health"):
        rc_rules(c, "j", {"disks": {"readonly": True, "smart_monitoring": True, "hidden_partitions": ["R:", "C:"]},
                          "quotas": {"bandwidth_limit_bps": 10_000_000}}, restart)
        report = rc_report(c, "j", device_id, "disks", ("compliant", "partial", "noncompliant", "unsupported"))
        info("j: the disk report", report)
        now = win_rc_values()
        info("j: the registry with the rules", now)
        check("j: removable disks are denied writes (Removable Disks policy)", now["Deny_Write disks"] == "1", now)
        check("j: R: is hidden in File Explorer (NoDrives bit 17) and C: is not", now["NoDrives"] == str(1 << 17), now)
        detail = report.get("detail", "")
        check("j: the report says R: is hidden and C: stays visible", "R: hidden in File Explorer" in detail and "C: stays visible" in detail, detail)
        check("j: the report says how the disks' health is", "healthy" in detail or "no health" in detail or "failing" in detail, detail)
        # The policy holds for disks opened after it: plug the VHD in again
        diskpart([f"select vdisk file={vhd}", "detach vdisk"])
        diskpart([f"select vdisk file={vhd}", "attach vdisk"])
        time.sleep(5)
        info("j: R: after the read-only rule, plugged in again", "takes files" if can_write(r"R:\during.txt") else "refuses files")
        quotas = rc_report(c, "j", device_id, "quotas", ("unsupported",), contains="Windows can't limit each user's bandwidth")
        info("j: the usage limits report", quotas)
        rc_rules(c, "j", {}, restart)
        back = wait_for(lambda: win_rc_values() == before, 240, 5)
        check("j: without the rules the registry is as before", bool(back), f"before {before} after {win_rc_values()}")
        diskpart([f"select vdisk file={vhd}", "detach vdisk"])
        diskpart([f"select vdisk file={vhd}", "attach vdisk"])
        time.sleep(5)
        check("j: R: takes files again after the rules went", can_write(r"R:\after.txt"))

    with section("j: CPU limit per user (job objects)"):
        # Started by the desktop's Explorer, outside the runner's job
        # object: a program in a job of its own can't join the user's job
        # (the app reports how many)
        script = WORK / "rbbusy.cmd"
        script.write_text(f'@"{sys.executable}" -c "while True: pass" rbbusy\r\n', encoding="ascii")
        for _ in range(3):
            run(["explorer.exe", str(script)], 30)
        time.sleep(8)
        listed = ps("Get-CimInstance Win32_Process -Filter \"Name = 'python.exe'\" | Where-Object { $_.CommandLine -like '*rbbusy*' } | ForEach-Object { $_.ProcessId }")
        pids = [int(p) for p in listed.split() if p.isdigit()]
        info("j: busy loops started by Explorer", pids)
        busy = []
        try:
            free = cpu_over(pids)
            info("j: three busy loops, CPU seconds in 10 s without a limit", f"{free:.1f}")
            rc_rules(c, "j", {"quotas": {"cpu_limit_percent": 25}}, restart)
            report = rc_report(c, "j", device_id, "quotas", ("compliant", "partial"), contains="job objects")
            info("j: the usage limits report", report)
            time.sleep(5)
            limited = cpu_over(pids)
            cpus = os.cpu_count() or 4
            info("j: CPU seconds in 10 s with a 25 percent limit", f"{limited:.1f} on {cpus} CPUs")
            check("j: the busy loops get at most a quarter of the computer (with a margin)", limited <= 10 * cpus * 0.25 * 1.3 and limited < free * 0.7, f"{limited:.1f} s, without the limit {free:.1f} s")
            rc_rules(c, "j", {}, restart)
            again = wait_for(lambda: (lambda s: s if s > free * 0.8 else None)(cpu_over(pids, 5) * 2), 240, 5)
            check("j: without the rule the busy loops get the CPU back", bool(again), f"{again} s in 10 s, before {free:.1f} s")
            info("j: the app's log about the usage limits", app_log_lines(r"usage limits"))
        finally:
            ps(f"Stop-Process -Id {','.join(str(p) for p in pids) or '0'} -Force -ErrorAction SilentlyContinue")

    with section("j: allowed programs (checked after the start)"):
        folder = Path(r"C:\rb-programs")
        folder.mkdir(exist_ok=True)
        ping = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "PING.EXE"
        for name in ("rbping.exe", "rbping-ok.exe"):
            shutil.copy(ping, folder / name)
        # What this job runs itself while the rule holds stays allowed
        allowed = ["rbping-ok.exe", "python.exe", Path(os.environ["SERVER_NEW"]).name, "node.exe", "Runner.Worker.exe", "Runner.Listener.exe", "git.exe", "gh.exe", "bash.exe"]
        rc_rules(c, "j", {"quotas": {"process_whitelist": allowed}}, restart)
        report = rc_report(c, "j", device_id, "quotas", ("partial",), contains="Checked after the start")
        info("j: the usage limits report", report)
        time.sleep(3)
        unlisted = subprocess.Popen([str(folder / "rbping.exe"), "-t", "127.0.0.1"], stdout=subprocess.DEVNULL)
        listed = subprocess.Popen([str(folder / "rbping-ok.exe"), "-t", "127.0.0.1"], stdout=subprocess.DEVNULL)
        ended = wait_for(lambda: unlisted.poll() is not None, 20, 1)
        check("j: a program that isn't on the list is ended within seconds", bool(ended), f"exit {unlisted.poll()}")
        check("j: a program on the list keeps running", listed.poll() is None, f"exit {listed.poll()}")
        info("j: the app's log about the programs", app_log_lines(r"allowed program"))
        rc_rules(c, "j", {}, restart)
        time.sleep(20)
        free = subprocess.Popen([str(folder / "rbping.exe"), "-t", "127.0.0.1"], stdout=subprocess.DEVNULL)
        time.sleep(8)
        check("j: without the rule the same program keeps running", free.poll() is None, f"exit {free.poll()}")
        for p in (unlisted, listed, free):
            if p.poll() is None:
                p.kill()

    with section("j: disk space per user (NTFS quotas)"):
        def quota_state():
            return ps("(Get-CimInstance Win32_QuotaSetting | Where-Object { $_.VolumePath -like 'C:*' }).State")
        state_before = quota_state()
        info("j: NTFS quota state of C: before", state_before)
        # The calls the app makes through the DiskQuota COM object, one by
        # one, so a failure says which
        info("j: the DiskQuota COM object", ps("foreach ($step in @("
            "{ $script:dq = New-Object -ComObject Microsoft.DiskQuota }, "
            "{ $dq.Initialize('C:\\', $false) }, "
            "{ $dq.UserNameResolution = 0 }, "
            "{ $dq.QuotaState }, "
            "{ $dq.QuotaFileIncomplete }, "
            "{ $dq.QuotaFileRebuilding }, "
            "{ $dq.FindUser(\"$env:COMPUTERNAME\\$env:USERNAME\") | Select-Object QuotaUsed, QuotaLimit, QuotaThreshold | ConvertTo-Json -Compress })) "
            "{ try { \"ok $step => $(& $step)\" } catch { \"FAILED $step => $($_.Exception.Message)\" } }", 120))
        rc_rules(c, "j", {"quotas": {"disk_quota_bytes": 900 * 10**9}}, restart)
        rc_report(c, "j", device_id, "quotas", ("partial", "compliant"), 300)

        def counted():
            text = ps("fsutil quota query C: | Out-String")
            m = re.search(r"0x([0-9a-fA-F]{8})", text)
            return m and not int(m.group(1), 16) & 0x300
        done = wait_for(counted, 1200, 15)
        check("j: Windows has counted each user's files", bool(done), ps("fsutil quota query C: | Select-Object -First 3 | Out-String"))
        restart()
        report = rc_report(c, "j", device_id, "quotas", ("compliant",), 300, contains="900 GB")
        info("j: the usage limits report", report)
        me = ps("$n = $env:USERNAME; (Get-CimInstance Win32_DiskQuota | Where-Object { $_.QuotaVolume.DeviceID -eq 'C:' -and $_.User.Name -eq $n } | Select-Object -First 1 | "
                "ForEach-Object { \"$($_.DiskSpaceUsed) $($_.Limit)\" })")
        info("j: this account's use and limit on C:", me)
        used = int(me.split()[0]) if me.split() else 0
        check("j: this account's limit on C: is 900 GB", me.split()[1:] == [str(900 * 10**9)], me)
        # A limit just above what it has: a big file must not fit
        limit_gb = -(-int(used / 0.9 + 3 * 10**9) // 10**9)
        rc_rules(c, "j", {"quotas": {"disk_quota_bytes": limit_gb * 10**9}}, restart)
        rc_report(c, "j", device_id, "quotas", ("compliant",), 300, contains=f"{limit_gb} GB")
        big = Path(r"C:\rb-programs\big.bin")
        size = limit_gb * 10**9 - used + 10**9
        code, out = run(["fsutil", "file", "createnew", str(big), str(size)], 300)
        check(f"j: a file past the {limit_gb} GB limit doesn't fit", code != 0 and not big.exists(), f"exit {code} {out.strip()[-200:]}")
        big.unlink(missing_ok=True)
        rc_rules(c, "j", {}, restart)
        back = wait_for(lambda: quota_state() == state_before, 300, 10)
        check("j: without the rule the quota state of C: is as before", bool(back), f"before {state_before} now {quota_state()}")
        if state_before != "0":
            mine = ps("$n = $env:USERNAME; (Get-CimInstance Win32_DiskQuota | Where-Object { $_.QuotaVolume.DeviceID -eq 'C:' -and $_.User.Name -eq $n } | Select-Object -First 1).Limit")
            check("j: this account has no limit again", mine in ("18446744073709551615", "-1", ""), mine)
        code, out = run(["fsutil", "file", "createnew", str(big), str(size)], 300)
        check("j: the same file fits without the rule", code == 0, f"exit {code} {out.strip()[-200:]}")
        big.unlink(missing_ok=True)

    with section("j: uninstalling lifts the rules"):
        rc_rules(c, "j", {"disks": {"readonly": True, "hidden_partitions": ["R:"]}}, restart)
        on = wait_for(lambda: win_rc_values()["Deny_Write disks"] == "1", 240, 5)
        check("j: the rules hold before the uninstall", bool(on), win_rc_values())
        script = next(iter(sorted((WORK / "headless-win" / "zip").rglob("install.ps1"))), None)
        code, out = run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "-Uninstall"], 300)
        info("j: install.ps1 -Uninstall", f"exit {code} {out.strip()[-300:]}")
        check("j: after the uninstall the registry is as before", win_rc_values() == before, f"before {before} after {win_rc_values()}")
    diskpart([f"select vdisk file={vhd}", "detach vdisk"])


def linux_headless(c):
    """k: NeoDesk Headless of desktop_run (a neodesk-headless.yml run of
    the branch under test) from its deb, enrolled with a device token. It
    follows the server's rules over plain HTTP, as the Companion does on
    Windows."""
    folder = Path(os.environ.get("RUN_HEADLESS", "run-headless"))
    deb = next(iter(sorted(folder.glob("*amd64.deb")) or sorted(folder.glob("*.deb"))), None)
    check("k: the Headless build's deb is there", bool(deb), sorted(p.name for p in folder.glob("*")) if folder.exists() else str(folder))
    if not deb:
        return None
    code, out = sh(f"sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq '{deb}'", 900)
    check("k: NeoDesk Headless installs with its service", code == 0 and sh("systemctl is-active neodesk")[1].strip() == "active", out.strip()[-300:])
    status, made = c.json("POST", "/api/panel/tokens", {"name": "e2e headless"})
    token = made.get("token") or (made.get("data") or {}).get("token") or ""
    code, out = sh(f"sudo neodesk --enroll --server 127.0.0.1 --key '{server_key()}' --token '{token}' --api '{API}'", 120)
    info("k: neodesk --enroll", f"exit {code} {out.replace(token, '<token>').strip()[-300:]}")
    def headless_id():
        lines = sh("sudo neodesk --get-id")[1].strip().splitlines()
        found = lines[-1].strip() if lines else ""
        return found if re.fullmatch(r"\d{6,}", found) else None
    device_id = wait_for(headless_id, 60, 3) or ""
    listed = wait_for(lambda: device_listed(c, device_id), 150, 5) if device_id else None
    check("k: Headless is in the console's device list, enrolled by its token", bool(listed), f"ID {device_id} {short(listed)}")
    package = sh(f"dpkg-deb -f '{deb}' Package")[1].strip()
    files = [Path(f) for f in sh(f"dpkg -L '{package}'")[1].splitlines() if f.strip()]
    knows_audit = any(f.is_file() and not f.is_symlink() and os.access(f, os.R_OK) and b"nd-audit-file" in f.read_bytes() for f in files)
    info("k: the Headless package", f"{package}, {len(files)} paths")
    if knows_audit:
        device_audit_headless()
    elif REQUIRE_DEVICE_AUDIT:
        check("k: the Headless build has the device audit file", False)
    else:
        info("k: the Headless build has no device audit file; not required")
    return device_id if listed else None


LINUX_AUDIT = "/var/lib/neodesk-audit/device-audit.json"


def linux_audit_types():
    out = sh(f"sudo cat {LINUX_AUDIT} 2>/dev/null")[1]
    kinds = []
    for line in out.splitlines():
        try:
            kinds.append(json.loads(line)["neodesk"]["event"]["type"])
        except (ValueError, KeyError, TypeError):
            kinds.append(None)
    return kinds


def device_audit_headless():
    """k: the device audit file of NeoDesk Headless (neodeskapp/neodesk-client#270): the
    switch, the folder's rights, and the service's stop and start lines."""
    info("k: neodesk --option nd-audit-file Y", sh("sudo neodesk --option nd-audit-file Y")[1].strip()[-200:])
    on = wait_for(lambda: "client.audit_changed" in linux_audit_types(), 30, 2)
    check("k: switching the device audit file on is its first line",
          bool(on) and linux_audit_types()[:1] == ["client.audit_changed"], linux_audit_types())
    rights = sh("sudo stat -c '%U %G %a' /var/lib/neodesk-audit " + LINUX_AUDIT)[1].split()
    check("k: the folder is root's with 0750, the file root's with 0640",
          rights == ["root", "root", "750", "root", "root", "640"], rights)
    mark = len(linux_audit_types())
    sh("sudo systemctl stop neodesk", 120)
    stopped = linux_audit_types()[mark:]
    check("k: systemctl stop writes the stop line", "client.service.stopped" in stopped, stopped)
    sh("sudo systemctl start neodesk", 120)
    started = wait_for(lambda: "client.service.started" in linux_audit_types()[mark:], 60, 3)
    check("k: the service's start after it is written", bool(started), linux_audit_types()[mark:])


def scsi_debug_disk():
    _, out = sh("lsblk -dno NAME,MODEL | awk '$2 == \"scsi_debug\" {print $1}' | head -1")
    return out.strip()


def linux_disk_and_usage_rules(c, device_id):
    """k: the disk and usage rules on NeoDesk Headless: read-only removable
    disks (a removable scsi_debug disk), hidden partitions, disk health,
    bandwidth (a download from a user's slice), disk space per user (an
    ext4 image with user quotas) and allowed programs (apps of a user's
    systemd). Each rule is set as the server's default rule, its report and
    its effect checked, then lifted; at the end the package is removed
    with rules on, which must lift them too."""
    restart = lambda: sh("sudo systemctl restart neodesk")  # noqa: E731
    me = os.environ.get("USER") or sh("id -un")[1].strip()
    uid = sh("id -u")[1].strip()
    # One package per call: a missing one must not take the others along
    for package in ("smartmontools", "nftables", "linux-modules-extra-$(uname -r)"):
        code, out = sh(f"sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \"{package}\" 2>&1 | tail -2", 900)
        info(f"k: apt-get install {package}", f"exit {code} {out.strip()[-200:]}")
    code, out = sh("sudo modprobe scsi_debug removable=1 dev_size_mb=64 && sleep 5", 120)
    disk = scsi_debug_disk()
    check("k: a removable test disk (scsi_debug) is there", bool(disk), f"exit {code} {out.strip()[-200:]} {sh('lsblk -o NAME,RM,MODEL,TRAN')[1]}")
    stick = "/mnt/rbstick"
    if disk:
        sh(f"sudo mkfs.vfat /dev/{disk} >/dev/null && sudo mkdir -p {stick} && sudo mount -o uid={uid} /dev/{disk} {stick}")
    writable = lambda: sh(f"touch {stick}/probe && rm -f {stick}/probe")[0] == 0  # noqa: E731
    check("k: the test disk takes files before any rule", bool(disk) and writable())

    with section("k: read-only removable disks, hidden partitions and disk health"):
        rc_rules(c, "k", {"disks": {"readonly": True, "smart_monitoring": True, "hidden_partitions": [stick, "/"]}}, restart)
        report = rc_report(c, "k", device_id, "disks", ("compliant", "partial", "noncompliant", "unsupported"))
        info("k: the disk report", report)
        detail = report.get("detail", "")
        check("k: the report says the removable disks are read-only", "removable disks are read-only" in detail.lower(), detail)
        check(f"k: the report says {stick} is hidden and / stays visible", f"{stick} hidden from file managers" in detail and "/ stays visible" in detail, detail)
        check("k: the report says how the disks' health is", "healthy" in detail or "no health" in detail or "failing" in detail, detail)
        check("k: the kernel holds the test disk read-only", sh(f"cat /sys/block/{disk}/ro")[1].strip() == "1")
        check("k: its file system is mounted read-only now", sh(f"findmnt -no OPTIONS {stick}")[1].startswith("ro"), sh(f"findmnt -no OPTIONS {stick}")[1])
        check("k: it takes no files", not writable())
        props = sh(f"udevadm info --query=property --name=/dev/{disk}")[1]
        check("k: UDisks is told to ignore the hidden file system (UDISKS_IGNORE=1)", "UDISKS_IGNORE=1" in props, props[-300:])
        # Plugged in again: the udev rule makes it read-only as it appears
        sh(f"sudo umount {stick}; echo 1 | sudo tee /sys/block/{disk}/device/delete >/dev/null; sleep 2; "
           "for h in /sys/class/scsi_host/host*/scan; do echo '- - -' | sudo tee $h >/dev/null; done; sleep 5")
        disk = scsi_debug_disk()
        check("k: plugged in again, the disk is read-only from the start", bool(disk) and sh(f"cat /sys/block/{disk}/ro")[1].strip() == "1", disk)
        sh(f"sudo mount -o uid={uid} /dev/{disk} {stick}")
        rc_rules(c, "k", {}, restart)
        back = wait_for(lambda: sh(f"cat /sys/block/{disk}/ro")[1].strip() == "0", 240, 5)
        check("k: without the rules the disk is writable again", bool(back))
        sh(f"sudo mount -o remount,rw {stick}")
        check("k: and takes files", writable())
        check("k: the udev rules NeoDesk wrote are gone", sh("ls /etc/udev/rules.d/72-neodesk-readonly-disks.rules /etc/udev/rules.d/72-neodesk-hidden-partitions.rules 2>/dev/null")[1].strip() == "")
        props = sh(f"udevadm info --query=property --name=/dev/{disk}")[1]
        check("k: UDisks no longer ignores it", "UDISKS_IGNORE=1" not in props, props[-200:])

    with section("k: bandwidth per user (nftables)"):
        url = "https://speed.cloudflare.com/__down?bytes=60000000"

        def speed(slice_unit=True):
            where = f"--uid={me} --slice=user-{uid}.slice" if slice_unit else ""
            _, out = sh(f"sudo systemd-run --quiet {where} --wait --pipe curl -s -o /dev/null -m 15 -w '%{{speed_download}}' '{url}'", 60)
            try:
                return float(out.strip().splitlines()[-1].replace(",", "."))
            except (ValueError, IndexError):
                return 0.0
        free = speed()
        info("k: a download in the user's slice without a limit, bytes/s", f"{free:.0f}")
        rc_rules(c, "k", {"quotas": {"bandwidth_limit_bps": 8_000_000}}, restart)
        report = rc_report(c, "k", device_id, "quotas", ("compliant",), contains="8 Mbit/s")
        info("k: the usage limits report", report)
        check("k: the nftables table is loaded", sh("sudo nft list table inet neodesk_bandwidth")[0] == 0)
        limited = speed()
        info("k: the same download with 8 Mbit/s, bytes/s", f"{limited:.0f}")
        check("k: the user's download stays near 1 MB/s", 0 < limited <= 1_000_000 * 1.35 and limited < free / 3, f"{limited:.0f} B/s, without the limit {free:.0f} B/s")
        system = speed(False)
        check("k: a system service's download is not limited", system > 3_000_000, f"{system:.0f} B/s")
        rc_rules(c, "k", {}, restart)
        gone = wait_for(lambda: sh("sudo nft list table inet neodesk_bandwidth")[0] != 0, 240, 5)
        check("k: without the rule the table is gone", bool(gone))
        again = speed()
        check("k: and the user's download is fast again", again > 3_000_000, f"{again:.0f} B/s")

    with section("k: disk space per user (file system quotas)"):
        sh("sudo truncate -s 3G /var/tmp/rbq.img && sudo mkfs.ext4 -q -F -O quota -E quotatype=usrquota /var/tmp/rbq.img && "
           "sudo mkdir -p /home2 && sudo mount -o loop /var/tmp/rbq.img /home2 && sudo useradd -m -d /home2/rbq rbq")
        fits = lambda: sh("sudo -u rbq fallocate -l 1500M /home2/rbq/big; r=$?; sudo rm -f /home2/rbq/big; exit $r")  # noqa: E731
        check("k: 1.5 GB fit into the test user's home before the rule", fits()[0] == 0)
        rc_rules(c, "k", {"quotas": {"disk_quota_bytes": 1_000_000_000}}, restart)
        report = rc_report(c, "k", device_id, "quotas", ("compliant", "partial"), contains="1 GB for")
        info("k: the usage limits report", report)
        code, out = fits()
        check("k: 1.5 GB don't fit any more (Disk quota exceeded)", code != 0 and "quota" in out.lower(), out.strip()[-200:])
        rc_rules(c, "k", {}, restart)
        back = wait_for(lambda: fits()[0] == 0, 240, 10)
        check("k: without the rule they fit again", bool(back))

    with section("k: allowed programs (checked after the start)"):
        sh(f"sudo loginctl enable-linger {me}")
        wait_for(lambda: Path(f"/run/user/{uid}/bus").exists(), 60, 2)
        sh("cp /usr/bin/sleep /tmp/rbsleep && cp /usr/bin/sleep /tmp/rbsleep-ok")
        user = f"XDG_RUNTIME_DIR=/run/user/{uid} DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/{uid}/bus"

        def start(unit, exe):
            return sh(f"{user} systemd-run --user --slice=app.slice --unit={unit} {exe} 300")

        def active(unit):
            return sh(f"{user} systemctl --user is-active {unit}")[1].strip() == "active"
        rc_rules(c, "k", {"quotas": {"process_whitelist": ["rbsleep-ok"]}}, restart)
        report = rc_report(c, "k", device_id, "quotas", ("partial",), contains="Checked after the start")
        info("k: the usage limits report", report)
        time.sleep(3)
        start("app-rbtest-unlisted-1", "/tmp/rbsleep")
        start("app-rbtest-listed-2", "/tmp/rbsleep-ok")
        ended = wait_for(lambda: not active("app-rbtest-unlisted-1"), 20, 1)
        check("k: a program the desktop starts that isn't on the list is ended within seconds", bool(ended))
        check("k: a program on the list keeps running", active("app-rbtest-listed-2"))
        _, cgroup = sh(f"{user} systemctl --user show -p ControlGroup app-rbtest-listed-2")
        info("k: where the test apps run", cgroup.strip())
        info("k: the app's log about the programs", sh("sudo journalctl -u neodesk --no-pager | grep -i 'allowed program' | tail -5")[1])
        rc_rules(c, "k", {}, restart)
        time.sleep(20)
        start("app-rbtest-unlisted-3", "/tmp/rbsleep")
        time.sleep(8)
        check("k: without the rule the same program keeps running", active("app-rbtest-unlisted-3"))
        sh(f"{user} systemctl --user stop app-rbtest-listed-2 app-rbtest-unlisted-3; true")

    with section("k: removing the package lifts the rules"):
        rc_rules(c, "k", {"disks": {"readonly": True, "hidden_partitions": [stick]}, "quotas": {"bandwidth_limit_bps": 8_000_000}}, restart)
        rc_report(c, "k", device_id, "quotas", ("compliant",), contains="8 Mbit/s")
        check("k: the disk is read-only before the removal", sh(f"cat /sys/block/{disk}/ro")[1].strip() == "1")
        code, out = sh("sudo DEBIAN_FRONTEND=noninteractive apt-get remove -y -qq neodesk-headless", 300)
        info("k: apt-get remove", f"exit {code} {out.strip()[-200:]}")
        check("k: after the removal the disk is writable", sh(f"cat /sys/block/{disk}/ro")[1].strip() == "0")
        check("k: the nftables table is gone", sh("sudo nft list table inet neodesk_bandwidth")[0] != 0)
        check("k: NeoDesk's udev rules are gone", sh("ls /etc/udev/rules.d/ | grep -c neodesk")[1].strip() == "0", sh("ls /etc/udev/rules.d/")[1])


def locked_after_pairing(title):
    """b: the installed Companion's Server page is locked until Unlock. With
    no server yet Pair with code worked without it (the pairing above); now
    that the pairing set a server, Pair with code and Join a server open
    nothing, without leaving the page. Accessibility does not say whether a
    Flutter button is off, so this clicks them."""
    # The window gets narrow once paired; wide again, the buttons show.
    info("b: maximize the window", " ".join(ui("click", title, "Maximize")[1].split()))
    time.sleep(4)
    shot("companion-server-locked")
    texts = ui_dump(title, "ui-companion-server-locked.txt")
    has_server = any(t.startswith(("Connected to", "Not connected to")) for t in texts)
    opened = {}
    for button, mark in (("Pair with code", "Code"), ("Join a server", "Cancel")):
        info(f"b: click on {button} after the pairing", " ".join(ui("click", title, button)[1].split()))
        time.sleep(4)
        after = ui_dump(title, f"ui-companion-{button.split()[0].lower()}-after-pairing.txt")
        opened[button] = mark in after
        if opened[button]:
            shot(f"companion-{button.split()[0].lower()}-after-pairing")
            ui("keys", title, text="{ESC}")
            time.sleep(2)
    check("b: once paired, the locked Server page opens neither Pair with code nor Join a server until Unlock",
          has_server and not any(opened.values()), f"server shown: {has_server}; opened: {opened}")


def join_link_needs_unlock(app, title):
    """b: a join link (an invite opened on the computer) to another server,
    on the installed Companion that has a server now: the question says it
    needs Unlock, and Cancel leaves the server as it was."""
    before = cli(app, "--option", "custom-rendezvous-server")
    link = "neodesk://join/desk2.example.com/ABCDEF23"
    subprocess.Popen([str(app / "neodesk.exe"), link])
    time.sleep(10)
    shot("companion-join-link")
    texts = ui_dump(title, "ui-companion-join-link.txt")
    # The dump's names in full (ui_dump shortens them)
    full = (OUT / "ui-companion-join-link.txt").read_text(encoding="utf-8")
    asks = [line.split("	")[1] for line in full.splitlines() if "desk2.example.com" in line and line.count("	") >= 2]
    check("b: a join link to another server asks for Unlock first (administrator rights or the PIN)",
          any("needs administrator rights" in t for t in asks) and "Unlock" in texts, asks)
    info("b: click on Cancel", " ".join(ui("click", title, "Cancel")[1].split()))
    time.sleep(3)
    after = cli(app, "--option", "custom-rendezvous-server")
    check("b: after Cancel the Companion keeps its server", before != "" and after == before, f"before {before!r} after {after!r}")


def companion_setup_join(title, link, prefix):
    """The Companion's setup (Connect to your support team): the invite link
    typed in, Continue (and Continue anyway for the plain HTTP console),
    then Done. True once the window says the computer is connected."""
    texts = ui_dump(title, f"ui-{prefix}-setup.txt")
    check(f"{prefix}: the window opens on the Companion's setup, without an ID, a password or a pairing code",
          "Connect to your support team" in texts and "Invite link or code" in texts
          and not any(t.startswith(("Your support team adds this computer", "Pair with")) for t in texts), texts[:10])
    exit_code, out = ui("type", title, "Invite link or code", text=link)
    info(f"{prefix}: the invite link typed into the setup", " ".join(out.split()))
    info(f"{prefix}: click on Continue", " ".join(ui("click", title, "Continue")[1].split()))
    time.sleep(4)
    texts = ui_dump(title, f"ui-{prefix}-setup-continue.txt")
    if "Continue anyway" in texts:
        info(f"{prefix}: click on Continue anyway (the console runs on plain HTTP)", " ".join(ui("click", title, "Continue anyway")[1].split()))
    joined = wait_for(lambda: any(t.startswith("This computer is now connected to") for t in ui_dump(title, f"ui-{prefix}-setup-joined.txt")), 90, 5)
    shot(f"{prefix}-companion-joined")
    check(f"{prefix}: the setup joins the server with the invite", bool(joined))
    if joined:
        info(f"{prefix}: click on Done", " ".join(ui("click", title, "Done")[1].split()))
        time.sleep(4)
    return bool(joined)


def companion_tabs(title, file):
    texts = ui_dump(title, file)
    return texts, all(t in texts for t in ("Get help", "Messages", "My tickets"))


NOT_INSTALLED = "Support can reach this computer only while this window is open."


def win_pair(c, portal, invite):
    """b: a Companion installed by hand with its MSI and no SERVER (no
    install-time file): its window opens on the Companion's setup, an invite
    joins it, and its home has Get help, Messages and My tickets without the
    note of a Companion that isn't installed (#718)."""
    title = "NeoDesk Companion"
    name, digest = companion_asset("windows", "x86_64", "msi")
    url = next((i["url"] for i in portal.get("installers", []) if i.get("url", "").endswith(name)), "")
    status, _, body = fetch(url) if url else (0, None, b"")
    check("b: the console serves the Companion's MSI from the imported release", status == 200 and sha256(body) == digest, f"HTTP {status} {url}")
    msi = WORK / name
    msi.write_bytes(body)
    exit_code, out = run(["msiexec", "/i", str(msi), "/qn", "/norestart", "/l*v", str(OUT / "companion-msi.log")], 600)
    app = PF / "NeoDesk Companion"
    check("b: the MSI installs NeoDesk Companion with its service", exit_code == 0 and bool(wait_for(lambda: service("NeoDesk Companion") == "Running", 120, 3)), f"msiexec exit {exit_code} service {service('NeoDesk Companion')}")
    check("b: without SERVER the MSI writes no install-time file", not (app / "neodesk-install.txt").exists())
    time.sleep(8)
    device_id = cli(app, "--get-id")
    info("b: this computer's ID", device_id)
    window = subprocess.Popen([str(app / "neodesk.exe")])
    time.sleep(15)
    titles = windows()
    check("b: the Companion's window says NeoDesk Companion", any(t.endswith(":" + title) for t in titles), titles)
    shot("companion-before-join")
    if companion_setup_join(title, invite["link"], "b"):
        texts, tabs = companion_tabs(title, "ui-companion-home.txt")
        shot("companion-home")
        check("b: after the setup the window shows Get help, Messages and My tickets", tabs, texts[:12])
        check("b: the installed app has no note that it isn't installed", NOT_INSTALLED not in texts and "Install" not in texts, texts[:12])
    listed = wait_for(lambda: device_listed(c, device_id), 90, 3)
    check("b: the Companion shows up in the console's device list", bool(listed), short(listed))
    check("b: the app took the server from the invite (ID server, key)",
          cli(app, "--option", "custom-rendezvous-server").startswith("127.0.0.1") and cli(app, "--option", "key") == server_key(),
          f"ID server {cli(app, '--option', 'custom-rendezvous-server')} API {cli(app, '--option', 'api-server')}")
    check("b: the server sees the Companion online", online(device_id), short(peer(device_id), ("id", "last_online", "hostname")))
    kill_tree(window.pid)


def win_program(c, portal):
    """b: the Companion's program .exe from the release, started without
    installing it (#718): the Companion's setup, an invite, the home with
    Get help, Messages and My tickets under the note that support reaches
    the computer only while the window is open, then Install, which installs
    it as the Companion of that server with the same ID."""
    title = "NeoDesk Companion"
    invite = make_invite(c, "E2E program")
    name, digest = companion_asset("windows", "x86_64", "exe")
    url = next((i["url"] for i in portal.get("installers", []) if i.get("url", "").endswith(name)), "")
    status, _, body = fetch(url) if url else (0, None, b"")
    check("b: the console serves the Companion's program .exe from the imported release", status == 200 and sha256(body) == digest, f"HTTP {status} {url}")
    if status != 200:
        return
    program = WORK / name
    program.write_bytes(body)
    app = PF / "NeoDesk Companion"
    _, answer = c.json("GET", "/api/devices")
    before_ids = {str(d.get("id")) for d in ((answer.get("data") or {}).get("devices") or answer.get("devices") or [])}
    window = subprocess.Popen([str(program)])
    time.sleep(20)
    titles = windows()
    check("b: the program's window says NeoDesk Companion", any(t.endswith(":" + title) for t in titles), titles)
    shot("program-before-join")
    if not companion_setup_join(title, invite["link"], "b"):
        kill_tree(window.pid)
        return
    texts, tabs = companion_tabs(title, "ui-program-home.txt")
    shot("program-home")
    check("b: the program shows Get help, Messages and My tickets", tabs, texts[:12])
    check("b: a note says support reaches the computer only while the window is open, with Install",
          any(t.startswith(NOT_INSTALLED) for t in texts) and "Install" in texts, texts[:12])
    for tab in ("Messages", "My tickets"):
        info(f"b: click on {tab}", " ".join(ui("click", title, tab)[1].split()))
        time.sleep(3)
        tab_texts = ui_dump(title, f"ui-program-{tab.split()[-1].lower()}.txt")
        check(f"b: the note stays above {tab}", any(t.startswith(NOT_INSTALLED) for t in tab_texts), tab_texts[:10])
    check("b: nothing is installed by the start", not app.exists() and not service("NeoDesk Companion"),
          f"folder {app.exists()} service {service('NeoDesk Companion')!r}")
    _, answer = c.json("GET", "/api/devices")
    after_ids = {str(d.get("id")) for d in ((answer.get("data") or {}).get("devices") or answer.get("devices") or [])}
    new_ids = sorted(after_ids - before_ids)
    device_id = new_ids[0] if len(new_ids) == 1 else ""
    info("b: the program's ID, the device the join added", f"{device_id} (new: {new_ids})")
    _, detail = c.json("GET", f"/api/onboard/invites/{invite['invite']['id']}")
    check("b: the invite names the program's computer", bool(device_id) and device_id in json.dumps(detail), json.dumps(detail)[:300])
    check("b: the program is online at the server before the install", bool(device_id) and online(device_id), short(peer(device_id), ("id", "last_online", "hostname")))

    with section("b: Install in the program's window"):
        info("b: click on Install", " ".join(ui("click", title, "Install")[1].split()))
        installed = wait_for(lambda: service("NeoDesk Companion") == "Running" and (app / "neodesk.exe").exists(), 300, 5)
        check("b: Install installs NeoDesk Companion with its service", bool(installed), f"service {service('NeoDesk Companion')!r} folder {app.exists()}")
        if not installed:
            kill_tree(window.pid)
            return
        text = (app / "neodesk-install.txt").read_text(encoding="utf-8", errors="replace") if (app / "neodesk-install.txt").exists() else ""
        info("b: neodesk-install.txt", text)
        check("b: the install-time file makes it the Companion of this server, with no token",
              "companion=Y" in text and "127.0.0.1" in text and "token=" not in text and "admission=" not in text)
        time.sleep(15)
        check("b: the installed Companion keeps the program's ID", cli(app, "--get-id") == device_id, f"{cli(app, '--get-id')} was {device_id}")
        titles = windows()
        check("b: the program closed and the installed window opened", any(t.endswith(":" + title) for t in titles) and window.poll() is not None, titles)
        texts = ui_dump(title, "ui-program-installed.txt")
        shot("program-installed")
        check("b: the installed window says it is installed", any(t.startswith("The app is installed.") for t in texts), texts[:10])
        check("b: the server sees the installed Companion online", online(device_id, 180), short(peer(device_id), ("id", "last_online", "hostname")))
    kill_tree(window.pid)
    for line in processes():
        if "neodesk.exe" in line and "Program Files" not in line:
            kill_tree(line.split("/", 1)[0])


# --- Linux ---------------------------------------------------------------

ROOT_ENV = ["sudo", "env", "-i", "PATH=/usr/sbin:/usr/bin:/sbin:/bin", "HOME=/root"]


def sh(script, timeout=300, **kw):
    return run(["bash", "-c", script], timeout, **kw)


def linux_invite(c, invite, label):
    """a on Linux: the invite's install command."""
    code = invite["code"]
    page, name, body = invite_page(code, label, "linux", "x64", "deb")
    command = page.get("install_command", "")
    check("a: the invite's page gives the install command", command == f"curl -fsSL '{CONSOLE}/join/{code}/install.sh' | sudo sh", command)
    status, _, script = fetch(f"{CONSOLE}/join/{code}/install.sh")
    (OUT / "install.sh").write_bytes(script)
    code_limit_pause()
    # The runner's sudo keeps the caller's environment (its home and config
    # folder); a person's sudo does not, and neither does the service.
    as_root = command.replace("| sudo sh", "| sudo env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin HOME=/root sh")
    exit_code, out = sh(as_root, 900)
    (OUT / "install-sh.log").write_text(out, encoding="utf-8")
    check("a: the install command installs NeoDesk Desktop and joins", exit_code == 0, f"exit {exit_code} {out.strip()[-500:]}")
    _, version = sh("dpkg-query -W -f '${Package} ${Version}' neodesk")
    check("a: the installed package is the release's NeoDesk Desktop", version.startswith("neodesk " + DESKTOP_TAG.split("-v", 1)[1].split("-")[0]), version)
    _, entry = sh("grep -m1 '^Name=' /usr/share/applications/neodesk.desktop")
    check("a: its launcher entry says NeoDesk Desktop", entry.strip() == "Name=NeoDesk Desktop", entry.strip())
    _, device_id = run(ROOT_ENV + ["neodesk", "--get-id"], 60)
    device_id = device_id.strip().splitlines()[-1] if device_id.strip() else ""
    info("a: this computer's ID", device_id)
    listed = wait_for(lambda: device_listed(c, device_id), 60, 3)
    check("a: the computer shows up in the console's device list", bool(listed), short(listed))
    info("a: the device as the console shows it", short(device_of(c, device_id)))
    _, rendezvous = run(ROOT_ENV + ["neodesk", "--option", "custom-rendezvous-server"], 60)
    _, key = run(ROOT_ENV + ["neodesk", "--option", "key"], 60)
    check("a: the app took the server from the invite (ID server, key)",
          rendezvous.strip().splitlines()[-1:] and rendezvous.strip().splitlines()[-1].startswith("127.0.0.1") and key.strip().splitlines()[-1:] == [server_key()],
          f"ID server {rendezvous.strip()[-60:]}")
    status, detail = c.json("GET", f"/api/onboard/invites/{invite['invite']['id']}")
    used = detail.get("invite") or {}
    check("a: the invite is used up and names the computer", used.get("uses_left") == 0 and device_id in json.dumps(detail), f"HTTP {status} uses left {used.get('uses_left')}")
    # The runner has no desktop session, so the service starts no --server;
    # one under Xvfb with the service's config goes online instead.
    seen = False
    for attempt in range(1, 4):
        # xvfb-run does not always come up on the runner
        sh("sudo env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin HOME=/root nohup xvfb-run -a neodesk --server >> '%s' 2>&1 &" % (OUT / "linux-desktop-server.log"))
        seen = online(device_id, 75)
        info("a: neodesk --server under Xvfb", f"start {attempt}: {'online' if seen else 'not online'}")
        if seen:
            break
        sh("sudo pkill -f 'neodesk --server'; sudo pkill -f xvfb-run; sudo pkill Xvfb; true")
        time.sleep(3)
    check("a: the server sees the computer online", seen, short(peer(device_id), ("id", "last_online", "hostname")))
    _, procs = sh("pgrep -af neodesk | grep -v neodesk-server | cut -c1-160")
    info("a: processes", procs.splitlines())
    return device_id


def linux_quick_support(c, support, label, page):
    """d on Linux: the link's run command, under Xvfb."""
    code, session_id = support["code"], support["session"]["id"]
    command = page.get("run_command", "")
    check("d: the link's page gives the run command", command == f"curl -fsSL '{CONSOLE}/s/{code}/run.sh' | sh", command)
    status, _, script = fetch(f"{CONSOLE}/s/{code}/run.sh")
    (OUT / "run.sh").write_bytes(script)
    code_limit_pause()
    sh("Xvfb :77 -screen 0 1280x800x24 >/dev/null 2>&1 &")
    time.sleep(3)
    env = dict(os.environ, DISPLAY=":77")
    log = (OUT / "run-sh.log").open("ab")
    t0 = time.monotonic()
    app = subprocess.Popen(["bash", "-c", command], env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    window_watch = Until(lambda: "NeoDesk Companion" in sh("DISPLAY=:77 xdotool search --name '.' getwindowname %@ 2>/dev/null | sort -u")[1].splitlines(), t0, 240, 1)

    def state():
        _, answer = c.json("GET", f"/api/support/sessions/{session_id}")
        return answer.get("session") or {}

    opened = wait_for(lambda: state().get("status") not in (None, "", "waiting") and state(), 180, 3)
    to_session = time.monotonic() - t0 if opened else None
    info("d: the session once the app took the link", short(opened, ("status", "device_id", "hostname", "platform", "redeemed_at", "password_ready")))
    check("d: the run command starts a quick support session that registers with the server", bool(opened) and opened.get("status") in ("opened", "asking", "allowed"), short(state(), ("status", "redeemed_at")))
    time.sleep(8)
    _, titles = sh("DISPLAY=:77 xdotool search --name '.' getwindowname %@ 2>/dev/null | sort -u")
    check("d: the quick support window says NeoDesk Companion", "NeoDesk Companion" in titles.splitlines(), titles.splitlines()[:10])
    device_id = state().get("device_id")
    info("d: quick support", f"{seconds_text(to_session, 180)} from the run command to the session at the server, "
         f"{seconds_text(key_taken_after(device_id, t0), 240)} to online ({device_id or 'no device yet'}), {seconds_text(window_watch.result(), 240)} to the window")
    shot("linux-quick-support")
    _, procs = sh("pgrep -af neodesk | grep -v neodesk-server | cut -c1-200")
    info("d: processes", procs.splitlines())
    _, installed = sh("ls /opt 2>/dev/null; systemctl list-unit-files 'neodesk-companion*' --no-legend 2>/dev/null")
    check("d: nothing is installed by the start", "neodesk-companion" not in installed, installed.split())
    status, _ = c.json("DELETE", f"/api/support/sessions/{session_id}")
    info("d: session ended from the console", f"HTTP {status} {short(state(), ('status', 'ended_by'))}")
    sh("pkill -f neodesk-quick-support; true")
    try:
        os.killpg(app.pid, 15)
    except Exception:  # noqa: BLE001
        pass


LINUX_APP = "/usr/share/neodesk/neodesk"


def linux_app(*args, timeout=60):
    """The installed Companion's command line as root: its last line."""
    _, out = run(ROOT_ENV + [LINUX_APP, *args], timeout)
    lines = [line.strip() for line in out.splitlines() if line.strip()]
    return lines[-1] if lines else ""


def set_server_by_cli(set_option):
    """The console's server, key and API address, with no token: what the
    Companion's own setup by hand sets."""
    for option, value in (("custom-rendezvous-server", "127.0.0.1"), ("relay-server", "127.0.0.1"), ("api-server", API), ("key", server_key())):
        set_option(option, value)


def linux_pair(c, portal):
    """b on Linux: the Companion's Linux files from the console put in place
    by hand, joined to the console without a token, so it waits for
    approval, and approved from the console."""
    file = companion_file(portal, "linux", "x86_64", "tar.gz", "Linux files")
    if not file:
        return
    unpacked = WORK / "linux-companion"
    exit_code, out = sh(f"mkdir -p '{unpacked}' && tar -xzf '{file}' -C '{unpacked}' && sudo cp -a '{unpacked}/root/.' /")
    check("b: the Companion's Linux files go into /usr/share/neodesk", exit_code == 0 and Path(LINUX_APP).exists(), out.strip()[-300:])
    # What the package would pull in (the same as NeoDesk Desktop's deb).
    deb = next(iter(sorted(release_dir(DESKTOP_TAG).glob("*.deb"))), None)
    _, depends = sh(f"dpkg-deb -f '{deb}' Depends") if deb else (1, "")
    names = [re.split(r"[\s(]", alt.split("|")[0].strip())[0] for alt in depends.split(",") if alt.strip()]
    # Ubuntu 24.04 names some of them with t64, 22.04 without.
    exit_code, out = sh("missing=''; for p in " + " ".join(names) + "; do "
                        "sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq \"$p\" >/dev/null 2>&1 || "
                        "sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq \"${p%t64}\" >/dev/null 2>&1 || missing=\"$missing $p\"; "
                        "done; echo \"missing:$missing\"; [ -z \"$missing\" ]", 900)
    info("b: the package's dependencies", f"exit {exit_code} {names} {out.strip()[-200:]}")
    # The runner has no desktop session: the service's --server as root
    # under Xvfb, as the a part runs NeoDesk Desktop.
    sh("Xvfb :77 -screen 0 1280x800x24 >/dev/null 2>&1 &")
    time.sleep(3)
    log = OUT / "linux-companion-server.log"
    device_id = ""
    for attempt in range(1, 4):
        sh(f"sudo env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin HOME=/root DISPLAY=:77 nohup {LINUX_APP} --server >> '{log}' 2>&1 &")
        device_id = wait_for(lambda: re.fullmatch(r"\d{6,}", linux_app("--get-id")) and linux_app("--get-id"), 40, 2) or ""
        info("b: neodesk --server as root", f"start {attempt}: ID {device_id or 'none'}")
        if device_id:
            break
        sh(f"sudo pkill -f '^{LINUX_APP} --server'; true")
        time.sleep(3)
    check("b: the Companion's --server runs and answers on its IPC", bool(device_id), device_id)
    if not device_id:
        return
    set_server_by_cli(lambda option, value: linux_app("--option", option, value))
    rendezvous, key = linux_app("--option", "custom-rendezvous-server"), linux_app("--option", "key")
    check("b: the Companion takes the console's server and key through its command line", rendezvous == "127.0.0.1" and key == server_key(), f"ID server {rendezvous!r} key matches: {key == server_key()}")
    # The window, for the screenshots; its text is not read on Linux.
    sh(f"sudo env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin HOME=/root DISPLAY=:77 nohup {LINUX_APP} >> '{OUT / 'linux-companion-window.log'}' 2>&1 &")
    approve_waiting(c, "b", device_id, lambda: standing_by(lambda option: linux_app("--option", option)), how="joined without a token")
    check("b: the server sees the Companion online", online(device_id), short(peer(device_id), ("id", "last_online", "hostname")))
    _, procs = sh("pgrep -af neodesk | grep -v neodesk-server | cut -c1-160")
    info("b: processes", procs.splitlines())
    sh(f"sudo pkill -f '^{LINUX_APP}'; true")


# --- macOS ---------------------------------------------------------------

def mac_quick_support(c, support, label):
    """d on macOS: the link's disk image, its app started from the image
    with the link."""
    import platform

    code, session_id = support["code"], support["session"]["id"]
    page, files = support_page(code, label)
    arch = "arm64" if platform.machine() == "arm64" else "x64"
    name, body = files.get(("macos", arch, "dmg"), ("", b""))
    if not body:
        return
    image = WORK / name
    image.write_bytes(body)
    mac_notarised("d: the link's disk image", image, image)
    mount = WORK / "quick-support-image"
    exit_code, out = run(["hdiutil", "attach", "-nobrowse", "-readonly", "-mountpoint", str(mount), str(image)], 120)
    apps = sorted(p.name for p in mount.glob("*.app"))
    check("d: the disk image holds NeoDesk Companion.app", exit_code == 0 and apps == ["NeoDesk Companion.app"], f"hdiutil exit {exit_code} {sorted(p.name for p in mount.iterdir()) if mount.exists() else out[-200:]}")
    binary = mount / "NeoDesk Companion.app" / "Contents" / "MacOS" / "NeoDesk Companion"
    log = (OUT / "mac-quick-support.log").open("ab")
    code_limit_pause()
    t0 = time.monotonic()
    app = subprocess.Popen([str(binary), support["deep_link"]], stdout=log, stderr=subprocess.STDOUT)

    def state():
        _, answer = c.json("GET", f"/api/support/sessions/{session_id}")
        return answer.get("session") or {}

    opened = wait_for(lambda: state().get("status") not in (None, "", "waiting") and state(), 150, 3)
    to_session = time.monotonic() - t0 if opened else None
    info("d: the session once the app took the link", short(opened, ("status", "device_id", "hostname", "platform", "redeemed_at", "password_ready")))
    check("d: the app started from the image with the link runs a quick support session that registers with the server", bool(opened) and opened.get("status") in ("opened", "asking", "allowed"), short(state(), ("status", "redeemed_at")))
    time.sleep(10)
    _, listed = run(["swift", str(HERE / "windows.swift"), "neodesk"], 180)
    info("d: windows", listed.splitlines()[:8])
    check("d: the quick support window belongs to NeoDesk Companion", any(line.split("\t")[2:3] == ["NeoDesk Companion"] for line in listed.splitlines()), [line.split("\t")[2:4] for line in listed.splitlines()][:6])
    device_id = state().get("device_id")
    info("d: quick support", f"{seconds_text(to_session, 150)} from the start to the session at the server, "
         f"{seconds_text(key_taken_after(device_id, t0), 150)} to online ({device_id or 'no device yet'}); the window is not timed on macOS")
    shot("mac-quick-support")
    _, procs = run(["pgrep", "-fl", "NeoDesk"], 30)
    info("d: processes", procs.splitlines()[:8])
    check("d: nothing is installed by the start", not Path("/Applications/NeoDesk Companion.app").exists() and not list(Path("/Library/LaunchDaemons").glob("sk.neode.*")),
          sorted(p.name for p in Path("/Applications").glob("NeoDesk*")))
    status, _ = c.json("DELETE", f"/api/support/sessions/{session_id}")
    info("d: session ended from the console", f"HTTP {status} {short(state(), ('status', 'ended_by'))}")
    time.sleep(8)
    shot("mac-quick-support-ended")
    app.kill()
    run(["pkill", "-f", "NeoDesk Companion"], 30)
    time.sleep(3)
    run(["hdiutil", "detach", str(mount), "-force"], 60)


MAC_APP = Path("/Applications/NeoDesk Companion.app")
MAC_BIN = MAC_APP / "Contents" / "MacOS" / "NeoDesk Companion"


def mac_app(*args, timeout=60):
    """The installed Companion's command line as root (its IPC reaches the
    --server of the signed-in user): its last line."""
    _, out = run(["sudo", str(MAC_BIN), *args], timeout)
    lines = [line.strip() for line in out.splitlines() if line.strip()]
    return lines[-1] if lines else ""


def mac_pair(c, portal):
    """b on macOS: the Companion's app from the console copied to
    /Applications, its --server started as the signed-in user, joined to the
    console without a token, so it waits for approval, and approved from the
    console."""
    import platform

    arch = "arm64" if platform.machine() == "arm64" else "x64"
    file = companion_file(portal, "macos", arch, "tar.gz", "macOS app")
    if not file:
        return
    unpacked = WORK / "mac-companion"
    unpacked.mkdir(exist_ok=True)
    exit_code, out = run(["tar", "-xzf", str(file), "-C", str(unpacked)], 300)
    apps = sorted(unpacked.glob("*/NeoDesk Companion.app"))
    if apps:
        exit_code, out = run(["sudo", "cp", "-R", str(apps[0]), "/Applications/"], 300)
    check("b: NeoDesk Companion.app goes into /Applications", bool(apps) and exit_code == 0 and MAC_BIN.exists(), f"{[str(p) for p in apps]} {out.strip()[-200:]}")
    if not MAC_BIN.exists():
        return
    server = subprocess.Popen([str(MAC_BIN), "--server"], stdout=(OUT / "mac-companion-server.log").open("ab"), stderr=subprocess.STDOUT)
    device_id = wait_for(lambda: re.fullmatch(r"\d{6,}", mac_app("--get-id")) and mac_app("--get-id"), 90, 3) or ""
    info("b: this computer's ID", device_id)
    check("b: the Companion's --server runs and answers on its IPC", bool(device_id), mac_app("--get-id"))
    if not device_id:
        server.kill()
        return
    set_server_by_cli(lambda option, value: mac_app("--option", option, value))
    rendezvous, key = mac_app("--option", "custom-rendezvous-server"), mac_app("--option", "key")
    check("b: the Companion takes the console's server and key through its command line", rendezvous == "127.0.0.1" and key == server_key(), f"ID server {rendezvous!r} key matches: {key == server_key()}")
    # The window, for the screenshots; its text is not read on macOS.
    window = subprocess.Popen([str(MAC_BIN)], stdout=(OUT / "mac-companion-window.log").open("ab"), stderr=subprocess.STDOUT)
    approve_waiting(c, "b", device_id, lambda: standing_by(lambda option: mac_app("--option", option)), how="joined without a token")
    check("b: the server sees the Companion online", online(device_id), short(peer(device_id), ("id", "last_online", "hostname")))
    _, procs = run(["pgrep", "-fl", "NeoDesk"], 30)
    info("b: processes", procs.splitlines()[:8])
    window.kill()
    server.kill()
    run(["pkill", "-f", "NeoDesk Companion"], 30)


# --- Companion updates -----------------------------------------------------

# The release the update parts update to: a second build run's signed
# bundle, which the stand-in serves only once the part publishes it
# (NEXT_RELEASES has the layout of RELEASES).
COMPANION_NEXT_TAG = os.environ.get("COMPANION_NEXT_TAG", "")
NEXT_RELEASES = Path(os.environ.get("NEXT_RELEASES", "") or WORK / "no-next-releases")
# win-update-embedded: the repository the console builds embedded
# Companions from (this one, a copy of the client source with the tags
# COMPANION_TAG and COMPANION_NEXT_TAG) and the job's token for its build
# workflow.
CLIENT_REPO = os.environ.get("E2E_CLIENT_REPO", "")
UPDATE_PARTS = ("win-update", "win-update-embedded", "mac-update", "mac-update-embedded")
# The console's client API port, which the apps talk to (the Silent
# install's API property). The API port (API) answers this machine with
# the whole API, which has no update files.
CLIENT_API = "http://127.0.0.1:21121"
# win-update-embedded: the console's custom.txt signing seed, made for this
# job only.
SEED = ""
SERVER_OPTIONS = ("custom-rendezvous-server", "relay-server", "api-server", "key")
# What neodesk.exe --option answers in a build with settings turned off.
SETTINGS_OFF = "Changing settings is turned off"
# How long an installed Companion may take from the restart of its service
# to running the new version: its update window opens 30 s after the
# start, then the download and the install.
UPDATE_WITHIN = 8 * 60
# An embedded build on GitHub Actions, from the dispatch to the files.
BUILD_WITHIN = 170 * 60


def tag_version(tag):
    return tag.split("-v", 1)[1] if "-v" in tag else ""


def manifest_asset(manifest, platform, arch, ext):
    arch = {"x64": "x86_64", "arm64": "aarch64"}.get(arch, arch)
    for a in manifest.get("assets", []):
        if a.get("platform") == platform and a.get("arch") == arch and a["name"].lower().endswith("." + ext):
            return a
    return {}


def publish_next_release():
    """Puts COMPANION_NEXT_TAG where the stand-in serves it, published now."""
    source = NEXT_RELEASES / REPO
    target = RELEASES / REPO
    shutil.copytree(source / COMPANION_NEXT_TAG, target / COMPANION_NEXT_TAG, dirs_exist_ok=True)
    release = json.loads((source / f"{COMPANION_NEXT_TAG}.json").read_text(encoding="utf-8"))
    import datetime

    release["published_at"] = release["created_at"] = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    release["id"] = 2
    (target / f"{COMPANION_NEXT_TAG}.json").write_text(json.dumps(release, indent=1), encoding="utf-8")


def api_host_downloads(folder):
    """The release files at api.github.com, which leads to the stand-in,
    instead of github.com, which stays GitHub's (the import takes both)."""
    for file in Path(folder).rglob("*.json"):
        text = file.read_text(encoding="utf-8")
        if '"browser_download_url"' in text:
            file.write_text(text.replace('"https://github.com/', '"https://api.github.com/'), encoding="utf-8")


def auto_import(c):
    status, answer = c.json("GET", "/api/companion-releases/auto-import")
    return answer if status == 200 else {}


def version_counts(answer, kind):
    return {v.get("version"): v.get("count") for v in answer.get("versions", []) if v.get("kind") == kind}


def import_release(c, tag, prefix):
    """POST /api/companion-releases/sync imports tag; the automatic import
    a minute after the start may have taken it first (409)."""
    status, answer = sync_release(c)
    taken = status == 201 and answer.get("tag") == tag
    if status == 409:
        taken = listed_releases(c)[:1] == [tag]
        info(f"{prefix}: the automatic import had taken {tag} already", answer.get("error"))
    check(f"{prefix}: the console imports {tag}", taken, f"HTTP {status} tag {answer.get('tag')} error {answer.get('error')}")
    state = auto_import(c)
    check(f"{prefix}: /api/companion-releases/auto-import offers {tag} to installed Companions", state.get("offered") == tag,
          f"offered {state.get('offered')} last import {state.get('last_import')} paused {state.get('paused')}")
    return taken


def zip_programs(data):
    """The .exe and .dll files of a Windows build's zip, by their path below
    the folder that holds neodesk.exe: {path: sha256}."""
    archive = zipfile.ZipFile(io.BytesIO(data))
    names = archive.namelist()
    exe = next((n for n in names if n.replace("\\", "/").rsplit("/", 1)[-1].lower() == "neodesk.exe"), "")
    if not exe:
        return {}
    prefix = exe[: len(exe) - len("neodesk.exe")]
    return {n[len(prefix):]: sha256(archive.read(n)) for n in names
            if n.startswith(prefix) and not n.endswith("/") and n.lower().endswith((".exe", ".dll"))}


def differing(app, programs):
    """The files of programs that the install folder does not have as they are."""
    out = []
    for rel, digest in programs.items():
        file = Path(app) / rel
        if not file.is_file() or sha256(file.read_bytes()) != digest:
            out.append(rel)
    return out


def server_settings(app):
    return {option: cli(app, "--option", option) for option in SERVER_OPTIONS}


def uninstall_entries():
    return ps("foreach ($root in 'HKLM:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Uninstall', 'HKLM:\\SOFTWARE\\WOW6432Node\\Microsoft\\Windows\\CurrentVersion\\Uninstall') { "
              "Get-ChildItem $root -ErrorAction SilentlyContinue | ForEach-Object { Get-ItemProperty $_.PSPath } | "
              "Where-Object { $_.DisplayName -like 'NeoDesk*' } | ForEach-Object { \"$($_.PSChildName)=$($_.DisplayName) $($_.DisplayVersion)\" } }").splitlines()


def app_log_lines(pattern=r"update|manifest", limit=40):
    """The Companion's own log lines about its update, from every folder the
    apps log to."""
    roots = [Path(os.environ.get("ProgramData", r"C:\ProgramData")), Path(r"C:\Windows\System32\config\systemprofile\AppData\Roaming"),
             Path(os.environ.get("APPDATA", ""))]
    lines = []
    for root in roots:
        try:
            for file in sorted([*root.glob("NeoDesk*/log/**/*"), *root.glob("NeoDesk*/*/*.log")]):
                if file.is_file():
                    for line in file.read_text(encoding="utf-8", errors="replace").splitlines():
                        if re.search(pattern, line, re.I) and "sysinfo updated" not in line:
                            lines.append(f"{file.parent.name}: {line.strip()[:300]}")
        except OSError:
            continue
    return lines[-limit:]


def approve_if_waiting(c, prefix, device_id):
    """A Companion that joined without a token waits for approval (managed
    mode): approves it the way the console's QR scan does."""
    def pending():
        _, answer = c.json("GET", "/api/enrollment/pending")
        return device_id in json.dumps(answer)

    def known():
        return pending() or device_listed(c, device_id)

    wait_for(known, 150, 3)
    if pending():
        status, answer = c.json("POST", "/api/companion-pairing/activate", {"device_id": device_id, "display_name": "E2E Companion"})
        check(f"{prefix}: the console approves the waiting Companion", status == 200 and answer.get("success") is True, f"HTTP {status} {answer}")
    else:
        info(f"{prefix}: the Companion does not wait for approval", short(device_listed(c, device_id)))


def restart_and_update(c, prefix, kind, app, device_id, settings, old_version, new_version, new_programs, old_programs):
    """Restarts the Companion's service and waits until it runs the new
    version: the heartbeats say so, the program files are the new build's,
    and it kept its ID and its server."""
    t0 = time.monotonic()
    out = ps("Restart-Service -Name 'NeoDesk Companion' -Force -ErrorAction Continue; (Get-Service -Name 'NeoDesk Companion').Status", 180)
    info(f"{prefix}: the Companion's service restarted", out)

    def updated():
        counts = version_counts(auto_import(c), kind)
        return counts.get(new_version) and not counts.get(old_version) and not differing(app, new_programs)

    done = wait_for(updated, UPDATE_WITHIN, 10)
    took = time.monotonic() - t0
    counts = version_counts(auto_import(c), kind)
    info(f"{prefix}: from the restart to the new version", f"{took:.0f} s" if done else f"more than {UPDATE_WITHIN} s")
    check(f"{prefix}: the heartbeats name {kind} {new_version} and none {old_version}", counts.get(new_version) and not counts.get(old_version),
          f"versions {auto_import(c).get('versions')}")
    left = differing(app, new_programs)
    check(f"{prefix}: the installed program files are the {new_version} build's", new_programs and not left,
          f"{len(new_programs)} programs, {len(left)} not the new build's: {left[:6]}; still the old build's: {[r for r in left if r in old_programs and not differing(app, {r: old_programs[r]})][:6]}")
    wait_for(lambda: service("NeoDesk Companion") == "Running", 120, 3)
    check(f"{prefix}: the service NeoDesk Companion runs after the update", service("NeoDesk Companion") == "Running", service("NeoDesk Companion"))
    after = cli(app, "--get-id")
    check(f"{prefix}: the Companion keeps its ID", after == device_id, f"before {device_id} after {after}")
    now = server_settings(app)
    if any(SETTINGS_OFF in value for value in settings.values()):
        # An embedded profile turns settings off, and with them the
        # command line's --option: its server is compiled in, and the
        # Companion reaching this server after the update shows it kept it.
        info(f"{prefix}: the command line does not read the settings of this build", now)
    else:
        check(f"{prefix}: the Companion keeps its server settings", now == settings and now.get("key") == server_key(),
              f"before {settings} after {now}")
    check(f"{prefix}: the server sees the updated Companion online", online(device_id), short(peer(device_id), ("id", "last_online", "hostname")))
    info(f"{prefix}: processes after the update", processes())
    info(f"{prefix}: the Companion's log about the update", app_log_lines())
    return done


def win_update_generic(c):
    """A generic Companion of COMPANION_TAG installed with its MSI (the
    console's Silent install) or its exe, updated to COMPANION_NEXT_TAG
    from the server after the import."""
    prefix = f"u {MODE}"
    t_start = time.monotonic()
    if not import_release(c, COMPANION_TAG, prefix):
        return
    app = PF / "NeoDesk Companion"
    old_manifest = companion_manifest()
    old_zip = manifest_asset(old_manifest, "windows", "x64", "zip")
    old_programs = zip_programs((release_dir(COMPANION_TAG) / old_zip["name"]).read_bytes()) if old_zip else {}
    if MODE == "msi":
        device_id = win_silent_install(c)
        for line in processes():
            if "neodesk.exe" in line and "--" not in line.split(" ", 1)[-1]:
                kill_tree(line.split("/", 1)[0])
    else:
        name = manifest_asset(old_manifest, "windows", "x64", "exe").get("name", "")
        exe = release_dir(COMPANION_TAG) / name
        exit_code, out = run([str(exe), "--silent-install"], 420)
        info(f"{prefix}: {name} --silent-install", f"exit {exit_code} {out[-300:]}")
        check(f"{prefix}: the exe installs NeoDesk Companion with its service",
              bool(wait_for(lambda: service("NeoDesk Companion") == "Running", 120, 3)) and (app / "neodesk.exe").exists(), f"service {service('NeoDesk Companion')}")
        time.sleep(8)
        for option, value in (("custom-rendezvous-server", "127.0.0.1"), ("relay-server", "127.0.0.1"), ("api-server", CLIENT_API), ("key", server_key())):
            cli(app, "--option", option, value)
        device_id = cli(app, "--get-id")
        info(f"{prefix}: this computer's ID", device_id)
        approve_if_waiting(c, prefix, device_id)
        check(f"{prefix}: the server sees the Companion online", online(device_id), short(peer(device_id), ("id", "last_online", "hostname")))
    if not device_id:
        return
    check(f"{prefix}: the installed program files are the {tag_version(COMPANION_TAG)} build's", old_programs and not differing(app, old_programs),
          f"{len(old_programs)} programs, not the build's: {differing(app, old_programs)[:6]}")
    settings = server_settings(app)
    info(f"{prefix}: server settings before the update", settings)
    old_version, new_version = tag_version(COMPANION_TAG), tag_version(COMPANION_NEXT_TAG)
    seen = wait_for(lambda: version_counts(auto_import(c), "generic").get(old_version), 240, 5)
    check(f"{prefix}: the Companion's heartbeats name generic {old_version}", seen, f"versions {auto_import(c).get('versions')}")
    entries_before = uninstall_entries()
    info(f"{prefix}: uninstall entries before", entries_before)
    info(f"{prefix}: install and first heartbeat", f"{time.monotonic() - t_start:.0f} s since the part's import")

    publish_next_release()
    if not import_release(c, COMPANION_NEXT_TAG, prefix):
        return
    new_manifest = json.loads((release_dir(COMPANION_NEXT_TAG) / "manifest.json").read_text(encoding="utf-8"))
    new_zip = manifest_asset(new_manifest, "windows", "x64", "zip")
    new_programs = zip_programs((release_dir(COMPANION_NEXT_TAG) / new_zip["name"]).read_bytes()) if new_zip else {}
    check(f"{prefix}: the two builds' neodesk.exe differ (the version is compiled in)",
          new_programs.get("neodesk.exe") and new_programs.get("neodesk.exe") != old_programs.get("neodesk.exe"))
    base = settings.get("api-server") or CLIENT_API
    for name in ("manifest.json", "manifest.sig"):
        status, _, body = fetch(f"{base}/api/companion-update/generic/{COMPANION_NEXT_TAG}/{name}")
        want = (release_dir(COMPANION_NEXT_TAG) / name).read_bytes()
        check(f"{prefix}: the Companion's API server ({base}) serves the release's signed {name}", status == 200 and body == want, f"HTTP {status} {len(body)} bytes")
    status, _, _ = fetch(f"{API}/api/companion-update/generic/{COMPANION_NEXT_TAG}/manifest.json")
    info(f"{prefix}: the API port {API} to this machine for the update's manifest.json", f"HTTP {status}")
    restart_and_update(c, prefix, "generic", app, device_id, settings, old_version, new_version, new_programs, old_programs)
    entries = uninstall_entries()
    info(f"{prefix}: uninstall entries after", entries)
    check(f"{prefix}: one uninstall entry, NeoDesk Companion", len(entries) == 1 and "=NeoDesk Companion" in entries[0], entries)
    info(f"{prefix}: the part", f"{(time.monotonic() - t_start) / 60:.1f} min")


# --- macOS ---

MAC_DAEMON = "system/sk.neode.neodesk_service"
# The Companion's own jobs since neodeskapp/neodesk#812; a Companion
# installed before keeps Desktop's until its root service moves it
MAC_OWN_DAEMON = "system/sk.neode.neodesk-companion_service"
MAC_OWN_PLIST = Path("/Library/LaunchDaemons/sk.neode.neodesk-companion_service.plist")
MAC_SHARED_PLIST = Path("/Library/LaunchDaemons/sk.neode.neodesk_service.plist")


def mac_daemon_label():
    """The Companion's root service: its own label, or the one it shared
    with Desktop before neodesk#812."""
    return MAC_OWN_DAEMON if MAC_OWN_PLIST.exists() else MAC_DAEMON

def mac_own_jobs(prefix, device_id):
    """A Companion updated from a release before neodeskapp/neodesk#812 ran
    on the launchd jobs and sockets it shared with Desktop. Its root service
    moves it to its own once the update is done (about two minutes)."""
    shared_before = MAC_SHARED_PLIST.exists() and "NeoDesk Companion" in MAC_SHARED_PLIST.read_text(errors="replace")
    info(f"{prefix}: the shared daemon's plist starts the Companion", shared_before)
    moved = wait_for(lambda: MAC_OWN_PLIST.exists() and not MAC_SHARED_PLIST.exists() and mac_daemon_state()[0] == "running", 420, 10)
    _, log = run(["sudo", "cat", "/var/log/neodesk-companion-move.log"], 30)
    info(f"{prefix}: the move's log", log.strip()[-400:])
    check(f"{prefix}: the Companion runs on launchd jobs of its own (#812)", bool(moved),
          f"own plist {MAC_OWN_PLIST.exists()} shared plist {MAC_SHARED_PLIST.exists()} daemon {mac_daemon_state()}")
    _, sockets = run(["sh", "-c", "ls -d /tmp/neodesk-* 2>/dev/null"], 30)
    info(f"{prefix}: socket folders", sockets.split())
    check(f"{prefix}: its root service answers on its own socket", Path("/tmp/neodesk-companion-service/ipc_service").exists(), sockets.split())
    after = mac_wait_id(180)
    check(f"{prefix}: the Companion's agent answers on its own socket with the same ID", after == device_id, f"before {device_id} after {after} {mac_processes()}")
    _, agents = run(["sh", "-c", "launchctl list | grep -i neodesk"], 30)
    info(f"{prefix}: the person's launchd jobs", agents.strip().splitlines())
    check(f"{prefix}: the shared agent is gone and the own agent runs", "sk.neode.neodesk-companion_server" in agents and "sk.neode.neodesk_server" not in agents, agents.strip())
# The target of the macOS embedded build: this runner's.
MAC_TARGET = {"platform": "macos", "arch": "arm64" if os.uname().machine == "arm64" else "x64", "format": "portable"} if MAC else {}


def mac_bundle_programs(dmg):
    """The programs of the dmg's NeoDesk Companion.app (Contents/MacOS and
    the libraries in Contents/Frameworks), by their path in the bundle:
    {path: sha256}."""
    mnt = WORK / f"dmg-{random.randrange(1 << 30)}"
    mnt.mkdir()
    code, out = run(["hdiutil", "attach", "-nobrowse", "-readonly", "-mountpoint", str(mnt), str(dmg)], 300)
    if code != 0:
        info("hdiutil attach failed", out[-300:])
        return {}
    try:
        app = mnt / "NeoDesk Companion.app"
        files = [p for p in (app / "Contents" / "MacOS").iterdir() if p.is_file() and not p.is_symlink()]
        files += [p for p in (app / "Contents" / "Frameworks").glob("*.dylib") if p.is_file() and not p.is_symlink()]
        return {str(p.relative_to(app)): sha256(p.read_bytes()) for p in files}
    finally:
        run(["hdiutil", "detach", str(mnt), "-force"], 120)


def mac_notarised(prefix, target, build):
    """The notarised build (MAC_NOTARISED yes, or auto when the build is
    Developer ID signed): target must be Developer ID signed by the build's
    team, notarised and stapled (macos-notarised.sh)."""
    helper = str(HERE / "macos-notarised.sh")
    _, team = run(["bash", helper, "team", str(build)], 300)
    team = team.strip().splitlines()[-1] if team.strip() else ""
    if not team:
        if os.environ.get("MAC_NOTARISED", "auto") == "yes":
            check(f"{prefix}: the new build is Developer ID signed", False, Path(build).name)
        else:
            info(f"{prefix}: the new build is not Developer ID signed, notarisation not checked", Path(build).name)
        return
    code, out = run(["bash", helper, "check", str(target), team], 300)
    (OUT / f"notarised-{re.sub(r'[^A-Za-z0-9]+', '-', prefix)}.txt").write_text(out, encoding="utf-8")
    check(f"{prefix}: notarised and stapled, team {team}", code == 0, [line for line in out.splitlines() if line.startswith("FAIL")][:4])



def mac_install_dmg(dmg):
    """Copies the dmg's NeoDesk Companion.app to /Applications, as a person
    does from Finder."""
    mnt = WORK / f"dmg-{random.randrange(1 << 30)}"
    mnt.mkdir()
    run(["hdiutil", "attach", "-nobrowse", "-readonly", "-mountpoint", str(mnt), str(dmg)], 300)
    try:
        code, _ = run(["sudo", "ditto", str(mnt / "NeoDesk Companion.app"), str(MAC_APP)], 300)
    finally:
        run(["hdiutil", "detach", str(mnt), "-force"], 120)
    run(["sudo", "xattr", "-cr", str(MAC_APP)], 60)
    return code == 0


def mac_daemon_state():
    """The root service's launchd state and program."""
    _, out = run(["sudo", "launchctl", "print", mac_daemon_label()], 30)
    state = re.search(r"^\s*state = (\S+)", out, re.M)
    program = re.search(r"^\s*program = (.+)$", out, re.M)
    return (state.group(1) if state else "", program.group(1).strip() if program else "")


def mac_processes():
    _, out = run(["pgrep", "-fl", "NeoDesk"], 30)
    return out.splitlines()[:12]


def mac_root_log_lines(pattern=r"root-update|Companion update", limit=40):
    """The root service's log lines about its update."""
    _, out = run(["sudo", "sh", "-c", "cat /var/root/Library/Logs/NeoDesk*/*service* /var/root/Library/Logs/NeoDesk*/*/*.log 2>/dev/null"], 60)
    return [line.strip()[:300] for line in out.splitlines() if re.search(pattern, line, re.I)][-limit:]


def mac_wait_id(seconds=120):
    return wait_for(lambda: re.fullmatch(r"\d{6,}", mac_app("--get-id")) and mac_app("--get-id"), seconds, 3) or ""


def mac_update_generic(c):
    """A generic Companion of COMPANION_TAG copied from its dmg to
    /Applications, its background service installed with --install-service
    as root (what an MDM runs; the window asks for the password instead),
    updated by the root service to COMPANION_NEXT_TAG from the server after
    the import."""
    import platform

    prefix = "u mac"
    t_start = time.monotonic()
    if not import_release(c, COMPANION_TAG, prefix):
        return
    arch = "arm64" if platform.machine() == "arm64" else "x64"
    old_manifest = companion_manifest()
    old_dmg = manifest_asset(old_manifest, "macos", arch, "dmg")
    check(f"{prefix}: {COMPANION_TAG} has a macOS {arch} dmg", bool(old_dmg), [a.get("name") for a in old_manifest.get("assets", [])])
    if not old_dmg:
        return
    old_programs = mac_bundle_programs(release_dir(COMPANION_TAG) / old_dmg["name"])
    installed = mac_install_dmg(release_dir(COMPANION_TAG) / old_dmg["name"])
    check(f"{prefix}: NeoDesk Companion.app goes into /Applications", installed and MAC_BIN.exists())
    if not MAC_BIN.exists():
        return
    check(f"{prefix}: the installed programs are the {tag_version(COMPANION_TAG)} build's", old_programs and not differing(MAC_APP, old_programs),
          f"{len(old_programs)} programs, not the build's: {differing(MAC_APP, old_programs)[:6]}")
    code, out = run(["sudo", str(MAC_BIN), "--install-service"], 300)
    info(f"{prefix}: --install-service as root", f"exit {code} {out.strip()[-300:]}")
    state = wait_for(lambda: (s := mac_daemon_state())[0] == "running" and s, 90, 3)
    check(f"{prefix}: --install-service as root installs the background service of NeoDesk Companion.app without asking",
          code == 0 and bool(state) and str(MAC_APP) in (state or ("", ""))[1], f"exit {code} daemon {mac_daemon_state()}")
    device_id = mac_wait_id()
    info(f"{prefix}: this computer's ID", device_id)
    check(f"{prefix}: the Companion's agent runs for the signed-in user and answers on its IPC", bool(device_id), f"{mac_app('--get-id')} {mac_processes()}")
    if not device_id:
        return
    set_server_by_cli(lambda option, value: mac_app("--option", option, value))
    settings = {option: mac_app("--option", option) for option in SERVER_OPTIONS}
    info(f"{prefix}: server settings before the update", settings)
    approve_if_waiting(c, prefix, device_id)
    check(f"{prefix}: the server sees the Companion online", online(device_id), short(peer(device_id), ("id", "last_online", "hostname")))
    old_version, new_version = tag_version(COMPANION_TAG), tag_version(COMPANION_NEXT_TAG)
    seen = wait_for(lambda: version_counts(auto_import(c), "generic").get(old_version), 240, 5)
    check(f"{prefix}: the Companion's heartbeats name generic {old_version}", seen, f"versions {auto_import(c).get('versions')}")
    info(f"{prefix}: install and first heartbeat", f"{time.monotonic() - t_start:.0f} s since the part's import")

    publish_next_release()
    if not import_release(c, COMPANION_NEXT_TAG, prefix):
        return
    new_manifest = json.loads((release_dir(COMPANION_NEXT_TAG) / "manifest.json").read_text(encoding="utf-8"))
    new_dmg = manifest_asset(new_manifest, "macos", arch, "dmg")
    new_programs = mac_bundle_programs(release_dir(COMPANION_NEXT_TAG) / new_dmg["name"]) if new_dmg else {}
    changed = [rel for rel, digest in new_programs.items() if old_programs.get(rel) != digest]
    check(f"{prefix}: the two builds' programs differ (the version is compiled in)", bool(changed), changed[:6])
    base = settings.get("api-server") or API
    for name in ("manifest.json", "manifest.sig"):
        status, _, body = fetch(f"{base}/api/companion-update/generic/latest/{name}")
        want = (release_dir(COMPANION_NEXT_TAG) / name).read_bytes()
        check(f"{prefix}: {base} serves the newest release's signed {name} under latest", status == 200 and body == want, f"HTTP {status} {len(body)} bytes")
    t0 = time.monotonic()
    code, out = run(["sudo", "launchctl", "kickstart", "-k", mac_daemon_label()], 60)
    info(f"{prefix}: the root service restarted", f"exit {code} {out.strip()[-200:]}")

    def updated():
        counts = version_counts(auto_import(c), "generic")
        return counts.get(new_version) and not counts.get(old_version) and not differing(MAC_APP, new_programs)

    done = wait_for(updated, UPDATE_WITHIN, 10)
    took = time.monotonic() - t0
    info(f"{prefix}: from the restart to the new version", f"{took:.0f} s" if done else f"more than {UPDATE_WITHIN} s")
    counts = version_counts(auto_import(c), "generic")
    check(f"{prefix}: the heartbeats name generic {new_version} and none {old_version}", counts.get(new_version) and not counts.get(old_version),
          f"versions {auto_import(c).get('versions')}")
    left = differing(MAC_APP, new_programs)
    check(f"{prefix}: the installed programs are the {new_version} build's", new_programs and not left, f"{len(new_programs)} programs, not the new build's: {left[:6]}")
    state = wait_for(lambda: (s := mac_daemon_state())[0] == "running" and s, 120, 3)
    check(f"{prefix}: the background service runs after the update", bool(state), mac_daemon_state())
    after = mac_wait_id() or mac_app("--get-id")
    check(f"{prefix}: the Companion keeps its ID", after == device_id, f"before {device_id} after {after}")
    now = {option: mac_app("--option", option) for option in SERVER_OPTIONS}
    check(f"{prefix}: the Companion keeps its server settings", now == settings and now.get("key") == server_key(), f"before {settings} after {now}")
    check(f"{prefix}: the server sees the updated Companion online", online(device_id), short(peer(device_id), ("id", "last_online", "hostname")))
    if new_dmg:
        mac_notarised(f"{prefix}: the Companion the root service installed", MAC_APP, release_dir(COMPANION_NEXT_TAG) / new_dmg["name"])
    info(f"{prefix}: processes after the update", mac_processes())
    mac_own_jobs(prefix, device_id)
    info(f"{prefix}: the root service's log about the update", mac_root_log_lines())
    info(f"{prefix}: the part", f"{(time.monotonic() - t_start) / 60:.1f} min")


# --- embedded ---

# Members of the client builder's status as servers before 4.0.0 name them
# (v4.0.0-rc.3 and older, which the console job also runs against), and
# their names since.
BUILDER_OLD_NAMES = {"installedCommit": "installed_commit", "buildReady": "build_ready",
                     "signingPublicKey": "signing_public_key", "buildCapabilities": "build_capabilities"}


def builder(c):
    """The client builder's status with the members under their names since
    4.0.0, also from an older server."""
    status, answer = c.json("GET", "/api/generator/module/status", timeout=180)
    state = (answer.get("data") or {}) if status == 200 else {}
    for old, new in BUILDER_OLD_NAMES.items():
        if new not in state and old in state:
            state[new] = state[old]
    return state


def tag_commit(tag):
    code, out = run(["git", "ls-remote", f"https://github.com/{CLIENT_REPO}.git", f"refs/tags/{tag}"], 120)
    return out.split()[0] if code == 0 and out.strip() else ""


def wait_builder(c, prefix, commit, seconds=20 * 60):
    """Waits until the client builder has the source of commit in place."""
    def synced():
        state = builder(c)
        return state.get("installed_commit") == commit and state.get("status") == "ready" and state
    state = wait_for(synced, seconds, 20)
    last = builder(c)
    check(f"{prefix}: the client builder has the source of {commit[:12]} ({last.get('ref')})", bool(state),
          {k: last.get(k) for k in ("ref", "installed_commit", "status", "phase", "error", "ready", "build_ready")})
    return bool(state)


def server_log_has(text, since=0):
    try:
        return text in (OUT / "server-new.log").read_text(encoding="utf-8", errors="replace")[since:]
    except OSError:
        return False


def server_log_size():
    try:
        return len((OUT / "server-new.log").read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return 0


def build_runs():
    """The build workflow's dispatched runs in CLIENT_REPO, newest first."""
    import ssl

    req = urllib.request.Request(f"https://api.github.com/repos/{CLIENT_REPO}/actions/workflows/companion-build.yml/runs?event=workflow_dispatch&per_page=5",
                                 headers={"Authorization": f"Bearer {os.environ.get('E2E_GITHUB_TOKEN', '')}", "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(req, timeout=60, context=ssl.create_default_context(cafile=str(FAKE / "ca.pem"))) as resp:
            runs = json.loads(resp.read()).get("workflow_runs", [])
    except Exception as err:  # noqa: BLE001
        return [repr(err)]
    return [f"{r.get('id')} {r.get('head_branch')} {r.get('head_sha', '')[:12]} {r.get('status')} {r.get('conclusion')} {r.get('created_at')}" for r in runs]


def embedded_release(bundle_id, public_key):
    """The update the API port offers the profile: its manifest, checked
    with the console's key, or {}."""
    status, _, body = fetch(f"{CLIENT_API}/api/companion-update/embedded/{bundle_id}/manifest.json")
    sig_status, _, signature = fetch(f"{CLIENT_API}/api/companion-update/embedded/{bundle_id}/manifest.sig")
    if status != 200 or sig_status != 200:
        return {}
    import base64

    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    try:
        Ed25519PublicKey.from_public_bytes(base64.b64decode(public_key)).verify(base64.b64decode(signature.strip()), body)
        manifest = json.loads(body)
    except Exception:  # noqa: BLE001
        return {"_invalid": True}
    return manifest


def wait_embedded_build(c, prefix, bundle_id, version, public_key, since, platform="windows"):
    """Waits until the profile hands out a build with the manifest of
    version and a package for platform; stops early when the server logs a
    failed build."""
    t0 = time.monotonic()
    last = {"note": 0.0}
    # The branding this part builds: the build runs' titles start with it,
    # so the job's clean-up stops only this part's builds, not those of
    # another part running at the same time
    _, answer = c.json("GET", f"/api/generator/bundles/{bundle_id}")
    branding = str(((answer.get("data") or {}).get("bundle") or {}).get("branding_hash") or "")[:12]
    if branding:
        with open(OUT / "embedded-brandings.txt", "a", encoding="utf-8") as f:
            f.write(branding + "\n")

    def ready():
        if server_log_has("embedded build FAILED", since):
            return "failed"
        manifest = embedded_release(bundle_id, public_key)
        if manifest.get("version") == version:
            return manifest
        if time.monotonic() - last["note"] > 600:
            last["note"] = time.monotonic()
            _, answer = c.json("GET", f"/api/generator/bundles/{bundle_id}")
            bundle = (answer.get("data") or {}).get("bundle") or {}
            print(f"   waiting for the {version} build after {(time.monotonic() - t0) / 60:.0f} min: "
                  f"branding {str(bundle.get('branding_hash'))[:12]} active {str(bundle.get('active_generation_hash'))[:12]} "
                  f"builds {[(b.get('status'), b.get('progress_phase'), b.get('error_message')) for b in bundle.get('builds', [])]} "
                  f"runs {build_runs()[:2]}", flush=True)
        return None

    result = wait_for(ready, BUILD_WITHIN, 30)
    took = (time.monotonic() - t0) / 60
    info(f"{prefix}: the embedded build of {version}", f"{took:.0f} min; build runs {build_runs()[:3]}")
    _, answer = c.json("GET", f"/api/generator/bundles/{bundle_id}")
    bundle = (answer.get("data") or {}).get("bundle") or {}
    ok = isinstance(result, dict)
    check(f"{prefix}: the console builds the profile at {version} and offers it with a manifest signed with its key", ok,
          f"{'the server logged a failed build' if result == 'failed' else ''} manifest {embedded_release(bundle_id, public_key)} "
          f"bundle commit {bundle.get('client_commit')} builds {[(b.get('status'), b.get('error_message')) for b in bundle.get('builds', [])]}")
    if not ok:
        return None
    check(f"{prefix}: the manifest is of the profile, kind embedded, with a {platform} package",
          result.get("bundle") == bundle_id and result.get("kind") == "embedded" and result.get("sku") == "neodesk-companion-embedded"
          and any(a.get("platform") == platform and a.get("format") == "portable" for a in result.get("assets", [])),
          json.dumps(result)[:600])
    asset = next((a for a in result.get("assets", []) if a.get("platform") == platform and a.get("format") == "portable"), {})
    status, _, data = fetch(f"{CLIENT_API}/api/companion-update/embedded/{bundle_id}/{asset.get('name', 'none')}")
    check(f"{prefix}: the client API port serves the build's package as the manifest names it",
          status == 200 and sha256(data) == asset.get("sha256") and len(data) == asset.get("size"), f"HTTP {status} {len(data)} bytes {asset.get('name')}")
    return data if status == 200 else None


def embedded_first_build(c, prefix, platform):
    """What both embedded parts start with: the console's builder synced to
    COMPANION_TAG, a profile, and its build for platform through GitHub
    Actions. Returns the part's facts and the build's package, or None."""
    import base64

    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    seed = base64.b64decode(SEED)
    public_key = base64.b64encode(Ed25519PrivateKey.from_private_bytes(seed).public_key().public_bytes_raw()).decode()
    old_version, new_version = tag_version(COMPANION_TAG), tag_version(COMPANION_NEXT_TAG)
    old_commit, new_commit = tag_commit(COMPANION_TAG), tag_commit(COMPANION_NEXT_TAG)
    info(f"{prefix}: the tags in {CLIENT_REPO}", f"{COMPANION_TAG} {old_commit} {COMPANION_NEXT_TAG} {new_commit}")
    if not (old_commit and new_commit and old_commit != new_commit):
        check(f"{prefix}: {CLIENT_REPO} has both tags on two commits", False)
        return None
    status, answer = c.json("POST", "/api/generator/module/accept-terms", {})
    check(f"{prefix}: the console takes the client's licence terms", status == 200, f"HTTP {status} {answer.get('error')}")
    state = wait_for(lambda: (s := builder(c)).get("status") == "ready" and s.get("installed_commit") and s, 20 * 60, 20)
    last = builder(c)
    info(f"{prefix}: the client builder after the start", {k: last.get(k) for k in ("repo", "ref", "installed_commit", "status", "phase", "error", "signing_public_key", "build_ready")})
    check(f"{prefix}: the builder signs with the seed the job set", last.get("signing_public_key") == public_key, f"{last.get('signing_public_key')} vs {public_key}")
    check(f"{prefix}: the builder syncs the source and builds through GitHub Actions for {platform}",
          bool(state) and (last.get("build_capabilities") or {}).get("provider") == "github-actions" and last.get("build_ready"),
          (last.get("build_capabilities") or {}).get("targets"))
    if not state:
        return None
    if not import_release(c, COMPANION_TAG, prefix) or not wait_builder(c, prefix, old_commit):
        return None
    since = server_log_size()
    status, answer = c.json("POST", "/api/generator/bundles", {
        "name": "E2E embedded",
        "branding": {"server_host": "127.0.0.1", "relay_host": "127.0.0.1", "api_server": CLIENT_API, "use_https": False, "api_port": "21121"},
    })
    bundle = (answer.get("data") or {}).get("bundle") or {}
    bundle_id = bundle.get("bundle_id", "")
    check(f"{prefix}: the console makes an embedded profile at {COMPANION_TAG}'s commit", status == 200 and bundle_id and bundle.get("client_commit") == old_commit,
          f"HTTP {status} {answer.get('error') or answer.get('code')} {short(bundle, ('bundle_id', 'slug', 'client_commit', 'branding_hash'))}")
    if not bundle_id:
        return None
    t_build = time.monotonic()
    package = wait_embedded_build(c, prefix, bundle_id, old_version, public_key, since, platform)
    info(f"{prefix}: first build", f"{(time.monotonic() - t_build) / 60:.0f} min")
    if not package:
        return None
    return {"bundle_id": bundle_id, "public_key": public_key, "old_version": old_version, "new_version": new_version,
            "new_commit": new_commit, "package": package}


def embedded_next_build(c, prefix, part, platform):
    """COMPANION_NEXT_TAG published and imported, and the profile's build at
    it: the new package, or None."""
    publish_next_release()
    since = server_log_size()
    if not import_release(c, COMPANION_NEXT_TAG, prefix) or not wait_builder(c, prefix, part["new_commit"]):
        return None
    t_build = time.monotonic()
    package = wait_embedded_build(c, prefix, part["bundle_id"], part["new_version"], part["public_key"], since, platform)
    info(f"{prefix}: rebuild", f"{(time.monotonic() - t_build) / 60:.0f} min")
    return package


def win_update_embedded(c):
    """An embedded Companion built by the console at COMPANION_TAG through
    GitHub Actions, installed from its zip, updated to the console's build
    at COMPANION_NEXT_TAG after the import."""
    prefix = "u embedded"
    t_start = time.monotonic()
    part = embedded_first_build(c, prefix, "windows")
    if not part:
        return
    old_zip, old_version, new_version = part["package"], part["old_version"], part["new_version"]
    old_programs = zip_programs(old_zip)
    folder = WORK / "embedded"
    zipfile.ZipFile(io.BytesIO(old_zip)).extractall(folder)
    exe = next(folder.rglob("neodesk.exe"), None)
    if not exe:
        check(f"{prefix}: the zip has neodesk.exe", False, [p.name for p in folder.rglob("*")][:20])
        return
    app = PF / "NeoDesk Companion"
    exit_code, out = run([str(exe), "--silent-install"], 420)
    info(f"{prefix}: neodesk.exe --silent-install from the zip", f"exit {exit_code} {out[-300:]}")
    check(f"{prefix}: the zip's program installs NeoDesk Companion with its service",
          bool(wait_for(lambda: service("NeoDesk Companion") == "Running", 180, 3)) and (app / "neodesk.exe").exists(), f"service {service('NeoDesk Companion')}")
    # An install from before neodeskapp/neodesk#805 writes none: the install
    # is the Companion's package without the managed rules
    info(f"{prefix}: neodesk-install.txt after the zip's --silent-install of {old_version}", install_file_text(app) or "(none)")
    time.sleep(10)
    device_id = cli(app, "--get-id")
    info(f"{prefix}: this computer's ID", device_id)
    if not device_id:
        return
    approve_if_waiting(c, prefix, device_id)
    check(f"{prefix}: the server sees the embedded Companion online", online(device_id), short(peer(device_id), ("id", "last_online", "hostname")))
    check(f"{prefix}: the installed program files are the {old_version} build's", old_programs and not differing(app, old_programs),
          f"{len(old_programs)} programs, not the build's: {differing(app, old_programs)[:6]}")
    settings = server_settings(app)
    info(f"{prefix}: server settings before the update", settings)
    seen = wait_for(lambda: version_counts(auto_import(c), "embedded").get(old_version), 240, 5)
    check(f"{prefix}: the Companion's heartbeats name embedded {old_version}", seen, f"versions {auto_import(c).get('versions')}")

    new_zip = embedded_next_build(c, prefix, part, "windows")
    if not new_zip:
        return
    new_programs = zip_programs(new_zip)
    check(f"{prefix}: the two builds' neodesk.exe differ", new_programs.get("neodesk.exe") and new_programs.get("neodesk.exe") != old_programs.get("neodesk.exe"))
    if restart_and_update(c, prefix, "embedded", app, device_id, settings, old_version, new_version, new_programs, old_programs):
        embedded_install_file(prefix, app, new_zip, new_version, device_id)
    info(f"{prefix}: the part", f"{(time.monotonic() - t_start) / 60:.1f} min")


def install_file_text(app):
    path = Path(app) / "neodesk-install.txt"
    return path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""


def embedded_install_file(prefix, app, new_zip, new_version, device_id):
    """neodeskapp/neodesk#805: after the update the install has the
    install-time file Install in the Companion's window writes, and so does
    a --silent-install of the new build from its zip."""
    text = install_file_text(app)
    info(f"{prefix}: neodesk-install.txt after the update to {new_version}", text or "(none)")
    check(f"{prefix}: after the update the install is the managed Companion of this server (companion=Y, no token)",
          "companion=Y" in text and "127.0.0.1" in text and "token=" not in text)
    folder = WORK / "embedded-next"
    zipfile.ZipFile(io.BytesIO(new_zip)).extractall(folder)
    exe = next(folder.rglob("neodesk.exe"), None)
    if not exe:
        check(f"{prefix}: the new zip has neodesk.exe", False)
        return
    exit_code, out = run([str(exe), "--silent-install"], 420)
    info(f"{prefix}: the new zip's --silent-install over it", f"exit {exit_code} {out[-300:]}")
    running = wait_for(lambda: service("NeoDesk Companion") == "Running", 180, 3)
    text = install_file_text(app)
    info(f"{prefix}: neodesk-install.txt after the new zip's --silent-install", text or "(none)")
    check(f"{prefix}: --silent-install of {new_version} from its zip installs the managed Companion of this server",
          bool(running) and "companion=Y" in text and "127.0.0.1" in text and "token=" not in text, f"service {service('NeoDesk Companion')}")
    time.sleep(10)
    check(f"{prefix}: it keeps its ID", cli(app, "--get-id") == device_id)
    check(f"{prefix}: the server sees it online", online(device_id, 180), short(peer(device_id), ("id", "last_online", "hostname")))


def mac_tar_app(data, folder):
    """Unpacks an embedded macOS build's tar.gz into folder and returns its
    .app, or None."""
    archive = folder.with_suffix(".tar.gz")
    archive.write_bytes(data)
    folder.mkdir(parents=True, exist_ok=True)
    run(["tar", "-xzf", str(archive), "-C", str(folder)], 300)
    apps = sorted(folder.glob("*.app")) + sorted(folder.glob("*/*.app"))
    return apps[0] if len(apps) == 1 else None


def app_programs(app):
    """{path in the bundle: sha256} of an unpacked .app's programs."""
    app = Path(app)
    files = [p for p in (app / "Contents" / "MacOS").iterdir() if p.is_file() and not p.is_symlink()]
    files += [p for p in (app / "Contents" / "Frameworks").glob("*.dylib") if p.is_file() and not p.is_symlink()]
    return {str(p.relative_to(app)): sha256(p.read_bytes()) for p in files}


def mac_update_embedded(c):
    """An embedded Companion built by the console at COMPANION_TAG for
    macOS through GitHub Actions, copied from its tar.gz to /Applications,
    its background service installed with --install-service as root,
    updated by the root service to the console's build at
    COMPANION_NEXT_TAG after the import."""
    global MAC_APP, MAC_BIN
    prefix = "u mac embedded"
    t_start = time.monotonic()
    part = embedded_first_build(c, prefix, "macos")
    if not part:
        return
    old_version, new_version = part["old_version"], part["new_version"]
    unpacked = mac_tar_app(part["package"], WORK / "mac-embedded-old")
    check(f"{prefix}: the build's tar.gz has one .app", bool(unpacked), [str(p) for p in (WORK / "mac-embedded-old").rglob("*.app")][:4])
    if not unpacked:
        return
    old_programs = app_programs(unpacked)
    MAC_APP = Path("/Applications") / unpacked.name
    MAC_BIN = MAC_APP / "Contents" / "MacOS" / unpacked.name[: -len(".app")]
    code, out = run(["sudo", "ditto", str(unpacked), str(MAC_APP)], 300)
    run(["sudo", "xattr", "-cr", str(MAC_APP)], 60)
    check(f"{prefix}: {unpacked.name} goes into /Applications", code == 0 and MAC_BIN.exists(), out.strip()[-200:])
    if not MAC_BIN.exists():
        return
    code, out = run(["sudo", str(MAC_BIN), "--install-service"], 300)
    info(f"{prefix}: --install-service as root", f"exit {code} {out.strip()[-300:]}")
    state = wait_for(lambda: (s := mac_daemon_state())[0] == "running" and s, 90, 3)
    check(f"{prefix}: --install-service as root installs the background service of {unpacked.name} without asking",
          code == 0 and bool(state) and str(MAC_APP) in (state or ("", ""))[1], f"exit {code} daemon {mac_daemon_state()}")
    device_id = mac_wait_id()
    info(f"{prefix}: this computer's ID", device_id)
    check(f"{prefix}: the embedded Companion's agent runs and answers on its IPC", bool(device_id), f"{mac_app('--get-id')} {mac_processes()}")
    if not device_id:
        return
    approve_if_waiting(c, prefix, device_id)
    check(f"{prefix}: the server sees the embedded Companion online", online(device_id), short(peer(device_id), ("id", "last_online", "hostname")))
    seen = wait_for(lambda: version_counts(auto_import(c), "embedded").get(old_version), 240, 5)
    check(f"{prefix}: the Companion's heartbeats name embedded {old_version}", seen, f"versions {auto_import(c).get('versions')}")

    new_package = embedded_next_build(c, prefix, part, "macos")
    if not new_package:
        return
    new_unpacked = mac_tar_app(new_package, WORK / "mac-embedded-new")
    new_programs = app_programs(new_unpacked) if new_unpacked else {}
    changed = [rel for rel, digest in new_programs.items() if old_programs.get(rel) != digest]
    check(f"{prefix}: the two builds' programs differ", bool(changed), changed[:6])
    t0 = time.monotonic()
    code, out = run(["sudo", "launchctl", "kickstart", "-k", mac_daemon_label()], 60)
    info(f"{prefix}: the root service restarted", f"exit {code} {out.strip()[-200:]}")

    def updated():
        counts = version_counts(auto_import(c), "embedded")
        return counts.get(new_version) and not counts.get(old_version) and not differing(MAC_APP, new_programs)

    done = wait_for(updated, UPDATE_WITHIN, 10)
    took = time.monotonic() - t0
    info(f"{prefix}: from the restart to the new version", f"{took:.0f} s" if done else f"more than {UPDATE_WITHIN} s")
    counts = version_counts(auto_import(c), "embedded")
    check(f"{prefix}: the heartbeats name embedded {new_version} and none {old_version}", counts.get(new_version) and not counts.get(old_version),
          f"versions {auto_import(c).get('versions')}")
    left = differing(MAC_APP, new_programs)
    check(f"{prefix}: the installed programs are the {new_version} build's", new_programs and not left, f"{len(new_programs)} programs, not the new build's: {left[:6]}")
    state = wait_for(lambda: (s := mac_daemon_state())[0] == "running" and s, 120, 3)
    check(f"{prefix}: the background service runs after the update", bool(state), mac_daemon_state())
    after = mac_wait_id() or mac_app("--get-id")
    check(f"{prefix}: the Companion keeps its ID", after == device_id, f"before {device_id} after {after}")
    check(f"{prefix}: the server sees the updated Companion online", online(device_id), short(peer(device_id), ("id", "last_online", "hostname")))
    info(f"{prefix}: processes after the update", mac_processes())
    mac_own_jobs(prefix, device_id)
    info(f"{prefix}: the root service's log about the update", mac_root_log_lines())
    info(f"{prefix}: the part", f"{(time.monotonic() - t_start) / 60:.1f} min")


def update_main(new_binary):
    """The update parts: their own server, no invite or quick support."""
    global SEED
    import base64

    embedded = PART in ("win-update-embedded", "mac-update-embedded")
    SEED = base64.b64encode(os.urandom(32)).decode()
    server = None
    try:
        if embedded:
            api_host_downloads(RELEASES)
            api_host_downloads(NEXT_RELEASES)
        extra = fake_github_on(upstream=embedded)
        if embedded:
            extra.update({
                "NEODESK_CLIENT_GENERATOR_MODE": "embedded",
                "NEODESK_CLIENT_REPO": CLIENT_REPO,
                "NEODESK_CLIENT_ALLOWED_REPOS": CLIENT_REPO,
                "NEODESK_GITHUB_TOKEN": os.environ["E2E_GITHUB_TOKEN"],
                "NEODESK_CLIENT_GITHUB_ACTIONS": "on",
                "NEODESK_CLIENT_PROVIDER_TARGETS_JSON": json.dumps([MAC_TARGET if MAC else {"platform": "windows", "arch": "x64", "format": "portable"}]),
                "NEODESK_CUSTOM_CLIENT_SIGNING_SEED": SEED,
                "NEODESK_CLIENT_BUILD_TIMEOUT_MS": str(BUILD_WITHIN * 1000),
            })
        info("releases", f"{COMPANION_TAG}, then {COMPANION_NEXT_TAG}, of {REPO}")
        server = Server(new_binary, "new", extra)
        server.start()
        c = sign_in("new")
        if embedded and MAC:
            with section("u: an embedded Companion on macOS updates"):
                mac_update_embedded(c)
        elif embedded:
            with section("u: an embedded Companion updates"):
                win_update_embedded(c)
        elif PART == "mac-update":
            with section("u: a generic Companion on macOS updates"):
                mac_update_generic(c)
        else:
            with section(f"u: a generic Companion installed with its {MODE} updates"):
                win_update_generic(c)
    finally:
        keep_app_logs()
        info("processes at the end", mac_processes() if MAC else processes())
        if server:
            server.stop()
        fake_github_off()


# --- win-rdp: a person on Remote Desktop (neodeskapp/neodesk#821, #820) ---

RDP_TOOL = HERE / "windows-rdp.ps1"
RDP_COMPANY = "E2E Fernhill IT"
RDP_OLD_COMPANY = "Old Lab GmbH"
IPC_REFUSED = "Rejected unauthorized connection on ipc channel"
BAR_SENTENCE = "is viewing and controlling your computer"


def rdp(action, timeout=300):
    code, out = run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(RDP_TOOL), "-Action", action], timeout)
    return out.strip()


def companion_service_log():
    """The logs of the Companion's service and server processes."""
    text = ""
    for root in (Path(os.environ.get("ProgramData", r"C:\ProgramData")), Path(r"C:\Windows\System32\config\systemprofile\AppData\Roaming")):
        for f in sorted(root.glob("NeoDesk Companion/log/**/*.log")):
            if f.parent.name in ("server", "service", "log"):
                text += f.read_text(encoding="utf-8", errors="replace")
    return text


def console_server_sent_screen():
    """Whether the newest server process, the one the service started in
    the console's session, started to send the screen."""
    folder = Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "NeoDesk Companion" / "log" / "server"
    current = folder / "neodesk_rCURRENT.log"
    return current.exists() and "new video service" in current.read_text(encoding="utf-8", errors="replace")


def refusals():
    return companion_service_log().count(IPC_REFUSED)


def session_of(procs, arg):
    """The Windows sessions the app's processes with `arg` run in."""
    return sorted({int(m.group(1)) for p in procs if arg in p for m in [re.match(r"\d+/s(\d+) ", p)] if m})


def stale_branding_copy():
    """An old copy of the branding in the person's own options, as the
    rename migration carried it over from another server (#820)."""
    for p in processes():
        if re.search(r'neodesk\.exe"?\s*$', p):
            kill_tree(p.split("/", 1)[0])
    time.sleep(3)
    config = Path(os.environ["APPDATA"]) / "NeoDesk Companion" / "config"
    config.mkdir(parents=True, exist_ok=True)
    file = config / "NeoDesk Companion_local.toml"
    text = file.read_text(encoding="utf-8", errors="replace") if file.exists() else ""
    lines = [l for l in text.splitlines() if not l.strip().startswith("branding-")]
    ours = [f"branding-company-name = '{RDP_OLD_COMPANY}'", "branding-source = 'server'", "branding-mode = 'custom'",
            "branding-powered-by = 'Y'", "branding-revision = '1700000000000'", "branding-synced-api = 'https://old-lab.example'"]
    if "[options]" in lines:
        i = lines.index("[options]") + 1
        lines[i:i] = ours
    else:
        lines += ["", "[options]", *ours]
    file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    info("r: the person's options with an old company", [l for l in lines if "branding-company" in l])


class Watch(threading.Thread):
    """Every few seconds: the app's processes, Allow in any window of the
    app that asks, and what each window of the app says."""

    def __init__(self):
        super().__init__(daemon=True)
        self.stop = threading.Event()
        self.seen = []  # (seconds, processes, {title: texts})
        self.clicks = []
        self.shots = set()
        self.t0 = time.monotonic()

    def run(self):
        while not self.stop.is_set():
            procs = processes()
            texts = {}
            for w in windows():
                title = w.split(":", 1)[1] if ":" in w else ""
                if not title or title in texts:
                    continue
                code, out = ui("dump", title)
                texts[title] = out
                if "\tAllow\t" in out:
                    code, out = ui("click", title, "Allow")
                    self.clicks.append((round(time.monotonic() - self.t0), title, " ".join(out.split())[:120]))
                    if code == 0:
                        info("r: the person clicks Allow", f"{title}: {' '.join(out.split())[:120]}")
            self.seen.append((round(time.monotonic() - self.t0), procs, texts))
            servers = session_of(procs, "--server")
            if any(BAR_SENTENCE in t for t in texts.values()) and servers and servers[0] not in self.shots:
                self.shots.add(servers[0])
                shot(f"rdp-bar-server-in-session-{servers[0]}")
            self.stop.wait(3)


def win_install_run_msi(c):
    """The Companion's MSI of the build run, with the properties the
    console's Silent install hands msiexec (SERVER, KEY, API, TOKEN)."""
    msis = sorted(Path(os.environ["RUN_COMPANION"]).rglob("*.msi"))
    info("r: the run's MSIs", [m.name for m in msis])
    if not check("r: the build run has a Windows MSI", bool(msis)):
        return None
    msi = next((m for m in msis if "companion" in m.name.lower()), msis[0])
    _, setup = c.json("GET", "/api/panel/companion/setup")
    server = setup.get("server") or {}
    status, made = c.json("POST", "/api/panel/tokens", {"name": "e2e rdp install"})
    token = made.get("token") or (made.get("data") or {}).get("token") or ""
    check("r: the console makes a device token", status in (200, 201) and bool(token), f"HTTP {status}")
    props = [f"{k}={v}" for k, v in (("SERVER", server.get("id_server")), ("KEY", server.get("key")), ("API", server.get("api_server")), ("TOKEN", token)) if v]
    info("r: msiexec properties", [p.split("=", 1)[0] + "=" + ("<token>" if p.startswith("TOKEN=") else p.split("=", 1)[1]) for p in props])
    code, out = run(["msiexec", "/i", str(msi), "/qn", "/norestart", "/l*v", str(OUT / "msi.log"), *props], 900)
    info("r: msiexec", f"exit {code} {out[-300:]}")
    app = PF / "NeoDesk Companion"
    check("r: NeoDesk Companion is installed with its service", bool(wait_for(lambda: service("NeoDesk Companion") == "Running", 120, 3)) and (app / "neodesk.exe").exists(), f"service {service('NeoDesk Companion')}")
    time.sleep(10)
    device_id = cli(app, "--get-id")
    info("r: this computer's ID", device_id)
    check("r: the server sees the Companion online", online(device_id), short(peer(device_id), ("id", "last_online", "hostname")))
    return device_id


def win_rdp(c):
    """r: the Companion while the person works over Remote Desktop and the
    console shows the sign-in screen (neodeskapp/neodesk#821). The staff
    member's session goes to the console (the Viewer's Keyboard, Windows
    sessions, Console), where nobody is signed in. The person hears about
    it in their own session: the connection window asks them and shows
    the bar, their tray stays connected, and the bar names the server's
    company, not the old one of their own options (#820)."""
    with section("r: the server's branding names a company"):
        # brandingMode before server 4.0.0, branding_mode since. 4.0.0
        # refuses the old name with 400; an older server answers an unknown
        # name without an error, so the old name goes first
        status, answer = c.json("POST", "/api/settings/branding", {"brandingMode": "custom"})
        if status == 400:
            status, answer = c.json("POST", "/api/settings/branding", {"branding_mode": "custom"})
        info("r: custom branding mode", f"HTTP {status} {json.dumps(answer)[:200]}")
        status, answer = c.json("POST", "/api/client-branding", {"company_name": RDP_COMPANY})
        check("r: the console saves the client branding's company", status == 200, f"HTTP {status} {json.dumps(answer)[:200]}")
    device_id = None
    with section("r: the Companion of companion_run, installed with msiexec"):
        device_id = win_install_run_msi(c)
    if not device_id:
        return
    with section("r: the person's session moves to Remote Desktop"):
        stale_branding_copy()
        info("r: before", rdp("sessions"))
        info("r: the move", rdp("takeover", 400))
        sessions = rdp("sessions")
        me = int(ps("(Get-Process -Id $PID).SessionId") or -1)
        console = re.search(r"console\s+(\d+)\s", sessions)
        console = int(console.group(1)) if console else -1
        if not check("r: this job's session is on Remote Desktop and the console is a session of its own",
                     re.search(rf"rdp-tcp#\d+\s+{re.escape(os.environ.get('USERNAME', ''))}\s+{me}\s+Active", sessions) is not None and console not in (-1, me), sessions):
            return
        time.sleep(20)
        procs = processes()
        info("r: processes", procs)
        info("r: the server runs in session", session_of(procs, "--server"))
        # The owner's call of 4 Dec 2026: the service serves the person's
        # session by default, so the viewer lands there without switching
        check("r: the service serves the person's Remote Desktop session by default, not the sign-in screen",
              session_of(procs, "--server") == [me], f"server in {session_of(procs, '--server')}, the person's session is {me}, the console's {console}")
        check("r: the person's tray runs in their session", me in session_of(procs, "--tray"), procs)
        shot("rdp-person")
    watch = Watch()
    watch.start()
    report = {}
    with section("r: the staff member's session goes to the sign-in screen"):
        pw = WORK / "rdp-device-password"
        pw.write_text("not-the-password", encoding="utf-8")
        code, out = run([sys.executable, str(HERE / "viewer.py"), CONSOLE, "admin", str(WORK / "admin-password"), str(device_id), str(pw), str(OUT), "viewer-rdp"],
                        900, env=dict(os.environ, VIEWER_SWITCH_SESSION="Console"))
        (OUT / "viewer-rdp.json").write_text(out, encoding="utf-8")
        try:
            report = json.loads(out.strip().splitlines()[-1])
        except (ValueError, IndexError):
            info("r: viewer.py", f"exit {code} {out[-600:]}")
        watch.stop.set()
        watch.join(60)
        sw = report.get("switch") or {}
        info("r: the Viewer", {k: report.get(k) for k in ("connected", "frame", "notes")})
        info("r: the switch", {k: sw.get(k) for k in ("sessions", "clicked", "reconnected", "frame", "error", "text")})
        info("r: Allow clicks", watch.clicks)
        check("r: the first session shows the person's desktop after Allow", bool(report.get("frame")), report.get("notes", [])[-3:])
        clicked_at = next((t for t, title, _ in watch.clicks), None)
        # Until the person allowed the first session; the switch comes later
        before_switch = [session_of(p, "--server") for t, p, _ in watch.seen if clicked_at is None or t <= clicked_at + 3]
        check("r: until the staff member switches, the server stays in the person's session",
              [me] in before_switch and all(s in ([me], []) for s in before_switch), before_switch[-8:])
        check("r: the Viewer offers the console's session under Windows sessions and switches to it", sw.get("clicked") and sw.get("reconnected"), sw)
        on_console = [(t, p, texts) for t, p, texts in watch.seen if console in session_of(p, "--server")]
        info("r: seconds with the server in the console's session", [t for t, _, _ in on_console])
        check("r: the server serves the console's sign-in screen after the switch", bool(on_console), [session_of(p, "--server") for _, p, _ in watch.seen][-12:])
        cm_sessions = sorted({s for _, p, _ in on_console for s in session_of(p, "--cm")})
        check("r: while it does, the connection window runs in the person's session", me in cm_sessions, f"connection windows in sessions {cm_sessions}, the person's is {me}")
        check("r: after the switch the server sends the sign-in screen once the person allowed it in their session", console_server_sent_screen(),
              "the newest server log (the server in the console's session) has no video service")
        bars = [texts for _, _, texts in on_console for texts in texts.values() if BAR_SENTENCE in texts]
        bar = bars[-1] if bars else ""
        (OUT / "rdp-bar.txt").write_text(bar, encoding="utf-8")
        check("r: the bar in the person's session says who is connected", bool(bar), [list(texts) for _, _, texts in on_console][-5:])
        any_bars = [texts for _, _, seen in watch.seen for texts in seen.values() if BAR_SENTENCE in texts]
        named = [l for b in any_bars for l in b.splitlines() if RDP_COMPANY in l or RDP_OLD_COMPANY in l]
        check(f"r: the bar names the server's company ({RDP_COMPANY}), not the old one of the person's options (#820)",
              bool(any_bars) and all(RDP_COMPANY in b and RDP_OLD_COMPANY not in b for b in any_bars), sorted(set(named))[:6])
        trays = sorted({s for _, p, _ in on_console for s in session_of(p, "--tray")})
        check("r: the person's tray keeps running", me in trays, trays)
    with section("r: the person's tray while the server stays on the sign-in screen"):
        before = refusals()
        time.sleep(90)
        procs = processes()
        info("r: the server runs in session", session_of(procs, "--server"))
        refused = refusals() - before
        check("r: the server still serves the console's sign-in screen", console in session_of(procs, "--server"), procs)
        # On the runner the tray of either build doesn't reach the server's
        # protected pipe from another session at all, so nothing is logged;
        # the lab's Windows 11 logged a refusal every 5 s
        info("r: refusals of the person's tray logged in 90 s", refused)
    log = companion_service_log()
    (OUT / "companion-service.log").write_text(log, encoding="utf-8")
    info("r: the service and the server about sessions", [l.strip()[:240] for l in log.splitlines() if re.search(r"session changed|sign-in screen|connection window goes|launch|Rejected unauthorized", l)][-20:])
    info("r: refusals in the service log", log.count(IPC_REFUSED))
    shot("rdp-end")

def mac_move():
    """v: a Companion of companion_run (before neodeskapp/neodesk#812, on the
    launchd jobs and sockets it shares with Desktop) with its root service,
    then companion_run_next's bundle put in its place and the jobs restarted,
    as the root service's update does. The new Companion moves itself to
    jobs and sockets of its own. No server needed."""
    import platform

    prefix = "v"
    arch = "arm64" if platform.machine() == "arm64" else "x64"
    old = manifest_asset(companion_manifest(), "macos", arch, "dmg")
    new_dir = NEXT_RELEASES / REPO / COMPANION_NEXT_TAG
    new_manifest = json.loads((new_dir / "manifest.json").read_text(encoding="utf-8")) if (new_dir / "manifest.json").exists() else {}
    new = manifest_asset(new_manifest, "macos", arch, "dmg")
    check(f"{prefix}: both builds have a macOS {arch} dmg", bool(old and new), f"{COMPANION_TAG} {bool(old)} {COMPANION_NEXT_TAG} {bool(new)}")
    if not (old and new) or not mac_install_dmg(release_dir(COMPANION_TAG) / old["name"]):
        return
    code, out = run(["sudo", str(MAC_BIN), "--install-service"], 300)
    info(f"{prefix}: --install-service as root", f"exit {code} {out.strip()[-200:]}")
    device_id = mac_wait_id()
    check(f"{prefix}: the old Companion runs on the shared jobs", MAC_SHARED_PLIST.exists() and not MAC_OWN_PLIST.exists() and bool(device_id),
          f"shared {MAC_SHARED_PLIST.exists()} own {MAC_OWN_PLIST.exists()} ID {device_id}")
    if not device_id:
        return
    run(["sudo", "rm", "-rf", str(MAC_APP)], 120)
    check(f"{prefix}: {COMPANION_NEXT_TAG}'s bundle goes into place", mac_install_dmg(new_dir / new["name"]))
    uid = os.getuid()
    run(["sudo", "launchctl", "kickstart", "-k", MAC_DAEMON], 60)
    run(["launchctl", "kickstart", "-k", f"gui/{uid}/sk.neode.neodesk_server"], 60)
    mac_own_jobs(prefix, device_id)
    info(f"{prefix}: the root service's log about the move", mac_root_log_lines(r"own launchd|shared|move", 20))


# --- the Companion's rules over HTTPS on macOS and Linux (neodesk#826) ---

# The installed Companion on macOS and Linux reads its rules only from an
# HTTPS server: these parts give the server's API port a certificate from a
# test CA the machine trusts (Linux and macOS system trust).
TLS_PARTS = ("mac-rules-https", "linux-rules-https")
API_TLS_DIR = WORK / "api-tls"
TLS_CONTEXT = None


def api_tls():
    """A CA and a certificate for localhost and 127.0.0.1, the CA trusted by
    the system, and the server's environment for TLS on its API port."""
    global API, TLS_CONTEXT
    import datetime
    import ipaddress
    import ssl

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    API_TLS_DIR.mkdir(parents=True, exist_ok=True)
    now = datetime.datetime.now(datetime.timezone.utc)
    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "NeoDesk e2e API test CA")])
    ca = (x509.CertificateBuilder().subject_name(ca_name).issuer_name(ca_name).public_key(ca_key.public_key())
          .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(hours=1))
          .not_valid_after(now + datetime.timedelta(days=2))
          .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
          .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True, content_commitment=False,
                                       key_encipherment=False, data_encipherment=False, key_agreement=False,
                                       encipher_only=False, decipher_only=False), critical=True)
          .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
          .sign(ca_key, hashes.SHA256()))
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    cert = (x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")]))
            .issuer_name(ca_name).public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(hours=1)).not_valid_after(now + datetime.timedelta(days=2))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
            .add_extension(x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
            .sign(ca_key, hashes.SHA256()))
    pem = serialization.Encoding.PEM
    (API_TLS_DIR / "ca.pem").write_bytes(ca.public_bytes(pem))
    (API_TLS_DIR / "server.pem").write_bytes(cert.public_bytes(pem) + ca.public_bytes(pem))
    (API_TLS_DIR / "server.key").write_bytes(key.private_bytes(pem, serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption()))
    ca_file = API_TLS_DIR / "ca.pem"
    if MAC:
        code, out = run(["sudo", "security", "add-trusted-cert", "-d", "-r", "trustRoot", "-k", "/Library/Keychains/System.keychain", str(ca_file)], 60)
    else:
        code, out = sh(f"sudo cp '{ca_file}' /usr/local/share/ca-certificates/neodesk-e2e-api.crt && sudo update-ca-certificates", 120)
    check("the system trusts the API port's test CA", code == 0, out.strip()[-200:])
    TLS_CONTEXT = ssl.create_default_context(cafile=str(ca_file))
    # The apps drop :21114 from an https API address (a RustDesk rule that
    # expects a proxy on 443), so they reach the TLS port through a plain
    # TCP relay on another port
    for host in ("127.0.0.1", "::1"):
        tcp_relay(host, TLS_RELAY_PORT, 21114)
    API = f"https://localhost:{TLS_RELAY_PORT}"
    return {"TLS_CERT": str(API_TLS_DIR / "server.pem"), "TLS_KEY": str(API_TLS_DIR / "server.key"), "TLS_API": "Y"}


TLS_RELAY_PORT = 21443


def tcp_relay(host, port, target):
    """Forwards connections to host:port to 127.0.0.1:target, bytes as they
    are (the TLS stays end to end)."""
    import socket

    def pipe(a, b):
        try:
            while data := a.recv(65536):
                b.sendall(data)
        except OSError:
            pass
        finally:
            for s_ in (a, b):
                try:
                    s_.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    def serve(listener):
        while True:
            client, _ = listener.accept()
            try:
                upstream = socket.create_connection(("127.0.0.1", target), timeout=10)
                upstream.settimeout(None)
            except OSError:
                client.close()
                continue
            threading.Thread(target=pipe, args=(client, upstream), daemon=True).start()
            threading.Thread(target=pipe, args=(upstream, client), daemon=True).start()

    try:
        listener = socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET, socket.SOCK_STREAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind((host, port))
        listener.listen(64)
    except OSError as err:
        info(f"TCP relay on {host}:{port}", repr(err))
        return
    threading.Thread(target=serve, args=(listener,), daemon=True).start()


def mac_daemon_label():
    """The Companion's root service: its own label since neodesk#812, the
    one it shared with Desktop before."""
    own = Path("/Library/LaunchDaemons/sk.neode.neodesk-companion_service.plist")
    return "system/sk.neode.neodesk-companion_service" if own.exists() else MAC_DAEMON


def mac_mount_line(point):
    _, out = run(["mount"], 30)
    return next((line for line in out.splitlines() if f" on {point} (" in line), "")


def mac_image(name):
    """A small disk image with the volume `name`, attached as a person's
    would be (visible in Finder): its mount point."""
    image = WORK / f"{name}.dmg"
    run(["hdiutil", "create", "-size", "32m", "-fs", "HFS+", "-volname", name, "-ov", str(image)], 120)
    code, out = run(["hdiutil", "attach", str(image)], 120)
    info(f"m: hdiutil attach {name}", f"exit {code} {out.strip()[-200:]}")
    return f"/Volumes/{name}"



MAC_DIAG_SCRIPT = r"""
import glob, os, re, sys
def fields(path):
    try:
        text = open(path, encoding="utf-8", errors="replace").read()
    except OSError as err:
        return f"{path}: {err.__class__.__name__}"
    keep = []
    for line in text.splitlines():
        m = re.match(r"\s*'?([A-Za-z0-9_-]+)'?\s*=\s*(.*)", line)
        if not m:
            continue
        key, value = m.groups()
        if key in ("neodesk-device-token", "password", "key_pair", "salt", "enc_id", "unlock_pin") or "secret" in key:
            value = f"<{len(value.strip())} chars>"
        if key in ("id", "api-server", "custom-rendezvous-server", "key", "neodesk-device-token", "neodesk-device-token-id",
                   "neodesk-device-token-api", "companion", "receiver", "conn-type") or key.startswith("neodesk-"):
            keep.append(f"{key}={value.strip()[:120]}")
    return f"{path}: " + "; ".join(keep)
for home in sys.argv[1:]:
    for root, _dirs, files in os.walk(os.path.join(home, "Library")):
        for name in sorted(files):
            if name.endswith(".toml") and "NeoDesk" in root + name:
                print(fields(os.path.join(root, name)))
"""


def mac_rules_diag(prefix):
    """What the root service and the agent hold: the server, the ID and the
    device token's ID and API (not the token), and the root service's log."""
    import shlex

    script = WORK / "mac-diag.py"
    script.write_text(MAC_DIAG_SCRIPT, encoding="utf-8")
    _, out = run(["sudo", "/usr/bin/python3", "-I", str(script), "/var/root", str(Path.home())], 60)
    for line in out.splitlines():
        info(f"{prefix}: config", line[:600])
    _, out = run(["sudo", "sh", "-c", "find /var/root/Library/Logs /Library/Logs " + shlex.quote(str(Path.home() / "Library/Logs")) + " -path '*NeoDesk*' -type f 2>/dev/null"], 60)
    info(f"{prefix}: NeoDesk log files", out.strip().splitlines()[-30:])
    _, out = run(["sudo", "sh", "-c", "for f in /var/root/Library/Logs/NeoDesk*/*/*.log /var/root/Library/Logs/NeoDesk*/*.log; do [ -f \"$f\" ] && echo \"== $f\" && tail -n 120 \"$f\"; done"], 60)
    (OUT / f"{prefix}-root-service.log").write_text(out, encoding="utf-8")
    info(f"{prefix}: root service log lines", [l.strip()[:300] for l in out.splitlines() if re.search(r"resource|token|policy|TLS|enroll|sync", l, re.I)][-30:])
    _, out = run(["sh", "-c", "ps -axo user,pid,command | grep -i '[N]eoDesk'"], 30)
    info(f"{prefix}: processes", out.strip().splitlines())



def rc_cleared(c, prefix, device_id, kind, seconds=240):
    """After the rules went: the device reports nothing on `kind` any more,
    or reports it as compliant."""
    def cleared():
        report = rc_reports(c, device_id).get(kind)
        return "cleared" if not report or report.get("state") == "compliant" else None
    done = wait_for(cleared, seconds, 5)
    check(f"{prefix}: without the rule the device reports nothing to do on {kind}", bool(done), json.dumps(rc_reports(c, device_id).get(kind)))


def mac_pf_main():
    """pf's status and main ruleset (rules, nat, dummynet), without ALTQ's
    noise."""
    _, out = run(["sudo", "sh", "-c", "pfctl -s info 2>/dev/null | head -1; for w in rules nat dummynet; do pfctl -s $w 2>/dev/null; done"], 60)
    lines = [line for line in out.splitlines() if line.strip() and "ALTQ" not in line]
    # "Status: Disabled for 0 days 00:01:03": the time since doesn't count
    return "\n".join(re.sub(r"^(Status: \w+).*?(Debug:)", r"\1 \2", line) for line in lines)


def mac_late_image(name):
    """A disk image attached without mounting and then mounted, as Disk
    Arbitration mounts a USB drive plugged in: hdiutil gives an image up
    when its own mount is refused, a drive stays."""
    image = WORK / f"{name}.dmg"
    run(["hdiutil", "create", "-size", "32m", "-fs", "HFS+", "-volname", name, "-ov", str(image)], 120)
    code, out = run(["hdiutil", "attach", "-nomount", str(image)], 120)
    info(f"m: hdiutil attach -nomount {name}", f"exit {code} {out.strip()[-200:]}")
    part = next((line.split()[0] for line in out.splitlines() if "Apple_HFS" in line), "")
    code, out = run(["diskutil", "mount", part], 120) if part else (1, "no HFS partition")
    info(f"m: diskutil mount {part}", f"exit {code} {out.strip()[-200:]}")
    return f"/Volumes/{name}"


def mac_crash_reports():
    """The root service's crash reports, kept next to the results."""
    _, out = run(["sudo", "sh", "-c", "ls -1 /Library/Logs/DiagnosticReports/ 2>/dev/null | grep -i -e service -e neodesk"], 60)
    names = [n for n in out.splitlines() if n.strip()]
    info("m: crash reports", names[-10:])
    if names:
        target = OUT / "crash-reports"
        sh(f"mkdir -p '{target}'; sudo sh -c 'for f in /Library/Logs/DiagnosticReports/*; do case \"$f\" in *[Ss]ervice*|*NeoDesk*) cp \"$f\" \"$1\"/;; esac; done' _ '{target}'; sudo chown -R $(id -u) '{target}'; true")


def mac_screens():
    """The screens as the Companion's own helper lists them in this
    session: [{"id", "primary", "size": [w, h], "sizes": [[w, h], ...]}]."""
    # The bundle's service binary, which the root service starts as the
    # person too: the app's own program starts AppKit first
    code, out = run([str(MAC_APP / "Contents" / "MacOS" / "service"), "--resource-screens", "list"], 60)
    for line in reversed(out.splitlines()):
        if line.strip().startswith("["):
            try:
                return json.loads(line)
            except ValueError:
                break
    info("m: the screen helper's list", f"exit {code} {out.strip()[-300:]}")
    _, profiler = run(["system_profiler", "SPDisplaysDataType"], 60)
    info("m: the displays as system_profiler shows them", [l.strip() for l in profiler.splitlines() if re.search(r"Resolution|Display Type|Online|Main", l)][:8])
    return []


def mac_fake_app(name):
    """/Applications/<name>.app whose program is a copy of /bin/sleep: an
    app of the person's as the allowed-programs rule sees it."""
    bundle = Path("/Applications") / f"{name}.app"
    program = bundle / "Contents" / "MacOS" / name
    run(["sudo", "mkdir", "-p", str(program.parent)], 30)
    run(["sudo", "cp", "/bin/sleep", str(program)], 30)
    run(["sudo", "chmod", "755", str(program)], 30)
    return program


def mac_start(program):
    """Starts `program 600` as this user: its Popen."""
    return subprocess.Popen([str(program), "600"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def still_running(proc, seconds):
    """Whether `proc` still runs after `seconds`."""
    try:
        proc.wait(timeout=seconds)
        return False
    except subprocess.TimeoutExpired:
        return True


def mac_display_sleeps():
    """How many times pmset's log says the display went to sleep."""
    _, out = run(["pmset", "-g", "log"], 60)
    return len(re.findall(r"Display is turned off", out))


def mac_rules(c):
    """m: the Companion of companion_run on macOS, joined to a server whose
    API port speaks HTTPS, follows the disk rules (read-only disks and
    hidden volumes, with disk images standing in for USB drives) and the
    bandwidth limit, and puts everything back when the rules go
    (neodeskapp/neodesk#826, #831)."""
    import platform

    prefix = "m"
    arch = "arm64" if platform.machine() == "arm64" else "x64"
    manifest = companion_manifest()
    dmg = manifest_asset(manifest, "macos", arch, "dmg")
    check(f"{prefix}: {COMPANION_TAG} has a macOS {arch} dmg", bool(dmg), [a.get("name") for a in manifest.get("assets", [])])
    if not dmg or not mac_install_dmg(release_dir(COMPANION_TAG) / dmg["name"]):
        return
    code, out = run(["sudo", str(MAC_BIN), "--install-service"], 300)
    info(f"{prefix}: --install-service as root", f"exit {code} {out.strip()[-300:]}")
    label = mac_daemon_label()
    info(f"{prefix}: the root service's label", label)
    device_id = mac_wait_id()
    check(f"{prefix}: the Companion's agent answers on its IPC", bool(device_id), f"{mac_app('--get-id')} {mac_processes()}")
    if not device_id:
        return
    set_server_by_cli(lambda option, value: mac_app("--option", option, value))
    # The root service reads the rules from the server in its own config and
    # takes the agent's device token only for that address
    set_server_by_cli(lambda option, value: run(["sudo", str(MAC_BIN), "--option", option, value], 60))
    run(["sudo", "launchctl", "kickstart", "-k", mac_daemon_label()], 60)
    check(f"{prefix}: the Companion's API address is HTTPS", mac_app("--option", "api-server") == API, mac_app("--option", "api-server"))
    approve_if_waiting(c, prefix, device_id)
    check(f"{prefix}: the server sees the Companion online", online(device_id), short(peer(device_id), ("id", "last_online", "hostname")))
    time.sleep(45)
    mac_rules_diag(prefix)

    def restart():
        run(["sudo", "launchctl", "kickstart", "-k", mac_daemon_label()], 60)

    with section("m: read-only disks and hidden volumes (Disk Arbitration)"):
        run(["sudo", "touch", "/var/run/neodesk-test-disk-images"], 30)
        ro, hide = mac_image("NDRO"), mac_image("NDHIDE")
        check("m: the test volume takes files before any rule", can_write(f"{ro}/before.txt"))
        check("m: the volume to hide is browsable before any rule", "nobrowse" not in mac_mount_line(hide), mac_mount_line(hide))
        rc_rules(c, prefix, {"disks": {"readonly": True, "hidden_partitions": [hide, "/", "/mnt/x"]}}, restart)
        # partial: /mnt/x is no volume's mount point; the report names the
        # parts that aren't done, the mounts below show the rest
        report = rc_report(c, prefix, device_id, "disks", ("partial",), contains=f"{hide} hidden from Finder")
        detail = report.get("detail", "")
        check(f"m: the report says {hide} is hidden from Finder and / stays visible", f"{hide} hidden from Finder" in detail and "/ stays visible" in detail, detail)
        ro_line = wait_for(lambda: "read-only" in mac_mount_line(ro) and mac_mount_line(ro), 120, 3)
        check("m: the volume is mounted read-only now", bool(ro_line), mac_mount_line(ro))
        check("m: it takes no files", not can_write(f"{ro}/during.txt"))
        hidden_line = wait_for(lambda: "nobrowse" in mac_mount_line(hide) and mac_mount_line(hide), 120, 3)
        check("m: the volume to hide is mounted with nobrowse (out of Finder)", bool(hidden_line), mac_mount_line(hide))
        late = mac_late_image("NDLATE")
        late_line = wait_for(lambda: "read-only" in mac_mount_line(late) and mac_mount_line(late), 60, 3)
        check("m: a disk attached while the rule holds is read-only from the start", bool(late_line), mac_mount_line(late))
        info("m: the root service's log about volumes", mac_root_log_lines(r"resource|volume|Disk Arbitration", 20))
        rc_rules(c, prefix, {}, restart)
        rc_cleared(c, prefix, device_id, "disks")
        back = wait_for(lambda: "read-only" not in mac_mount_line(ro) and mac_mount_line(ro), 120, 3)
        check("m: without the rules the volume is writable again", bool(back), mac_mount_line(ro))
        check("m: and takes files", can_write(f"{ro}/after.txt"))
        shown = wait_for(lambda: "nobrowse" not in mac_mount_line(hide) and mac_mount_line(hide), 120, 3)
        check("m: and the hidden volume is browsable again", bool(shown), mac_mount_line(hide))
        for point in (ro, hide, late):
            run(["hdiutil", "detach", point, "-force"], 60)
        run(["sudo", "rm", "-f", "/var/run/neodesk-test-disk-images"], 30)

    with section("m: bandwidth per user (not supported on macOS)"):
        url = "https://speed.cloudflare.com/__down?bytes=60000000"

        def speed(as_root=False):
            command = (["sudo"] if as_root else []) + ["curl", "-s", "-o", "/dev/null", "-m", "15", "-w", "%{speed_download}", url]
            _, out = run(command, 60)
            try:
                return float(out.strip().splitlines()[-1].replace(",", "."))
            except (ValueError, IndexError):
                return 0.0
        _, pf_before = run(["sudo", "pfctl", "-s", "References"], 30)
        main_before = mac_pf_main()
        info("m: pf's status and main rules before", main_before.splitlines()[:8])
        free = speed()
        info("m: a download of this user without a limit, bytes/s", f"{free:.0f}")
        rc_rules(c, prefix, {"quotas": {"bandwidth_limit_bps": 8_000_000}}, restart)
        report = rc_report(c, prefix, device_id, "quotas", ("unsupported",), contains="can't limit bandwidth per user")
        info("m: the usage limits report", report)
        # pf can't hold a limit per user on macOS (dummynet rules don't
        # match the user): nothing is loaded and the download stays as it is
        _, rules = run(["sudo", "pfctl", "-a", "com.apple/neodesk", "-s", "dummynet"], 30)
        check("m: NeoDesk loads no dummynet rules", "pipe" not in rules, rules.strip()[-300:])
        check("m: pf's status and main rules stay as they were under the rule", mac_pf_main() == main_before, mac_pf_main().splitlines()[:8])
        limited = speed()
        info("m: the same download under the rule, bytes/s", f"{limited:.0f}")
        rc_rules(c, prefix, {}, restart)
        rc_cleared(c, prefix, device_id, "quotas")
        gone = wait_for(lambda: "pipe" not in run(["sudo", "pfctl", "-a", "com.apple/neodesk", "-s", "dummynet"], 30)[1], 120, 5)
        check("m: without the rule NeoDesk's dummynet rules are gone", bool(gone))
        _, pf_after = run(["sudo", "pfctl", "-s", "References"], 30)
        info("m: pf's enable references before and after", f"{pf_before.strip()[-200:]} / {pf_after.strip()[-200:]}")
        main_after = wait_for(lambda: mac_pf_main() == main_before and main_before, 60, 5)
        check("m: pf's status and main rules are as they were", bool(main_after), mac_pf_main().splitlines()[:8])
        again = speed()
        check("m: and the download is fast again", again > 3_000_000, f"{again:.0f} B/s")

    with section("m: monitors (highest resolution, screen power schedule)"):
        screens = mac_screens()
        info("m: the screens", screens)
        primary = next((s_ for s_ in screens if s_.get("primary")), screens[0] if screens else None)
        # The console's caps are 1920x1080, 2560x1440 and 3840x2160: the
        # screen first gets a size that one of them has to shrink
        cap = None
        if primary:
            caps = [(1920, 1080), (2560, 1440), (3840, 2160)]
            sizes = [tuple(z) for z in primary.get("sizes", [])]
            over = sorted(((z, k) for z in sizes for k in caps if (z[0] > k[0] or z[1] > k[1]) and any(y[0] <= k[0] and y[1] <= k[1] for y in sizes)), key=lambda t: (t[1], t[0]))
            if over:
                start, cap = over[0]
                code, out = run([str(MAC_APP / "Contents" / "MacOS" / "service"), "--resource-screens", "set", primary["id"], str(start[0]), str(start[1])], 60)
                info(f"m: the screen set to {start[0]}x{start[1]} first", f"exit {code} {out.strip()[-200:]}")
                primary = next((s_ for s_ in mac_screens() if s_["id"] == primary["id"]), primary)
        info("m: the cap the screen is over", cap)
        # The resolution first, on its own: a screen asleep under the power
        # schedule is no active display, and the helper lists none then
        if cap:
            rc_rules(c, prefix, {"monitors": {"resolution": f"{cap[0]}x{cap[1]}"}}, restart)
            report = rc_report(c, prefix, device_id, "monitors", ("compliant", "partial"), contains=f"{cap[0]}x{cap[1]} or less")
            info("m: the monitors report", report)
            capped = wait_for(lambda: next((s_["size"] for s_ in mac_screens() if s_["id"] == primary["id"] and s_["size"][0] <= cap[0] and s_["size"][1] <= cap[1]), None), 120, 5)
            check(f"m: the screen runs at most {cap[0]}x{cap[1]} now", bool(capped), mac_screens())
            rc_rules(c, prefix, {}, restart)
            rc_cleared(c, prefix, device_id, "monitors")
            back = wait_for(lambda: next((s_ for s_ in mac_screens() if s_["id"] == primary["id"] and s_["size"] == primary["size"]), None), 120, 5)
            check(f"m: without the rule the screen is back at {primary['size'][0]}x{primary['size'][1]}", bool(back), mac_screens())
        sleeps = mac_display_sleeps()
        rc_rules(c, prefix, {"monitors": {"power_schedule": "off:00:00-23:59"}}, restart)
        report = rc_report(c, prefix, device_id, "monitors", ("compliant", "partial"))
        info("m: the monitors report", report)
        slept = wait_for(lambda: mac_display_sleeps() > sleeps, 240, 10)
        check("m: the screens went to sleep inside the schedule while nobody used the Mac", bool(slept), f"before {sleeps}, now {mac_display_sleeps()}")
        rc_rules(c, prefix, {}, restart)
        rc_cleared(c, prefix, device_id, "monitors")
        run(["caffeinate", "-u", "-t", "2"], 30)

    with section("m: disk health"):
        rc_rules(c, prefix, {"disks": {"smart_monitoring": True}}, restart)
        report = rc_report(c, prefix, device_id, "disks", ("compliant", "noncompliant", "unsupported"))
        info("m: the disk health report", report)
        # The runners' disks are virtual and report no S.M.A.R.T. status
        check("m: the report reads the disks' health, or says the disk reports none", (report.get("state") in ("compliant", "noncompliant") and bool(report.get("detail")))
              or (report.get("state") == "unsupported" and "reports no health" in report.get("detail", "")), report)
        rc_rules(c, prefix, {}, restart)
        rc_cleared(c, prefix, device_id, "disks")

    with section("m: allowed programs"):
        allowed, blocked = mac_fake_app("NDAllowed"), mac_fake_app("NDBlocked")
        before = mac_start(blocked)
        time.sleep(2)
        rc_rules(c, prefix, {"quotas": {"process_whitelist": ["NDAllowed", "Terminal"]}}, restart)
        report = rc_report(c, prefix, device_id, "quotas", ("partial", "compliant"), contains="unlisted apps are ended")
        info("m: the usage limits report", report)
        ok = mac_start(allowed)
        bad = mac_start(blocked)
        check("m: an app not on the list ends within seconds of its start", not still_running(bad, 20))
        check("m: an app on the list keeps running", ok.poll() is None)
        check("m: an app that ran before the rule keeps running", before.poll() is None)
        rc_rules(c, prefix, {}, restart)
        rc_cleared(c, prefix, device_id, "quotas")
        time.sleep(5)
        again = mac_start(blocked)
        check("m: without the rule that app runs again", still_running(again, 15))
        for proc in (before, ok, again):
            proc.kill()
        run(["sudo", "rm", "-rf", "/Applications/NDAllowed.app", "/Applications/NDBlocked.app"], 30)

    with section("m: uninstalling lifts the rules"):
        run(["sudo", "touch", "/var/run/neodesk-test-disk-images"], 30)
        ro = mac_image("NDUN")
        rc_rules(c, prefix, {"disks": {"readonly": True}}, restart)
        on = wait_for(lambda: "read-only" in mac_mount_line(ro), 180, 5)
        check("m: the rule holds before the uninstall", bool(on), mac_mount_line(ro))
        code, out = run(["sudo", str(MAC_BIN), "--uninstall-service"], 300)
        info("m: --uninstall-service", f"exit {code} {out.strip()[-200:]}")
        off = wait_for(lambda: "read-only" not in mac_mount_line(ro) and mac_mount_line(ro), 120, 5)
        check("m: after the uninstall the volume is writable", bool(off), mac_mount_line(ro))
        check("m: and takes files", can_write(f"{ro}/after-uninstall.txt"))
        run(["hdiutil", "detach", ro, "-force"], 60)
        run(["sudo", "rm", "-f", "/var/run/neodesk-test-disk-images"], 30)
        _, left = run(["sudo", "sh", "-c", "ls /var/run/neodesk-* /var/root/Library/Preferences/*/resource-control.json 2>/dev/null; grep -l 'NeoDesk Companion.app' /Library/LaunchDaemons/*.plist /Library/LaunchAgents/*.plist 2>/dev/null; pfctl -a com.apple/neodesk -s dummynet 2>/dev/null | grep -v ALTQ; dnctl list 2>/dev/null | grep -E '^4100'"], 60)
        check("m: the uninstall leaves no NeoDesk state, launchd jobs, pf rules or pipes behind", not left.strip(), left.strip()[-300:])
        mac_crash_reports()


# --- neodesk:// links with Desktop and the Companion on one Mac (neodesk#812) ---

LSREGISTER = "/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"
MAC_DESKTOP = Path("/Applications/NeoDesk Desktop.app")


def mac_link_handler(link):
    """The app macOS opens `link` with, as Launch Services answers."""
    script = f'ObjC.import("AppKit"); var u = $.NSWorkspace.sharedWorkspace.URLForApplicationToOpenURL($.NSURL.URLWithString("{link}")); u.isNil() ? "" : u.path.js'
    _, out = run(["osascript", "-l", "JavaScript", "-e", script], 60)
    return out.strip().splitlines()[-1] if out.strip() else ""


def mac_started_with(link):
    """The processes whose command line ends with `link`."""
    _, out = run(["ps", "-axo", "pid,command"], 30)
    return [line.strip() for line in out.splitlines() if line.rstrip().endswith(" " + link)]


def mac_links(c):
    """l: NeoDesk Desktop of desktop_run and the Companion of companion_run
    on one Mac. macOS opens neodesk:// links with Desktop; Desktop hands the
    Companion's (support, join, its pages) on by starting the installed
    Companion with that one link, and keeps its own (settings)."""
    import platform

    prefix = "l"
    arch = "arm64" if platform.machine() == "arm64" else "x64"
    manifest = companion_manifest()
    dmg = manifest_asset(manifest, "macos", arch, "dmg")
    check(f"{prefix}: {COMPANION_TAG} has a macOS {arch} dmg", bool(dmg), [a.get("name") for a in manifest.get("assets", [])])
    if not dmg or not mac_install_dmg(release_dir(COMPANION_TAG) / dmg["name"]):
        return
    desktop_dmg = next(iter(sorted(Path("run-desktop-mac").rglob("*.dmg"))), None)
    check(f"{prefix}: desktop_run has a macOS dmg", bool(desktop_dmg), [str(p) for p in Path("run-desktop-mac").rglob("*")][:10])
    if not desktop_dmg:
        return
    mnt = WORK / "dmg-desktop"
    mnt.mkdir(exist_ok=True)
    run(["hdiutil", "attach", "-nobrowse", "-readonly", "-mountpoint", str(mnt), str(desktop_dmg)], 300)
    try:
        app = next(iter(sorted(mnt.glob("*.app"))), None)
        code, out = run(["sudo", "ditto", str(app), str(MAC_DESKTOP)], 300) if app else (1, "no app in the dmg")
    finally:
        run(["hdiutil", "detach", str(mnt), "-force"], 120)
    run(["sudo", "xattr", "-cr", str(MAC_DESKTOP)], 60)
    check(f"{prefix}: Desktop is in /Applications next to the Companion", code == 0 and MAC_DESKTOP.is_dir() and MAC_APP.is_dir(), out.strip()[-200:])
    for bundle in (MAC_APP, MAC_DESKTOP):
        run([LSREGISTER, "-f", str(bundle)], 120)
    # Both apps carry one bundle ID, so macOS may pick either for a link;
    # each hands the other's links on
    handler = mac_link_handler("neodesk://settings")
    info(f"{prefix}: the app macOS picks for neodesk:// links", handler)
    desktop_program = MAC_DESKTOP / "Contents" / "MacOS" / MAC_DESKTOP.stem

    def in_app(link, bundle):
        return [p for p in mac_started_with(link) if str(bundle) in p]

    def running(bundle):
        return [p for p in mac_processes() if str(bundle) in p]

    def quit_apps():
        run(["pkill", "-f", "/Applications/NeoDesk"], 30)
        time.sleep(3)

    # Desktop started with one of the Companion's links hands it on
    quit_apps()
    subprocess.Popen([str(desktop_program), "neodesk://help"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    started = wait_for(lambda: in_app("neodesk://help", MAC_APP), 90, 3)
    check(f"{prefix}: Desktop hands neodesk://help to the Companion, started with that one link", bool(started), mac_started_with("neodesk://help") or mac_processes())
    # The Companion started with one of Desktop's links hands it on
    quit_apps()
    subprocess.Popen([str(MAC_BIN), "neodesk://settings"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    started = wait_for(lambda: in_app("neodesk://settings", MAC_DESKTOP), 90, 3)
    check(f"{prefix}: the Companion hands neodesk://settings to Desktop, started with that one link", bool(started), mac_started_with("neodesk://settings") or mac_processes())
    # Opened through macOS: each link ends up in its app
    quit_apps()
    run(["open", "neodesk://settings"], 60)
    landed = wait_for(lambda: running(MAC_DESKTOP), 90, 3)
    check(f"{prefix}: neodesk://settings opened through macOS ends up in Desktop", bool(landed), mac_processes())
    quit_apps()
    run(["open", "neodesk://tickets/24"], 60)
    landed = wait_for(lambda: running(MAC_APP), 90, 3)
    check(f"{prefix}: neodesk://tickets/24 opened through macOS ends up in the Companion", bool(landed), mac_processes())
    time.sleep(10)
    check(f"{prefix}: and Desktop doesn't keep it", not in_app("neodesk://tickets/24", MAC_DESKTOP), mac_started_with("neodesk://tickets/24"))
    _, logs = run(["sh", "-c", "grep -rh 'Handed a neodesk:// link' ~/Library/Logs/NeoDesk* 2>/dev/null | tail -8"], 30)
    info(f"{prefix}: the apps' log about the hand-overs", logs.strip().splitlines())
    run(["pkill", "-f", "NeoDesk"], 30)


def linux_companion_rules(c, portal):
    """n: the Companion's Linux files, joined to a server whose API port
    speaks HTTPS, read the rules and report them: the monitor rule against
    Xvfb's one screen and a hidden partition on a loop disk. The rules
    themselves are proven with NeoDesk Headless in linux-rules, which
    reads them over plain HTTP (neodeskapp/neodesk#826)."""
    prefix = "n"
    linux_pair(c, portal)
    # linux_pair ends the Companion's processes: --server again
    sh(f"sudo env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin HOME=/root DISPLAY=:77 nohup {LINUX_APP} --server >> '{OUT / 'linux-companion-server.log'}' 2>&1 &")
    device_id = wait_for(lambda: re.fullmatch(r"\d{6,}", linux_app("--get-id")) and linux_app("--get-id"), 60, 2) or ""
    check(f"{prefix}: the Companion's --server runs again", bool(device_id), device_id)
    if not device_id:
        return
    check(f"{prefix}: the Companion's API address is HTTPS", linux_app("--option", "api-server") == API, linux_app("--option", "api-server"))

    def restart():
        sh(f"sudo pkill -f '^{LINUX_APP} --server'; true")
        time.sleep(3)
        sh(f"sudo env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin HOME=/root DISPLAY=:77 nohup {LINUX_APP} --server >> '{OUT / 'linux-companion-server.log'}' 2>&1 &")

    image, point = WORK / "nd-hidden.img", "/mnt/nd-hidden"
    sh(f"truncate -s 64M '{image}' && mkfs.ext4 -q -F '{image}' && sudo mkdir -p {point} && sudo mount -o loop '{image}' {point}", 120)
    rc_rules(c, prefix, {"monitors": {"max_count": 1}, "disks": {"hidden_partitions": [point]}}, restart)
    # The Companion's --server runs as root under Xvfb here, outside any
    # desktop session, so the monitor rule can only be reported as such
    rc_report(c, prefix, device_id, "monitors", ("compliant", "unsupported"), seconds=300)
    rc_report(c, prefix, device_id, "disks", ("compliant", "partial"), contains=f"{point} hidden from file managers", seconds=300)
    _, props = sh(f"udevadm info --query=property --name=$(findmnt -no SOURCE {point})")
    check(f"{prefix}: UDisks is told to ignore the hidden file system", "UDISKS_IGNORE=1" in props, props[-200:])
    rc_rules(c, prefix, {}, restart)
    gone = wait_for(lambda: "UDISKS_IGNORE=1" not in sh(f"udevadm info --query=property --name=$(findmnt -no SOURCE {point})")[1], 300, 5)
    check(f"{prefix}: without the rules UDisks no longer ignores it", bool(gone))
    sh(f"sudo umount {point}; sudo pkill -f '^{LINUX_APP}'; true")



def keep_app_logs():
    """The apps' own logs, next to the results."""
    target = OUT / "app-logs"
    try:
        if WINDOWS:
            roots = [Path(os.environ.get("APPDATA", "")), Path(os.environ.get("ProgramData", "")), Path(r"C:\Windows\ServiceProfiles\LocalService\AppData\Roaming"),
                     Path(r"C:\Windows\System32\config\systemprofile\AppData\Roaming")]
            folders = [p for root in roots if root.is_dir() for p in root.glob("NeoDesk*") if (p / "log").is_dir()]
            for folder in folders:
                shutil.copytree(folder / "log", target / folder.parent.name / folder.name, dirs_exist_ok=True)
        elif MAC:
            for folder in Path.home().glob("Library/Logs/NeoDesk*"):
                shutil.copytree(folder, target / folder.name, dirs_exist_ok=True)
            # The root service's
            sh(f"mkdir -p '{target}/root'; sudo sh -c 'cp -R /var/root/Library/Logs/NeoDesk* \"$1\"/' _ '{target}/root' 2>/dev/null; "
               f"sudo cp /var/log/*service.err /var/log/*service.out '{target}/root/' 2>/dev/null; sudo chown -R $(id -u) '{target}'; true")
        else:
            sh(f"mkdir -p '{target}/user' '{target}/root'; cp -r ~/.local/share/logs/. '{target}/user/' 2>/dev/null; "
               f"sudo cp -r /root/.local/share/logs/. '{target}/root/' 2>/dev/null; sudo chown -R $(id -u) '{target}'; true")
    except Exception as err:  # noqa: BLE001
        info("app logs not kept", repr(err))


# --- the Wazuh agent (neodeskapp/neodesk-client#272) -----------------------

WAZUH_VERSION = os.environ.get("E2E_WAZUH_VERSION", "4.14.11")
WAZUH_DIR = WORK / "wazuh"


def wazuh_up():
    """A Wazuh manager and indexer in Docker on this runner, with the
    server repository's own fixture (.github/test-wazuh/up.sh): fresh
    certificates and random passwords, written to its env file."""
    script = WORK / "wazuh-up.sh"
    ref = os.environ.get("E2E_WAZUH_UP_REF", "main")
    code, out = sh(f"curl -fsSL 'https://raw.githubusercontent.com/neodeskapp/neodesk/{ref}/.github/test-wazuh/up.sh' -o '{script}'", 120)
    if not check("w: the Wazuh fixture is there", code == 0, out.strip()[-200:]):
        return None
    code, out = sh(f"bash '{script}' start '{WAZUH_VERSION}' '{WAZUH_DIR}'", 1200)
    (OUT / "wazuh-up.log").write_text(out, encoding="utf-8")
    if not check(f"w: Wazuh {WAZUH_VERSION} runs in Docker on this runner", code == 0, out.strip()[-300:]):
        return None
    env = {}
    for line in (WAZUH_DIR / "env").read_text().splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            env[k] = v
    env["CA"] = Path(env["WAZUH_CA_FILE"]).read_text()
    return env


def wazuh_down():
    script = WORK / "wazuh-up.sh"
    # The manager's whole ossec.log (scanned for keys like the rest)
    code, log = wazuh_manager_sh("cat /var/ossec/logs/ossec.log", 120)
    if log:
        (OUT / "wazuh-manager-ossec.log").write_text(log, encoding="utf-8")
    if script.exists():
        code, out = sh(f"bash '{script}' logs > '{OUT}/wazuh-containers.log' 2>&1; bash '{script}' stop '{WAZUH_DIR}'", 300)
        info("w: Wazuh removed", f"exit {code}")


class WazuhAdmin:
    """Wazuh's API as its admin: what a person checks on the Wazuh side."""

    def __init__(self, env):
        import ssl
        self.env = env
        self.ctx = ssl.create_default_context(cadata=env["CA"])
        self.token = ""

    def call(self, method, path):
        # Wazuh's token lasts 15 minutes and a restart of the manager ends
        # it: sign in again once on 401
        for attempt in (0, 1):
            if not self.token:
                auth = base64.b64encode(f"{self.env['WAZUH_API_ADMIN_USER']}:{self.env['WAZUH_API_ADMIN_PASSWORD']}".encode()).decode()
                req = urllib.request.Request(self.env["WAZUH_API_URL"] + "/security/user/authenticate?raw=true", method="POST",
                                             headers={"Authorization": "Basic " + auth})
                with urllib.request.urlopen(req, context=self.ctx, timeout=60) as resp:
                    self.token = resp.read().decode()
            req = urllib.request.Request(self.env["WAZUH_API_URL"] + path, method=method, headers={"Authorization": "Bearer " + self.token})
            try:
                with urllib.request.urlopen(req, context=self.ctx, timeout=60) as resp:
                    return json.loads(resp.read().decode())
            except urllib.error.HTTPError as e:
                if e.code != 401 or attempt:
                    raise
                self.token = ""

    def agents(self, query):
        return self.call("GET", "/agents?" + query)["data"]["affected_items"]


def wazuh_states(c, device_id):
    status, answer = c.json("GET", f"/api/devices/{device_id}/wazuh")
    return (answer.get("data") or {}).get("agent_states") or []


def wazuh_state(c, device_id, conn):
    for s in wazuh_states(c, device_id):
        if s.get("connection_id") == conn:
            return s
    return {}


def wazuh_install(c, device_id, conn, manager, label, on_start=None, wait=True):
    """Asks for the agent and waits until the task ended: its final state.
    on_start gets the state the console answered first, before the wait."""
    body = {"connection_id": conn, "manager_address": manager}
    status, answer = 0, {}

    # The device's client lists wazuh_agent_v1 in its first verified
    # heartbeat, until then the server refuses it as too old; right after
    # the setup Wazuh can answer with the old permissions for a moment
    def asked():
        nonlocal status, answer
        status, answer = c.json("POST", f"/api/devices/{device_id}/wazuh/agent", body)
        return not ((status == 409 and answer.get("code") == "client_too_old") or status == 502)
    wait_for(asked, 240, 10)
    started = (answer.get("data") or {}).get("agent_state") or {}
    if on_start and started.get("agent_id"):
        on_start(started)
    check(f"{label}: the console takes the install", status == 200 and started.get("state") == "installing",
          f"HTTP {status} {answer.get('code')}")
    if status != 200 or not wait:
        return {}, started
    final = wait_for(lambda: (lambda s: s if s.get("state") not in ("installing", None) else None)(wazuh_state(c, device_id, conn)), 900, 10) or {}
    info(f"{label}: the install ended", f"{final.get('state')} {final.get('code')} {final.get('message')}")
    return final, started


def synced_state(c, device_id, conn, state):
    """Waits for the device's state, asking for a sync of Wazuh each
    round: "connected" comes from Wazuh only."""
    def seen():
        c.json("POST", f"/api/integrations/wazuh/connections/{conn}/sync", {})
        return wazuh_state(c, device_id, conn).get("state") == state
    return wait_for(seen, 300, 15)


def fleet_output(c, task_id):
    status, answer = c.json("GET", f"/api/panel/fleet/tasks/{task_id}/output")
    return json.dumps(answer)


# The Wazuh agents' keys of this run, in memory only: never in a file, on
# a command line or in a line the harness writes. record() masks them, and
# publication_scan() looks for them in everything the job uploads.
SECRETS = []
# Agents whose key couldn't be read into memory: the scan can't look for
# them, so the run fails and publishes nothing.
KEYS_MISSED = []
# The part's console output, held until the scan passed (hold_output).
HELD = None


def hold_output():
    """Holds everything the part prints, tracebacks included, until the
    key scan passed: only then does it reach the job's log."""
    global HELD
    HELD = io.StringIO()
    sys.stdout = sys.stderr = HELD


def release_output(passed):
    global HELD
    if HELD is None:
        return
    sys.stdout, sys.stderr = sys.__stdout__, sys.__stderr__
    if passed:
        sys.stdout.write(HELD.getvalue())
    else:
        print("The Wazuh part's output and artifacts are withheld: its key scan failed.", flush=True)
    HELD = None


def secret_forms(key):
    """The forms a key can take in a file: as written, in capitals, in
    base64 at each alignment, its bytes in hex, and the 32 bytes it
    stands for with their base64."""
    raw = key.encode()
    forms = {raw, raw.upper(), raw.hex().encode(), raw.hex().upper().encode()}
    blobs = [raw]
    try:
        blobs.append(bytes.fromhex(key))
        forms.add(bytes.fromhex(key))
    except ValueError:
        pass
    for blob in blobs:
        for i in range(3):
            part = blob[i:]
            cut = len(part) - len(part) % 3
            for enc in (base64.b64encode(part[:cut]), base64.urlsafe_b64encode(part[:cut])):
                if len(enc) >= 24:
                    forms.add(enc)
    return [f for f in forms if len(f) >= 16]


def remember_secret(value):
    """A secret of the run the scan looks for (a token, a password)."""
    if value and value not in SECRETS:
        SECRETS.append(value)


def remember_device_key():
    """The device's Ed25519 secret key, read from the service's config
    into memory, for the scan: the 64 bytes and the 32-byte seed in hex,
    whose other forms secret_forms makes."""
    import glob as globmod
    if WINDOWS:
        texts = []
        for pattern in (r"C:\Windows\ServiceProfiles\**\*.toml",
                        r"C:\Windows\System32\config\systemprofile\AppData\**\*.toml",
                        r"C:\ProgramData\NeoDesk Headless\**\*.toml"):
            for path in globmod.glob(pattern, recursive=True):
                try:
                    texts.append(Path(path).read_text(encoding="utf-8", errors="replace"))
                except OSError:
                    pass
        text = "\n".join(texts)
    else:
        p = subprocess.run(["sudo", "sh", "-c", "cat /root/.config/*/*.toml"], capture_output=True, timeout=60)
        text = p.stdout.decode("utf-8", "replace")
    found = False
    for m in re.finditer(r"key_pair\s*=\s*\[\s*\[([0-9,\s]+)\]", text):
        raw = bytes(int(x) for x in m.group(1).replace("\n", " ").split(",") if x.strip())
        if len(raw) == 64:
            remember_secret(raw.hex())
            remember_secret(raw[:32].hex())
            found = True
    if not found:
        KEYS_MISSED.append("the device's signing key")
        sys.__stdout__.write("The device's signing key wasn't found in the service's config: the scan can't look for it.\n")


def remember_key(wz, agent_id):
    """Reads an agent's key from Wazuh into memory; it leaves the harness
    only as its fingerprint."""
    try:
        line = base64.b64decode(wz.call("GET", f"/agents/{agent_id}/key")["data"]["affected_items"][0]["key"]).decode()
        key = line.split()[3]
    except Exception:  # noqa: BLE001
        # A key the run created and can't scan for: nothing is published
        KEYS_MISSED.append(agent_id)
        return ""
    if key not in SECRETS:
        SECRETS.append(key)
    return key


def mask(text):
    for key in SECRETS:
        for form in secret_forms(key):
            try:
                text = text.replace(form.decode("ascii"), "[key]")
            except UnicodeDecodeError:
                pass
    return text


def holds_secret(data):
    return any(form in data for key in list(SECRETS) for form in secret_forms(key))


def key_fp(key):
    return hashlib.sha256(("neodesk-wazuh-agent-key-v1:" + key).encode()).hexdigest()


def server_rows(query, *args):
    """Reads the test server's database, read-only."""
    import sqlite3
    db = sqlite3.connect(f"file:{SRV / 'db.sqlite3'}?mode=ro", uri=True, timeout=30)
    try:
        return db.execute(query, args).fetchall()
    finally:
        db.close()


def publication_scan():
    """Everything the job publishes, and where the key could have leaked
    on the runner, scanned in memory for the keys of the run. The part's
    output is held until it passed. A key the run couldn't collect, an
    input the scan couldn't read or a find fails the run: the artifacts
    are deleted, the output withheld, and the diagnostic is a fixed
    sentence. The publication stamp is written only when all held."""
    if not (PART.endswith("-wazuh") or PART.endswith("-response")):
        return
    if PART.endswith("-response"):
        remember_device_key()
    problems = 0
    hits = []

    def scan(data, where=""):
        nonlocal problems
        if holds_secret(data):
            problems += 1
            hits.append(where)

    def scan_tree(root):
        nonlocal problems
        for path in Path(root).rglob("*"):
            try:
                if path.is_symlink() or not path.is_file():
                    continue
                scan(path.read_bytes(), str(path))
            except OSError:
                problems += 1
    scan_tree(OUT)
    scan_tree(SRV)
    if HELD is not None:
        scan(HELD.getvalue().encode("utf-8", "replace"), "the part's output")
    if WINDOWS:
        # The service's logs and folders on Windows
        for root in (r"C:\ProgramData\NeoDesk Headless", r"C:\Windows\ServiceProfiles", str(STATE_WIN.parent), str(AGENT_WIN / "logs")):
            if Path(root).exists():
                for path in Path(root).rglob("*"):
                    try:
                        if path.is_file() and not path.is_symlink() and path.suffix != ".toml":
                            scan(path.read_bytes(), str(path))
                    except OSError:
                        pass
        roots = []
    else:
        roots = ["/root/.local/share", "/var/log", "/var/lib/neodesk-audit", "/var/lib/neodesk-wazuh", "/var/ossec/logs", "/var/ossec/queue/diff"]
    present = [r for r in roots if sh(f"sudo test -e '{r}'")[0] == 0]
    import tarfile
    try:
        if not present:
            raise StopIteration
        tar = subprocess.run(["sudo", "tar", "-cf", "-", "--exclude=/var/log/journal", *present], capture_output=True, timeout=600)
        # 1: a log grew while it was read, its content is in the archive
        if tar.returncode not in (0, 1):
            problems += 1
        with tarfile.open(fileobj=io.BytesIO(tar.stdout)) as archive:
            for member in archive:
                if member.isfile():
                    handle = archive.extractfile(member)
                    if handle is None:
                        problems += 1
                    else:
                        scan(handle.read(), member.name)
    except StopIteration:
        pass
    except (tarfile.TarError, OSError, subprocess.SubprocessError):
        problems += 1
    for cmd in ([] if WINDOWS else [["sudo", "journalctl", "--no-pager", "-o", "cat"],
                ["sh", "-c", "set -e; for c in $(docker ps -aq); do docker logs \"$c\" 2>&1; done"]]):
        try:
            p = subprocess.run(cmd, capture_output=True, timeout=600)
            if p.returncode != 0:
                problems += 1
            scan(p.stdout, cmd[1] if cmd[0] == "sudo" else "docker logs")
        except (OSError, subprocess.SubprocessError):
            problems += 1
    passed = problems == 0 and not KEYS_MISSED and bool(SECRETS)
    if hits:
        # Where, never what
        sys.__stdout__.write("A secret of the run was found in: " + ", ".join(sorted(set(hits)))[:2000] + "\n")
    if not passed:
        for child in OUT.iterdir():
            shutil.rmtree(child) if child.is_dir() and not child.is_symlink() else child.unlink()
        RESULTS.write_text("", encoding="utf-8")
        (OUT / "secret-scan.txt").write_text("The artifacts were deleted: the key scan failed.\n", encoding="utf-8")
    what = "Wazuh agent key" if PART.endswith("-wazuh") else "device key, token and password"
    check(f"s: every {what} of the run was collected and found in nothing the job publishes, the server's folder, the logs, the journal "
          "or the containers' logs", passed)
    release_output(passed)
    if passed:
        # The workflow uploads out only with this mark: a job killed
        # before the scan, or one that failed it, publishes nothing
        (OUT / "secret-scan-done").write_text("scanned\n", encoding="utf-8")


def hand_agent(c, wz, device_id, conn, manager, name):
    """w: an agent someone installed by hand before NeoDesk: NeoDesk's
    install changes nothing and answers agent_not_managed, its registration
    leaves Wazuh again, and the device's report becomes a suggestion."""
    hand_name = "hand-" + device_id
    url = f"https://packages.wazuh.com/4.x/apt/pool/main/w/wazuh-agent/wazuh-agent_{WAZUH_VERSION}-1_amd64.deb"
    deb = WORK / "wazuh-agent-hand.deb"
    code, out = sh(f"curl -fsSL '{url}' -o '{deb}' && sudo env WAZUH_MANAGER='{manager}' WAZUH_AGENT_NAME='{hand_name}' apt-get install -y -qq '{deb}' "
                   "&& sudo systemctl daemon-reload && sudo systemctl enable --now wazuh-agent", 900)
    deb.unlink(missing_ok=True)
    if not check("w: an agent installed by hand runs", code == 0, out.strip()[-300:]):
        return
    listed = wait_for(lambda: (lambda a: a if a and a[0].get("status") == "active" else None)(wz.agents(f"name={hand_name}&select=id,status")), 240, 10) or []
    if not check("w: the manager lists the agent installed by hand", len(listed) == 1, listed):
        return
    hand_id = listed[0]["id"]
    remember_key(wz, hand_id)
    files = "sudo sha256sum /var/ossec/etc/ossec.conf /var/ossec/etc/client.keys; sudo stat -c '%U %G %a %Y' /var/ossec/etc/ossec.conf /var/ossec/etc/client.keys"
    before = sh(files)[1]
    final, started = wazuh_install(c, device_id, conn, manager, "w: NeoDesk's install over it", lambda s: remember_key(wz, s["agent_id"]))
    check("w: NeoDesk leaves an agent it didn't install alone", final.get("state") == "unmanaged" and final.get("code") == "agent_not_managed",
          f"{final.get('state')} {final.get('code')}")
    check("w: its configuration and keys are unchanged", sh(files)[1] == before)
    check("w: NeoDesk keeps no state for it", sh("sudo test -e /var/lib/neodesk-wazuh/managed.json")[0] != 0)
    gone = wait_for(lambda: wz.agents(f"name={name}&select=id") == [], 180, 10)
    check("w: the registration NeoDesk made for that install leaves Wazuh again", bool(gone), wz.agents(f"name={name}&select=id"))

    def suggested():
        c.json("POST", f"/api/integrations/wazuh/connections/{conn}/sync", {})
        _, answer = c.json("GET", f"/api/integrations/wazuh/connections/{conn}/suggestions")
        for s in (answer.get("data") or {}).get("suggestions") or []:
            if s.get("agent_id") == hand_id and s.get("device_id") == device_id:
                return s
        return None
    suggestion = wait_for(suggested, 180, 15) or {}
    check("w: the device's report of that agent is a suggestion for a person, not a link", "device_report" in (suggestion.get("reasons") or []),
          f"{suggestion.get('score')} {suggestion.get('reasons')}")
    _, view = c.json("GET", f"/api/integrations/wazuh/connections/{conn}/agents/{hand_id}")
    check("w: the agent installed by hand is linked to no device", not (view.get("data") or {}).get("device_id"), (view.get("data") or {}).get("link_kind"))
    code, out = sh("sudo systemctl disable --now wazuh-agent; sudo apt-get purge -y -qq wazuh-agent && sudo rm -rf /var/ossec", 600)
    wz.call("DELETE", f"/agents?agents_list={hand_id}&status=all&older_than=0s")
    check("w: the agent installed by hand is removed again", code == 0 and sh("dpkg -s wazuh-agent")[0] != 0, out.strip()[-200:])


def cancelled_install(c, wz, device_id, conn, manager, name):
    """w: an install cancelled before the device fetched it leaves no key
    on the server, no command for the device and no agent in Wazuh."""
    sh("sudo systemctl stop neodesk", 120)
    try:
        _, started = wazuh_install(c, device_id, conn, manager, "w: an install cancelled before the device runs it", lambda s: remember_key(wz, s["agent_id"]), wait=False)
        task_id = started.get("task_id")
        if not task_id:
            return
        status, _ = c.json("POST", f"/api/panel/fleet/tasks/{task_id}/cancel", {})
        state = wazuh_state(c, device_id, conn)
        check("w: the install is cancelled", status == 200 and state.get("state") == "failed" and state.get("code") == "cancelled",
              f"HTTP {status} {state.get('state')} {state.get('code')}")
        keys = server_rows("SELECT COUNT(*) FROM wazuh_enrolments WHERE device_id = ?", device_id)[0][0]
        commands = server_rows("SELECT COUNT(*) FROM device_telemetry_commands WHERE device_id = ? AND status IN ('pending', 'running')", device_id)[0][0]
        check("w: no key is left on the server and no command waits for the device", keys == 0 and commands == 0, f"{keys} keys, {commands} commands")
        gone = wait_for(lambda: wz.agents(f"name={name}&select=id") == [], 180, 10)
        check("w: the cancelled install's agent leaves Wazuh", bool(gone), wz.agents(f"name={name}&select=id"))
    finally:
        sh("sudo systemctl start neodesk", 120)
    time.sleep(60)
    check("w: the device never ran the cancelled install", sh("dpkg -s wazuh-agent")[0] != 0 and not Path("/var/ossec").exists())


LINUX_AUDIT_LISTS = "/var/ossec/etc/lists"


def wazuh_manager_sh(script, timeout=120):
    """A shell command on the manager, as the manager's admin would run it:
    in its container, or under WSL1 on Windows."""
    if WINDOWS:
        return wsl(script, timeout)
    name = os.environ.get("WZ_PREFIX", "wz-conn") + "-manager"
    return sh(f"docker exec {name} sh -c {shlex.quote(script)}", timeout)


def pack_install(c, conn, label):
    """Starts the pack's install through the console and waits for its end:
    the pack's status then, or {}."""
    status, answer = c.json("POST", f"/api/integrations/wazuh/connections/{conn}/pack/install", {})
    run_id = (answer.get("data") or {}).get("id")
    if not check(f"{label}: the console starts the pack's install", status == 202 and run_id, f"HTTP {status} {answer.get('code') or ''}"):
        return {}

    def ended():
        _, st = c.json("GET", f"/api/integrations/wazuh/connections/{conn}/pack")
        st = st.get("data") or {}
        run = st.get("run") or {}
        return st if run.get("id") == run_id and run.get("state") == "done" else None
    st = wait_for(ended, 900, 10) or {}
    run = st.get("run") or {}
    info(f"{label}: the run", f"{run.get('result')} {run.get('error') or ''} needs_setup={run.get('needs_setup')} left_out={run.get('left_out')}")
    return st


def alerts_size():
    out = wazuh_manager_sh("stat -c %s /var/ossec/logs/alerts/alerts.json")[1].strip()
    return int(out) if out.isdigit() else 0


def alerts_since(pos, agent_id, rule_id, seconds=120):
    """The first alert of the rule on the agent after byte pos of the
    manager's alerts.json, or None."""
    def found():
        for line in wazuh_manager_sh(f"tail -c +{pos + 1} /var/ossec/logs/alerts/alerts.json", 60)[1].splitlines():
            try:
                a = json.loads(line)
            except ValueError:
                continue
            if (a.get("agent") or {}).get("id") == agent_id and (a.get("rule") or {}).get("id") == str(rule_id):
                return a
        return None
    return wait_for(found, seconds, 5)


def audit_lines_linux():
    lines = []
    for line in sh(f"sudo cat {LINUX_AUDIT} 2>/dev/null")[1].splitlines():
        try:
            lines.append(json.loads(line))
        except ValueError:
            lines.append(None)
    return lines


def audit_switch(lines):
    """The audit_changed lines of lines, as (old, new)."""
    return [((l["neodesk"].get("change") or {}).get("old"), (l["neodesk"].get("change") or {}).get("new"))
            for l in lines if audit_type(l) == "client.audit_changed"]


def headless_session(device_id, password, label, mark):
    """A session to Headless with the Viewer in a browser; the audit lines
    it wrote after line mark."""
    report = viewer_session(device_id, password, label)
    info(f"{label}: the Viewer", {k: report.get(k) for k in ("connected", "notes") if k in report})
    wait_for(lambda: [l for l in audit_lines_linux()[mark:] if audit_type(l) == "client.session.started"], 60, 3)
    new = audit_lines_linux()[mark:]
    info(f"{label}: the audit lines after it", [audit_type(l) for l in new])
    return new


def refused_line(new, pos, agent_id, base, what):
    """When Headless refused a session: the refusal's reason and route, and
    the device's refusal rule on its own agent, from the audit file. True
    when it was refused."""
    refused = [l for l in new if audit_type(l) == "client.session.refused"]
    if not refused:
        return False
    neo = refused[0]["neodesk"]
    session = neo.get("session") or {}
    info(f"w: {what} was refused", {"reason": neo["event"].get("reason"), "route": session.get("route"),
                                    "rendezvous_server": session.get("rendezvous_server"), "kind": session.get("kind")})
    alert = alerts_since(pos, agent_id, base + 96)
    check(f"w: the manager raises rule {base + 96} for {what}'s refusal on the device's own agent {agent_id}, from the audit file",
          bool(alert) and (alert.get("decoder") or {}).get("name") == "neodesk-device" and alert.get("location", "").endswith(LINUX_AUDIT),
          f"{(alert.get('decoder') or {}).get('name')} {alert.get('location')}" if alert else f"no alert of {base + 96} on {agent_id}")
    return True


def session_started(started, refused, what):
    """A started session in the file; a session Headless refused on this
    runner (it refuses the Viewer's sessions there, reason "other") is
    reported, and the rules of a started session stay unchecked."""
    if not started and refused:
        info(f"w: Headless refused {what}, so the rules of a started session aren't checked with the app here",
             "contrib/wazuh/agent-check.sh in neodeskapp/neodesk checks them with a real agent and the app's line")
        return False
    return check(f"w: {what}'s start is in the device audit file", bool(started))


def wazuh_audit_file(c, wz, device_id, conn, agent_id):
    """w: the device audit file switched on through the Wazuh connection
    (neodeskapp/neodesk#988, #990, #994 and the switch on top): the pack
    installed through the console, its lists declared, the connection's
    switch writing the file on the device whose agent NeoDesk installed,
    the agent reading it, a session raising the session rule on that
    agent, and with neodesk-servers kept, a session through an ID server
    that isn't in it raising the unknown-server rule."""
    _, view = c.json("GET", f"/api/integrations/wazuh/connections/{conn}")
    if "audit_file" not in (view.get("data") or {}):
        info("w: the server under test has no audit file switch on the Wazuh connection; not checked")
        return
    if sh(f"sudo test -e {LINUX_AUDIT}")[0] != 0:
        check("w: the Headless build has the device audit file", not REQUIRE_DEVICE_AUDIT)
        return

    # The pack, through the console. The first install names the lists the
    # manager doesn't declare; the admin declares them and installs again.
    st = pack_install(c, conn, "w: the pack's first install")
    run = st.get("run") or {}
    missing = (st.get("installed") or {}).get("missing_lists") or []
    check("w: the pack installs, waiting only for its lists", run.get("result") in ("installed", "partial") and not run.get("needs_setup"),
          f"{run.get('result')} missing {missing}")
    if missing:
        script = ["set -e", "conf=/var/ossec/etc/ossec.conf"]
        for n in missing:
            script.append(f"[ -e {LINUX_AUDIT_LISTS}/{n} ] || install -o wazuh -g wazuh -m 0660 /dev/null {LINUX_AUDIT_LISTS}/{n}")
            script.append(f"grep -qF '<list>etc/lists/{n}</list>' $conf || "
                          f"sed -i 's|<rule_dir>etc/rules</rule_dir>|<rule_dir>etc/rules</rule_dir>\\n    <list>etc/lists/{n}</list>|' $conf")
        script.append("/var/ossec/bin/wazuh-control restart >/dev/null 2>&1")
        code, out = wazuh_manager_sh("\n".join(script), 600)
        check("w: the admin declares the pack's lists and restarts the manager", code == 0, out.strip()[-300:])
        wz.token = ""
        wait_for(lambda: wz.call("GET", "/manager/status"), 300, 10)
        st = pack_install(c, conn, "w: the pack's second install")
        run = st.get("run") or {}
    installed = st.get("installed") or {}
    if not check("w: the whole pack is on the manager", run.get("result") in ("installed", "unchanged") and not installed.get("partial")
                 and not installed.get("missing_lists") and not run.get("left_out"),
                 f"{run.get('result')} partial {installed.get('partial')} left out {run.get('left_out')}"):
        return
    base = int(st.get("base_rule_id") or installed.get("base_rule_id") or 0)
    connected = wait_for(lambda: wazuh_state(c, device_id, conn).get("state") == "connected", 300, 10)
    check("w: the agent is connected again after the manager's restart", bool(connected), wazuh_state(c, device_id, conn).get("state"))

    # The device's own switch off: what is on from here comes from the server
    info("w: neodesk --option nd-audit-file N", sh("sudo neodesk --option nd-audit-file N")[1].strip()[-200:])
    wait_for(lambda: audit_switch(audit_lines_linux())[-1:] == [("on", "off")], 60, 3)
    mark = len(audit_lines_linux())
    time.sleep(60)
    check("w: with the device's own switch off and the connection's off, the file takes no line", len(audit_lines_linux()) == mark,
          [audit_type(l) for l in audit_lines_linux()[mark:]])

    status, answer = c.json("PATCH", f"/api/integrations/wazuh/connections/{conn}", {"audit_file": True})
    check("w: the connection's switch \"write the device audit file\" goes on", status == 200 and (answer.get("data") or {}).get("audit_file") is True,
          f"HTTP {status}")
    on = wait_for(lambda: ("off", "on") in audit_switch(audit_lines_linux()[mark:]), 300, 5)
    check("w: Headless, whose agent NeoDesk installed, switches the file on from the server", bool(on), audit_switch(audit_lines_linux()[mark:]))
    local = sh("sudo neodesk --option nd-audit-file")[1].strip().splitlines()
    info("w: the device's own setting stays", local[-1:] if local else "")

    # A session: the session rule on the device's own agent
    password = "Wz-" + base64.urlsafe_b64encode(os.urandom(12)).decode().rstrip("=")
    pw = WORK / "headless-password"
    pw.write_text(password, encoding="utf-8")
    pw.chmod(0o600)
    code, _ = sh(f"sudo sh -c 'neodesk --password \"$(cat {shlex.quote(str(pw))})\"' >/dev/null 2>&1", 60)
    info("w: Headless has a permanent password", f"exit {code}")
    # Sessions with the permanent password, as the unattended access docs set them
    for option, value in (("approve-mode", "password"), ("verification-method", "use-permanent-password")):
        info(f"w: neodesk --option {option} {value}", sh(f"sudo neodesk --option {option} {value}")[1].strip()[-200:])
    pos, mark = alerts_size(), len(audit_lines_linux())
    new = headless_session(device_id, password, "wazuh-session-1", mark)
    started = [l for l in new if audit_type(l) == "client.session.started"]
    refused = refused_line(new, pos, agent_id, base, "the first session")
    info("w: the audit lines of the first session", [audit_type(l) for l in new])
    if session_started(started, refused, "the first session"):
        session = started[0]["neodesk"].get("session") or {}
        info("w: the session's line", {k: session.get(k) for k in ("route", "rendezvous_server", "relay_server", "kind", "auth")})
        # A direct session raises the direct-session child of the session rule
        rule = base + (916 if session.get("route") == "direct" else 94)
        alert = alerts_since(pos, agent_id, rule)
        check(f"w: the manager raises rule {rule} on the device's own agent {agent_id} ({session.get('route')})", bool(alert),
              (alert or {}).get("decoder", {}).get("name") if alert else f"no alert of {rule} on {agent_id}")
        if alert:
            check("w: it came through the device decoder from the audit file",
                  (alert.get("decoder") or {}).get("name") == "neodesk-device" and alert.get("location", "").endswith(LINUX_AUDIT),
                  f"{(alert.get('decoder') or {}).get('name')} {alert.get('location')}")
    check("w: no audit line holds the password", password not in sh(f"sudo cat {LINUX_AUDIT}")[1])

    # neodesk-servers kept with another ID server: the next session came
    # through one that isn't in it
    code, out = wazuh_manager_sh(f"printf 'neodesk:maintained\\ndesk.example.com:server\\n' > {LINUX_AUDIT_LISTS}/neodesk-servers && "
                                 f"rm -f {LINUX_AUDIT_LISTS}/neodesk-servers.cdb")
    reloaded = False
    try:
        reloaded = code == 0 and wz.call("PUT", "/manager/analysisd/reload").get("error") == 0
    except Exception as e:  # noqa: BLE001
        info("w: analysisd reload", str(e)[:200])
    if check("w: the admin keeps neodesk-servers with another ID server and analysisd reloads", reloaded, out.strip()[-200:]):
        time.sleep(15)
        pos, mark = alerts_size(), len(audit_lines_linux())
        new = headless_session(device_id, password, "wazuh-session-2", mark)
        started = [l for l in new if audit_type(l) == "client.session.started"]
        refused = refused_line(new, pos, agent_id, base, "the second session")
        info("w: the audit lines of the second session", [audit_type(l) for l in new])
        if session_started(started, refused, "the second session"):
            route = (started[0]["neodesk"].get("session") or {}).get("route")
            rule = base + (917 if route == "direct" else 908)
            alert = alerts_since(pos, agent_id, rule)
            check(f"w: the manager raises rule {rule} for a session through an ID server not in neodesk-servers ({route})", bool(alert),
                  json.dumps((alert or {}).get("data", {}).get("neodesk_hosts")) if alert else f"no alert of {rule} on {agent_id}")

    # The connection's switch off again: the device goes back to its own
    mark = len(audit_lines_linux())
    status, _ = c.json("PATCH", f"/api/integrations/wazuh/connections/{conn}", {"audit_file": False})
    off = wait_for(lambda: ("on", "off") in audit_switch(audit_lines_linux()[mark:]), 300, 5)
    check("w: with the connection's switch off, Headless goes back to its own setting and stops the file", status == 200 and bool(off),
          audit_switch(audit_lines_linux()[mark:]))


def agent_action(c, device_id, conn, action, label, busy=("installing",)):
    """Asks the console for remove or manage and waits until the job
    ended: the state the console answered first and the final one."""
    status, answer = 0, {}

    def asked():
        nonlocal status, answer
        status, answer = c.json("POST", f"/api/devices/{device_id}/wazuh/agent/{action}", {"connection_id": conn})
        # The client lists wazuh_agent_v2 in its next verified heartbeat
        return not ((status == 409 and answer.get("code") == "client_too_old") or status == 502)
    wait_for(asked, 240, 10)
    started = (answer.get("data") or {}).get("agent_state") or {}
    check(f"{label}: the console takes it", status == 200 and started.get("state") in busy,
          f"HTTP {status} {answer.get('code')} {started.get('state')}")
    if status != 200:
        return started, {}
    final = wait_for(lambda: (lambda s: s if s.get("state") not in busy + (None,) else None)(wazuh_state(c, device_id, conn)), 900, 10) or {}
    info(f"{label}: the job ended", f"{final.get('state')} {final.get('code')} {final.get('message')}")
    return started, final


AGENT_WIN = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "ossec-agent"
STATE_WIN = PF / "NeoDesk Wazuh" / "managed.json"


def win_product_codes():
    return ps("@(Get-ItemProperty 'HKLM:\\SOFTWARE\\WOW6432Node\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\*' -ErrorAction SilentlyContinue "
              "| Where-Object DisplayName -eq 'Wazuh Agent' | ForEach-Object { $_.PSChildName }) -join ','")


def agent_gone_from_device():
    """Nothing of the agent on the device: package, folder, unit, NeoDesk's state."""
    left = []
    if WINDOWS:
        if win_product_codes():
            left.append("product")
        if AGENT_WIN.exists():
            left.append(str(AGENT_WIN))
        if service("WazuhSvc") not in ("", "Missing", None):
            left.append("service " + str(service("WazuhSvc")))
        if STATE_WIN.exists():
            left.append("managed.json")
        return left
    if sh("dpkg -s wazuh-agent")[0] == 0:
        left.append("package " + sh("dpkg-query -W -f='${db:Status-Status}' wazuh-agent")[1].strip())
    if sh("sudo test -e /var/ossec")[0] == 0:
        left.append("/var/ossec")
    if sh("systemctl cat wazuh-agent")[0] == 0:
        left.append("unit")
    if sh("sudo test -e /var/lib/neodesk-wazuh/managed.json")[0] == 0:
        left.append("managed.json")
    return left


def remove_through_neodesk(c, wz, device_id, conn, agent_id, label):
    """w: the remove job uninstalls the agent NeoDesk manages, then NeoDesk
    deletes it in Wazuh."""
    keep_agent_log(label)
    started, final = agent_action(c, device_id, conn, "remove", label, busy=("removing",))
    if not final:
        return
    check(f"{label}: the device answers that the agent is gone", final.get("state") == "removed", f"{final.get('state')} {final.get('code')} {final.get('message')}")
    left = agent_gone_from_device()
    check(f"{label}: nothing of the agent is left on the device", left == [], left)
    output = fleet_output(c, started.get("task_id"))
    check(f"{label}: the task's output says what it removed", "was removed" in output, output[-300:])
    gone = wait_for(lambda: wz.agents(f"agents_list={agent_id}&select=id") == [], 300, 10)
    check(f"{label}: NeoDesk deletes the agent in Wazuh after the device's answer", bool(gone), wz.agents(f"agents_list={agent_id}&select=id"))


def agent_package_url(version):
    if WINDOWS:
        return f"https://packages.wazuh.com/4.x/windows/wazuh-agent-{version}-1.msi"
    return f"https://packages.wazuh.com/4.x/apt/pool/main/w/wazuh-agent/wazuh-agent_{version}-1_amd64.deb"


def previous_patch():
    """The newest agent package before WAZUH_VERSION that Wazuh serves."""
    major, minor, patch = (int(x) for x in WAZUH_VERSION.split("."))
    for p in range(patch - 1, -1, -1):
        version = f"{major}.{minor}.{p}"
        url = agent_package_url(version)
        try:
            with urllib.request.urlopen(urllib.request.Request(url, method="HEAD"), timeout=60) as resp:
                if resp.status == 200:
                    return version, url
        except Exception:  # noqa: BLE001
            continue
    return None, None


def agent_file(name):
    """A file of the agent's configuration folder, read as root."""
    if WINDOWS:
        try:
            return (AGENT_WIN / name).read_bytes()
        except OSError:
            return b""
    p = subprocess.run(["sudo", "cat", f"/var/ossec/etc/{name}"], capture_output=True, timeout=60)
    return p.stdout


def keys_sha():
    return hashlib.sha256(agent_file("client.keys")).hexdigest()


def block_of():
    conf = agent_file("ossec.conf").decode("utf-8", "replace")
    start, end = conf.find("<!-- NeoDesk begin"), conf.find("<!-- NeoDesk end -->")
    return conf, (conf[start:end] if 0 <= start < end else "")


def managed_state():
    try:
        if WINDOWS:
            return json.loads(STATE_WIN.read_text(encoding="utf-8"))
        return json.loads(sh("sudo cat /var/lib/neodesk-wazuh/managed.json")[1])
    except (ValueError, OSError):
        return {}


def agent_version_on_device():
    if WINDOWS:
        try:
            return json.loads((AGENT_WIN / "VERSION.json").read_text(encoding="utf-8")).get("version", "").lstrip("v")
        except (ValueError, OSError):
            return ""
    return sh("dpkg-query -W -f='${Version}' wazuh-agent")[1].strip().split("-")[0]


def restart_neodesk():
    if WINDOWS:
        ps("Restart-Service -Name 'NeoDesk Headless' -Force", 180)
    else:
        sh("sudo systemctl restart neodesk", 120)


def install_agent_by_hand(url, manager, name):
    """The agent of url installed as a person would, enrolled with the
    manager's authd, its service started."""
    if WINDOWS:
        msi = WORK / "wazuh-agent-hand.msi"
        urllib.request.urlretrieve(url, msi)
        # Over UDP: the job names the manager over TCP, so NeoDesk's record
        # must come from the agent's own configuration
        code, out = run(["msiexec.exe", "/i", str(msi), "/qn", "/norestart", f"WAZUH_MANAGER={manager}", f"WAZUH_AGENT_NAME={name}",
                         "WAZUH_PROTOCOL=udp"], 900)
        msi.unlink(missing_ok=True)
        # This harness's own agent logs its connection and SCA in debug:
        # "Sending summary event for file", "Connection is down, discarding
        # message"
        try:
            with open(AGENT_WIN / "local_internal_options.conf", "a", encoding="ascii", newline="\r\n") as f:
                f.write("\nwazuh_modules.debug=1\nwindows.debug=1\n")
        except OSError as err:
            info("w: debug logging for the agent installed by hand", repr(err))
        out2 = ps("Start-Service -Name WazuhSvc; (Get-Service -Name WazuhSvc).Status", 120)
        return (0 if code in (0, 3010) and "Running" in out2 else code or 1), out + out2
    deb = WORK / "wazuh-agent-adopt.deb"
    # This harness's own agent logs its connection and SCA in debug before
    # it starts: "Sending summary event for file", "Connection is down,
    # discarding message"
    code, out = sh(f"curl -fsSL '{url}' -o '{deb}' && sudo env WAZUH_MANAGER='{manager}' WAZUH_AGENT_NAME='{name}' apt-get install -y -qq '{deb}' "
                   "&& printf '\\nwazuh_modules.debug=1\\nagent.debug=1\\n' | sudo tee -a /var/ossec/etc/local_internal_options.conf >/dev/null "
                   "&& sudo systemctl daemon-reload && sudo systemctl enable --now wazuh-agent && sudo systemctl restart wazuh-agent", 900)
    deb.unlink(missing_ok=True)
    return code, out


def manage_hand_agent(c, wz, env, device_id, conn, manager):
    """w: an agent someone installed by hand, one patch behind the manager,
    linked to the device by a person and then managed by NeoDesk: its block
    goes in without a server, its key and registration stay, NeoDesk's state
    and the adoption name the fingerprint of its own key. Then the upgrade
    job installs the manager's version over it (Wazuh's own upgrade can't
    fetch its package here), keeping key and block, and the remove job
    takes it off the device and out of Wazuh."""
    version, url = previous_patch()
    if not check("w: Wazuh serves an agent one patch behind the manager", bool(version), WAZUH_VERSION):
        return
    hand_name = "adopt-" + device_id
    code, out = install_agent_by_hand(url, manager, hand_name)
    if not check(f"w: an agent {version} installed by hand runs", code == 0, out.strip()[-300:]):
        return
    harness_sca_interval("w: the agent installed by hand")
    listed = wait_for(lambda: (lambda a: a if a and a[0].get("status") == "active" else None)(wz.agents(f"name={hand_name}&select=id,status")), 240, 10) or []
    if not check("w: the manager lists the agent installed by hand", len(listed) == 1, listed):
        return
    hand_id = listed[0]["id"]
    key = remember_key(wz, hand_id)
    if WINDOWS:
        # NeoDesk's install over an agent someone else installed changes
        # nothing on the device (linux-wazuh checks this in hand_agent);
        # before the device reports the agent, or the server refuses it
        # itself
        before = agent_files_now()
        final, _ = wazuh_install(c, device_id, conn, manager, "w: NeoDesk's install over the agent installed by hand",
                                 lambda s: remember_key(wz, s["agent_id"]))
        check("w: NeoDesk's install leaves an agent it didn't install alone", final.get("state") == "unmanaged" and final.get("code") == "agent_not_managed",
              f"{final.get('state')} {final.get('code')}")
        check("w: its configuration and key are unchanged", agent_files_now() == before)
    # The device reports the agent with its next hourly inventory, which a
    # start of the service sends at once
    restart_neodesk()

    def reported():
        rows = server_rows("SELECT CAST(payload AS TEXT) FROM device_telemetry_snapshots WHERE device_id = ? AND kind = 'wazuh_agent'", device_id)
        return rows and json.loads(rows[0][0]).get("agent_id") == hand_id
    check("w: the device reports the agent installed by hand", bool(wait_for(reported, 300, 10)))
    c.json("POST", f"/api/integrations/wazuh/connections/{conn}/sync", {})
    status, linked = c.json("PUT", f"/api/integrations/wazuh/connections/{conn}/agents/{hand_id}/link", {"device_id": device_id})
    check("w: a person links the agent to the device", status == 200 and (linked.get("data") or {}).get("device_id") == device_id,
          f"HTTP {status} {linked.get('code')}")
    keys_before = keys_sha()
    conf_before, _ = block_of()
    mark = len(agent_log())
    started, final = agent_action(c, device_id, conn, "manage", "w: NeoDesk manages the agent installed by hand")
    if not final:
        return
    check("w: the manage job ends with the agent connected", final.get("state") in ("installed", "connected"), f"{final.get('state')} {final.get('code')} {final.get('message')}")
    conf, block = block_of()
    check("w: its configuration keeps everything before NeoDesk's block", conf.startswith(conf_before.rstrip("\n")), "")
    check("w: NeoDesk's block holds labels, enrolment off and the device audit file, and no server",
          block and "<server>" not in block and f'<label key="neodesk.device_id">{device_id}</label>' in block and "<enabled>no</enabled>" in block, block[:600])
    check("w: client.keys is not written", keys_sha() == keys_before)
    managed = managed_state()
    check("w: NeoDesk's state names the agent and the fingerprint of its own key",
          managed.get("connection") == conn and managed.get("agent_id") == hand_id and bool(key) and managed.get("key_fp") == key_fp(key), sorted(managed))
    # The managers the agent really uses, which an isolation keeps open:
    # from its own configuration, not the job's
    own = [{"address": manager, "port": 1514, "protocol": "udp" if WINDOWS else "tcp"}]
    check("w: NeoDesk's state names the manager the agent really uses, with its protocol", managed.get("servers") == own,
          f"{managed.get('servers')} job: {manager}:1514/tcp")
    rows = server_rows("SELECT CAST(payload AS TEXT) FROM device_telemetry_snapshots WHERE device_id = ? AND kind = 'wazuh_agent'", device_id)
    stored = json.loads(rows[0][0]) if rows else {}
    check("w: the device's report names them too", stored.get("servers") == own, stored.get("servers"))
    if WINDOWS:
        for name in ("client.keys", "ossec.conf"):
            check(f"w: after manage {name} is for SYSTEM and Administrators only, nothing inherited", win_private(AGENT_WIN / name), win_acl(AGENT_WIN / name))
    policy = managed.get("policy") or ""
    if policy:
        # The server sends a configuration-check policy: in place and scanned
        neodesk_policy_part(policy, mark, "w: the managed agent's policy")
        wazuh_lists_policy(wz, hand_id, policy, "w: the managed agent's policy", mark)
    elif POLICY_LIVE:
        check("w: manage placed NeoDesk's policy", False, managed.get("policy"))
    else:
        info("w: the policy file", "skipped: the server under test sends no sca_policy")
    rows = server_rows("SELECT key_fp FROM wazuh_adoptions WHERE connection_id = ? AND agent_id = ?", conn, hand_id)
    check("w: NeoDesk records the adoption with the key's fingerprint", bool(rows) and bool(key) and rows[0][0] == key_fp(key), len(rows))
    # A second manage changes nothing on the device: the server refuses it
    # (NeoDesk manages the agent already)
    before = agent_files_now()
    status, answer = c.json("POST", f"/api/devices/{device_id}/wazuh/agent/manage", {"connection_id": conn})
    check("w: a second manage is refused, NeoDesk manages the agent already", status == 409 and answer.get("code") == "managed_already",
          f"HTTP {status} {answer.get('code')}")
    time.sleep(30)
    check("w: a second manage changes nothing on the device", agent_files_now() == before)

    upgrade_job(c, wz, env, device_id, conn, hand_id, key, version)
    remove_through_neodesk(c, wz, device_id, conn, hand_id, "w: the managed agent removed")


def rollout_manage_with_new_policy(c, wz, conn, hand_id):
    """w: the rollout sends an adopted agent manage when its policy
    differs: the device's next report names the old policy, the rollout
    sends manage with the new one, which replaces the file and the
    block's line (Linux: the minimum version changes the policy's text
    there only)."""
    old = managed_state().get("policy") or ""
    check("w: the policy's minimum version changes again", policy_switch(c, conn, True, "1.6.2") == 200)
    mark = len(agent_log())
    # A report newer than the device's last job
    restart_neodesk()

    def replaced():
        import sqlite3
        db = sqlite3.connect(str(SRV / "db.sqlite3"), timeout=30)
        try:
            db.execute("UPDATE wazuh_rollouts SET last_run_ms = 0 WHERE connection_id = ?", (conn,))
            db.commit()
        finally:
            db.close()
        now = managed_state().get("policy") or ""
        return now if now and now != old else None
    new = wait_for(replaced, 900, 60) or ""
    jobs = server_rows("SELECT action, state FROM wazuh_agent_jobs WHERE connection_id = ? AND agent_id = ?", conn, hand_id)
    _, block = block_of()
    check("w: the rollout's manage put the new policy in place and took the old one away",
          bool(new) and policy_file(new)[0] and not policy_file(old)[0] and policy_path_in_block(new) in block and old not in block,
          f"{old} -> {new} {jobs}")
    check("w: it was a manage job", any(j[0] == "manage" for j in jobs), jobs)
    if new:
        neodesk_policy_part(new, mark, "w: the rollout's policy")
        wazuh_lists_policy(wz, hand_id, new, "w: the rollout's policy", mark)


def upgrade_job(c, wz, env, device_id, conn, hand_id, key, version):
    """w: the upgrade job over an agent NeoDesk took over. Wazuh's own
    upgrade comes first and is made to fail (the manager can't reach the
    package host); after its second failure the rollout sends the device
    the upgrade job."""
    if WINDOWS:
        code, out = wsl("echo '127.0.0.1 packages.wazuh.com' >> /etc/hosts")
    else:
        container = env.get("WAZUH_MANAGER_CONTAINER", "")
        code, out = sh(f"docker exec '{container}' sh -c 'echo \"127.0.0.1 packages.wazuh.com\" >> /etc/hosts'")
    if not check("w: the manager can't fetch upgrade packages", code == 0, out.strip()[-200:]):
        return
    keys_before = keys_sha()
    _, block_before = block_of()
    status, answer = c.json("PATCH", f"/api/integrations/wazuh/connections/{conn}/rollout",
                            {"enabled": True, "scope": "all", "version": WAZUH_VERSION})
    if not check("w: a rollout of the manager's version runs", status == 200, f"HTTP {status} {answer.get('code')} {answer.get('error')}"):
        return
    try:
        def upgraded():
            # A test shortcut: the rollout runs every 15 minutes; the run
            # is made due again each round instead of waiting
            import sqlite3
            db = sqlite3.connect(str(SRV / "db.sqlite3"), timeout=30)
            try:
                db.execute("UPDATE wazuh_rollouts SET last_run_ms = 0 WHERE connection_id = ?", (conn,))
                db.commit()
            finally:
                db.close()
            return agent_version_on_device() == WAZUH_VERSION
        done = wait_for(upgraded, 900, 75)
        check(f"w: the upgrade job installs {WAZUH_VERSION} over the agent {version}", bool(done), agent_version_on_device())
        rows = server_rows("SELECT state, code, tries FROM wazuh_upgrades WHERE connection_id = ? AND agent_id = ?", conn, hand_id)
        check("w: Wazuh's own upgrade failed", bool(rows) and rows[0][0] == "failed", rows)
        def upgrade_ended():
            jobs = server_rows("SELECT action, state, task_id FROM wazuh_agent_jobs WHERE connection_id = ? AND agent_id = ?", conn, hand_id)
            ended = [j for j in jobs if j[0] == "upgrade" and j[1] not in ("installing", "reserved", "registered")]
            return ended or None
        jobs = wait_for(upgrade_ended, 300, 10) or server_rows("SELECT action, state, task_id FROM wazuh_agent_jobs WHERE connection_id = ? AND agent_id = ?", conn, hand_id)
        task = next((j for j in jobs if j[0] == "upgrade"), None)
        output = fleet_output(c, task[2]) if task else ""
        check("w: NeoDesk's upgrade job did the upgrade", bool(task) and task[1] in ("installed", "connected") and "was upgraded" in output,
              f"{jobs} {output[-200:]}")
        if not done:
            return
        check("w: the upgrade keeps the agent's key", keys_sha() == keys_before)
        _, block_after = block_of()
        check("w: the upgrade keeps NeoDesk's block", block_after == block_before and bool(block_after))
        managed = managed_state()
        check("w: NeoDesk's state still names the agent", managed.get("agent_id") == hand_id and managed.get("key_fp") == key_fp(key))
        active = wait_for(lambda: (lambda a: a if a and a[0].get("status") == "active" and a[0].get("version", "").endswith(WAZUH_VERSION) else None)(
            wz.agents(f"agents_list={hand_id}&select=id,status,version")), 300, 10) or []
        check("w: Wazuh lists the same agent active on the new version", len(active) == 1, wz.agents(f"agents_list={hand_id}&select=id,status,version"))
        if WINDOWS:
            for name in ("client.keys", "ossec.conf"):
                check(f"w: after the upgrade {name} is for SYSTEM and Administrators only, nothing inherited", win_private(AGENT_WIN / name), win_acl(AGENT_WIN / name))
        if POLICY_LIVE and not WINDOWS:
            rollout_manage_with_new_policy(c, wz, conn, hand_id)
    finally:
        c.json("PATCH", f"/api/integrations/wazuh/connections/{conn}/rollout", {"enabled": False})


def wsl_path(path):
    """A Windows path as WSL sees it: drives are mounted at /mnt/<letter>."""
    p = str(Path(path).resolve())
    return "/mnt/" + p[0].lower() + p[2:].replace("\\", "/")


def wsl(script, timeout=300):
    """A shell script as root in the runner's WSL1 Ubuntu (the default
    distribution setup-wsl made), from a file."""
    path = WORK / f"wsl-{uuid.uuid4().hex}.sh"
    path.write_text("set -euo pipefail\n" + script + "\n", encoding="utf-8", newline="\n")
    try:
        # wsl.exe's own messages in UTF-8, not UTF-16
        return run(["wsl.exe", "-u", "root", "--", "bash", wsl_path(path)], timeout, env={**os.environ, "WSL_UTF8": "1"})
    finally:
        path.unlink(missing_ok=True)


def wsl_wazuh_up(address):
    """A Wazuh manager under WSL1 on this Windows runner: GitHub's Windows
    runners run no Linux containers and have no nested virtualization, and
    WSL1 shares the runner's network, so the agent and NeoDesk reach the
    manager at the runner's own address. Its API gets a certificate for
    that address from a CA made in this run; its admin login is the
    package's own, on a manager only this runner reaches."""
    folder = WORK / "wazuh-wsl"
    folder.mkdir(parents=True, exist_ok=True)
    out_dir = wsl_path(folder)
    code, out = wsl(f"""
cd /tmp
curl -fsSL -o m.deb 'https://packages.wazuh.com/4.x/apt/pool/main/w/wazuh-manager/wazuh-manager_{WAZUH_VERSION}-1_amd64.deb'
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq ./m.deb >/dev/null
d=/var/ossec/api/configuration/ssl
mkdir -p "$d"
openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj /CN=e2e-wazuh-ca -keyout /tmp/ca.key -out /tmp/ca.pem \
  -addext basicConstraints=critical,CA:TRUE -addext keyUsage=critical,keyCertSign,cRLSign 2>/dev/null
openssl req -newkey rsa:2048 -nodes -subj /CN=wazuh.manager -keyout "$d/server.key" -out /tmp/s.csr 2>/dev/null
printf 'subjectAltName=IP:{address},IP:127.0.0.1\nextendedKeyUsage=serverAuth\n' > /tmp/ext
openssl x509 -req -in /tmp/s.csr -CA /tmp/ca.pem -CAkey /tmp/ca.key -CAcreateserial -days 2 -out "$d/server.crt" -extfile /tmp/ext 2>/dev/null
rm -f /tmp/ca.key
chown wazuh:wazuh "$d/server.key" "$d/server.crt"; chmod 0400 "$d/server.key"
cp /tmp/ca.pem '{out_dir}/ca.pem'
# The analysis daemon in debug: "Got summary event", "Requesting dump for policy";
# no daily rotation, so the whole log stays in ossec.log across midnight
printf 'analysisd.debug=1\nmonitord.rotate_log=0\n' >> /var/ossec/etc/local_internal_options.conf
# Agents may connect over UDP too (win-wazuh's agent installed by hand does)
perl -0pi -e 's|(<remote>.*?<protocol>)tcp(</protocol>)|${{1}}tcp,udp${{2}}|s' /var/ossec/etc/ossec.conf
# What the test doesn't need stays off: the vulnerability scanner fetches
# and unpacks its feed (gigabytes) and starved the runner under WSL1
perl -0pi -e 's|(<vulnerability-detection>\\s*<enabled>)yes|${{1}}no|; s|(<indexer>\\s*<enabled>)yes|${{1}}no|; s|(<sca>\\s*<enabled>)yes|${{1}}no|; s|(<wodle name="syscollector">\\s*<disabled>)no|${{1}}yes|; s|(<syscheck>\\s*<disabled>)no|${{1}}yes|; s|(<rootcheck>\\s*<disabled>)no|${{1}}yes|' /var/ossec/etc/ossec.conf
grep -A1 -E '<vulnerability-detection>|<indexer>' /var/ossec/etc/ossec.conf | head -4
/var/ossec/bin/wazuh-control start >/dev/null 2>&1 || true
""", 1200)
    (OUT / "wazuh-wsl-up.log").write_text(out, encoding="utf-8")
    if not check(f"w: Wazuh {WAZUH_VERSION} runs under WSL1 on this runner", code == 0 and (folder / "ca.pem").exists(), out.strip()[-300:]):
        return None
    env = {"WAZUH_API_URL": f"https://{address}:55000", "WAZUH_API_ADMIN_USER": "wazuh", "WAZUH_API_ADMIN_PASSWORD": "wazuh",
           "CA": (folder / "ca.pem").read_text(encoding="utf-8")}
    up = wait_for(lambda: WazuhAdmin(env).call("GET", "/")["data"].get("api_version"), 420, 10)
    check("w: its API answers at the runner's address with the run's certificate", bool(up), up)
    return env if up else None


def wsl_wazuh_down():
    code, out = wsl("cat /var/ossec/logs/ossec.log 2>/dev/null || true", 300)
    (OUT / "wazuh-manager-ossec.log").write_text(out, encoding="utf-8")
    # The manager is left running: wazuh-control stop and wsl --shutdown
    # hang under WSL1 on GitHub's runners, and the runner is lost about ten
    # minutes later; the job's end takes the distribution with it


def win_acl(path):
    return ps(f"$a = Get-Acl -LiteralPath '{path}'; \"$($a.Owner) protected=$($a.AreAccessRulesProtected) \" + "
              "(($a.Access | ForEach-Object { \"$($_.IdentityReference.Value):$($_.FileSystemRights)\" }) -join ',')")


def agent_files_now():
    """The hashes and write times of the agent's ossec.conf and client.keys."""
    if WINDOWS:
        times = ps(f"(Get-Item -LiteralPath '{AGENT_WIN / 'ossec.conf'}').LastWriteTimeUtc.Ticks; (Get-Item -LiteralPath '{AGENT_WIN / 'client.keys'}').LastWriteTimeUtc.Ticks")
    else:
        times = sh("sudo stat -c '%y' /var/ossec/etc/ossec.conf /var/ossec/etc/client.keys")[1]
    return (keys_sha(), hashlib.sha256(agent_file("ossec.conf")).hexdigest(), times)


def win_private(path):
    """Whether only SYSTEM and Administrators have rights on the file and
    none of them are inherited."""
    acl = win_acl(path)
    if " protected=True " not in acl + " ":
        return False
    who = {e.split(":", 1)[0] for e in acl.split(" protected=True ", 1)[1].split(",") if e}
    return bool(who) and who <= {"NT AUTHORITY\\SYSTEM", "BUILTIN\\Administrators"}


def win_wazuh(c, device_id):
    """w: the Wazuh agent job on Windows as NeoDesk Headless's SYSTEM
    service (neodeskapp/neodesk#949, neodeskapp/neodesk-client#274): a
    manager under WSL1 on this runner, the MSI installed with its hash,
    the service started, client.keys and ossec.conf for SYSTEM and
    Administrators only, the report's fingerprint, a second install that
    changes nothing, the remove job, an agent one patch behind installed by
    hand and managed, upgraded by the device job, removed again, and the
    key in nothing the job publishes."""
    address = runner_address()
    env = wsl_wazuh_up(address)
    if not env:
        return
    try:
        # The agents sync is off for a new connection (neodeskapp/neodesk#965)
        status, made = c.json("POST", "/api/integrations/wazuh/connections",
                              {"name": "E2E Wazuh", "api_url": env["WAZUH_API_URL"], "ca_certs": env["CA"], "sync": {"agents": True}})
        made = made.get("data") or made
        conn = made.get("id") or ""
        check("w: a connection to the Wazuh in the run, with the agents sync on", status in (200, 201) and conn and (made.get("sync") or {}).get("agents"),
              f"HTTP {status} {made.get('code')} {made.get('sync')}")
        status, setup = c.json("POST", f"/api/integrations/wazuh/connections/{conn}/setup",
                               {"api_user": env["WAZUH_API_ADMIN_USER"], "api_password": env["WAZUH_API_ADMIN_PASSWORD"]}, timeout=300)
        if not check("w: NeoDesk's setup makes its own API user and role", status == 200 and (setup.get("data") or {}).get("ok"), f"HTTP {status} {setup.get('code')}"):
            return
        wz = WazuhAdmin(env)
        on_start = lambda s: remember_key(wz, s["agent_id"])  # noqa: E731
        policy_switch(c, conn, True, "1.6.0")
        sync_off_refusal(c, device_id, conn, address)
        url = agent_package_url(WAZUH_VERSION)
        hand = SRV / "console" / "wazuh" / "agent-packages.json"
        hand.parent.mkdir(parents=True, exist_ok=True)
        # An MSI whose SHA-512 is not the one of the file never reaches
        # msiexec
        hand.write_text(json.dumps([{"os": "windows", "arch": "any", "format": "msi", "version": WAZUH_VERSION, "url": url, "sha512": "0" * 128}]))
        final, _ = wazuh_install(c, device_id, conn, address, "w: a tampered MSI", on_start)
        check("w: an MSI with another SHA-512 is refused on the device", final.get("state") == "failed" and final.get("code") == "hash_mismatch",
              f"{final.get('state')} {final.get('code')} {final.get('message')}")
        left = sorted(p.name for p in STATE_WIN.parent.iterdir()) if STATE_WIN.parent.exists() else []
        check("w: nothing of it was installed and the download is gone",
              not win_product_codes() and not AGENT_WIN.exists() and service("WazuhSvc") in ("", None) and not [n for n in left if n.endswith(".msi")],
              f"{win_product_codes()} {AGENT_WIN.exists()} {left}")
        # The MSI of the server's own package table
        hand.unlink()
        final, started = wazuh_install(c, device_id, conn, address, "w: the MSI Wazuh publishes", on_start)
        agent_id = started.get("agent_id", "")
        if not agent_id:
            info("w: the install", f"{final.get('state')} {final.get('code')} {final.get('message')}")
            return
        key = remember_key(wz, agent_id)
        check("w: the device's answer confirms the agent", final.get("state") in ("installed", "connected"), f"{final.get('state')} {final.get('code')} {final.get('message')}")
        check("w: the agent's service runs", service("WazuhSvc") == "Running", service("WazuhSvc"))
        state = agent_file("wazuh-agent.state").decode("utf-8", "replace")
        check("w: the agent's state file says connected", "status='connected'" in state, state[:200])
        connected = synced_state(c, device_id, conn, "connected")
        check("w: Wazuh's sync shows it connected", bool(connected), wazuh_state(c, device_id, conn).get("state"))
        for name in ("client.keys", "ossec.conf"):
            check(f"w: {name} is for SYSTEM and Administrators only, nothing inherited", win_private(AGENT_WIN / name), win_acl(AGENT_WIN / name))
        info("w: the agent's folder", win_acl(AGENT_WIN))
        check("w: NeoDesk's own folder is for SYSTEM and Administrators only, nothing inherited", win_private(STATE_WIN.parent), win_acl(STATE_WIN.parent))
        rows = server_rows("SELECT CAST(payload AS TEXT) FROM device_telemetry_snapshots WHERE device_id = ? AND kind = 'wazuh_agent'", device_id)
        stored = json.loads(rows[0][0]) if rows else {}
        check("w: the device reports the fingerprint of the key Wazuh issued, and not the key",
              bool(key) and stored.get("key_fp") == key_fp(key) and stored.get("agent_id") == agent_id and stored.get("supported") is True,
              f"agent {stored.get('agent_id')}, supported {stored.get('supported')}")
        managed = managed_state()
        check("w: NeoDesk's own state names the connection, the agent and the key's fingerprint",
              managed.get("connection") == conn and managed.get("agent_id") == agent_id and managed.get("key_fp") == key_fp(key), sorted(managed))
        conf, block = block_of()
        check("w: NeoDesk's block is in the agent's configuration once, with Windows line breaks",
              conf.count("<!-- NeoDesk begin") == 1 and "\r\n" in block and "\n" not in block.replace("\r\n", ""), repr(block[-80:]))
        check("w: the block names the manager, the labels and the device audit file",
              f"<address>{address}</address>" in block and f'<label key="neodesk.device_id">{device_id}</label>' in block
              and "device-audit.json</location>" in block and "<enabled>no</enabled>" in block, block[:600])

        def files():
            return (keys_sha(), hashlib.sha256(agent_file("ossec.conf")).hexdigest(),
                    ps(f"(Get-Item -LiteralPath '{AGENT_WIN / 'ossec.conf'}').LastWriteTimeUtc.Ticks; (Get-Item -LiteralPath '{AGENT_WIN / 'client.keys'}').LastWriteTimeUtc.Ticks; "
                       "(Get-CimInstance Win32_Service -Filter \"Name='WazuhSvc'\").ProcessId"))
        start_mark = harness_sca_interval("w: the agent NeoDesk installed")
        before = files()
        final, again = wazuh_install(c, device_id, conn, address, "w: a second install", on_start)
        check("w: a second install changes nothing", final.get("state") in ("installed", "connected") and files() == before
              and "nothing changed" in (final.get("message") or ""), f"{final.get('state')} {final.get('message')}")
        live_policy(c, wz, device_id, conn, agent_id, address, on_start, start_mark)

        # The agent's folder writable for Users: the job changes nothing
        before = agent_files_now()
        code, out = run(["icacls", str(AGENT_WIN), "/grant", "*S-1-5-32-545:(OI)(CI)M"], 60)
        check("w: the agent's folder is made writable for Users", code == 0, out.strip()[-200:])
        try:
            started_rm, final_rm = agent_action(c, device_id, conn, "remove", "w: a remove with the folder writable for Users", busy=("removing",))
            check("w: the device refuses the folder (agent_folder_unsafe)", final_rm.get("code") == "agent_folder_unsafe",
                  f"{final_rm.get('state')} {final_rm.get('code')} {final_rm.get('message')}")
            check("w: it changed nothing", agent_files_now() == before and bool(win_product_codes()) and service("WazuhSvc") == "Running")
        finally:
            code, out = run(["icacls", str(AGENT_WIN), "/remove:g", "*S-1-5-32-545"], 60)
            info("w: the folder's rights put back", f"exit {code} {win_acl(AGENT_WIN)}")
        remove_through_neodesk(c, wz, device_id, conn, agent_id, "w: the agent NeoDesk installed removed")
        manage_hand_agent(c, wz, env, device_id, conn, address)
        answers = json.dumps(wazuh_states(c, device_id)) + fleet_output(c, started.get("task_id"))
        check("w: the agent's key is in no answer of the console", not holds_secret(answers.encode()))
    finally:
        for name in ("ossec.log",):
            try:
                shutil.copy(AGENT_WIN / name, OUT / f"wazuh-agent-{name}")
            except OSError:
                pass
        wsl_wazuh_down()


# Whether the server under test sends NeoDesk's configuration-check
# policy: its connection takes the switch and shows it on
POLICY_LIVE = False


def policy_switch(c, conn, on, min_version=None):
    """The connection's switch for NeoDesk's configuration-check policy;
    the answer's HTTP status, 0 when the server has no such switch."""
    global POLICY_LIVE
    body = {"sca_policy": on}
    if min_version is not None:
        body["client_min_version"] = min_version
    status, answer = c.json("PATCH", f"/api/integrations/wazuh/connections/{conn}", body)
    known = "sca_policy" in (answer.get("data") or answer)
    if on and status == 200 and known:
        POLICY_LIVE = True
    if not known:
        info("w: the policy switch", "the server under test has none: the policy checks are skipped")
        return 0
    return status


def sync_off_refusal(c, device_id, conn, manager):
    """w: while the connection's agents sync is off the server sends no
    agent job (it couldn't follow what the job did)."""
    c.json("PATCH", f"/api/integrations/wazuh/connections/{conn}", {"sync": {"agents": False}})
    try:
        status, answer = c.json("POST", f"/api/devices/{device_id}/wazuh/agent", {"connection_id": conn, "manager_address": manager})
        check("w: with the agents sync off an install is refused (agents_sync_off)", status == 409 and answer.get("code") == "agents_sync_off",
              f"HTTP {status} {answer.get('code')}")
    finally:
        status, _ = c.json("PATCH", f"/api/integrations/wazuh/connections/{conn}", {"sync": {"agents": True}})
        check("w: the agents sync is on again", status == 200, f"HTTP {status}")


def policy_file(name):
    """Whether the policy file is in the agent's folder, with its rights."""
    if WINDOWS:
        path = AGENT_WIN / name
        return path.exists(), win_private(path) if path.exists() else False
    there = sh(f"sudo test -f '/var/ossec/etc/{name}'")[0] == 0
    rights = sh(f"sudo stat -c '%U %G %a' '/var/ossec/etc/{name}'")[1].split()
    return there, rights == ["root", "wazuh", "640"]


def policy_path_in_block(name):
    return (f"{AGENT_WIN / name}</policy>" if WINDOWS else f"/var/ossec/etc/{name}</policy>")


def agent_log():
    """The agent's whole ossec.log."""
    if WINDOWS:
        try:
            return (AGENT_WIN / "ossec.log").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
    return sh("sudo cat /var/ossec/logs/ossec.log 2>/dev/null")[1]


def keep_agent_log(label):
    """The agent's whole ossec.log with the results (scanned for keys)."""
    log = agent_log()
    if log:
        (OUT / f"wazuh-agent-ossec-{re.sub(r'[^a-z0-9]+', '-', label.lower()).strip('-')}.log").write_text(log, encoding="utf-8")


def restart_agent():
    if WINDOWS:
        ps("Restart-Service -Name WazuhSvc -Force", 180)
    else:
        sh("sudo systemctl restart wazuh-agent", 180)


def policy_full_path(name):
    return str(AGENT_WIN / name) if WINDOWS else f"/var/ossec/etc/{name}"


def neodesk_policy_part(name, mark, label):
    """NeoDesk's part, strictly: the file with its rights, the block's line
    and the agent's own evaluation of the policy after the job's restart
    (in the agent's log after `mark`)."""
    there, rights = policy_file(name)
    check(f"{label}: the policy file is in the agent's folder with NeoDesk's rights", there and rights, f"{name} {there} {rights}")
    _, block = block_of()
    check(f"{label}: NeoDesk's block names the policy by its full path", policy_path_in_block(name) in block, block[-300:])
    needle = f"Evaluation finished for policy '{policy_full_path(name)}'"
    seen = wait_for(lambda: needle in agent_log()[mark:], 240, 10)
    check(f"{label}: the agent evaluated the policy after the job's restart", bool(seen), needle)


def sca_listing(wz, agent_id):
    """Wazuh's whole SCA listing of an agent, CIS included, with each
    policy's file hash and end of scan."""
    items = wz.call("GET", f"/sca/{agent_id}")["data"]["affected_items"]
    return [{k: i.get(k) for k in ("policy_id", "hash_file", "end_scan", "total_checks", "pass", "fail", "invalid")} for i in items]


# A real agent scans every 12 hours; the harness's own agents scan every 5
# minutes and answer the manager's request for results within a minute, so
# the listing after the next scheduled scan fits the part (W101). Both are
# the agent's own settings, outside NeoDesk's block.
SCA_INTERVAL = "5m"
SCA_NEXT_SCAN = 5 * 60 + 240


def sca_interval_of(conf):
    """The interval of the agent's own <sca> element, before NeoDesk's
    block: (text before the value, value, text after) or None."""
    start = conf.find("<!-- NeoDesk begin")
    head = conf if start < 0 else conf[:start]
    m = re.search(r"<sca>(?:(?!</sca>).)*?<interval>([^<]*)</interval>", head, re.S)
    return (conf[:m.start(1)], m.group(1), conf[m.end(1):]) if m else None


def harness_sca_interval(label):
    """Sets the harness's short SCA interval in the agent's own <sca>
    element, sca.request_db_interval=1 and no daily rotation of its log
    (monitord.rotate_log=0: the harness reads ossec.log by offsets, and a
    run can cross midnight), then restarts the agent. Gives the agent
    log's length before the restart."""
    conf = agent_file("ossec.conf").decode("utf-8", "replace")
    parts = sca_interval_of(conf)
    if not check(f"{label}: the agent's own configuration has an SCA interval", parts is not None, conf[-300:]):
        return len(agent_log())
    text = (parts[0] + SCA_INTERVAL + parts[2]).encode("utf-8")
    if WINDOWS:
        (AGENT_WIN / "ossec.conf").write_bytes(text)
        with open(AGENT_WIN / "local_internal_options.conf", "a", encoding="ascii", newline="\r\n") as f:
            f.write("\nsca.request_db_interval=1\nmonitord.rotate_log=0\n")
    else:
        subprocess.run(["sudo", "tee", "/var/ossec/etc/ossec.conf"], input=text, capture_output=True, timeout=60)
        sh("printf '\\nsca.request_db_interval=1\\nmonitord.rotate_log=0\\n' | sudo tee -a /var/ossec/etc/local_internal_options.conf >/dev/null")
    mark = len(agent_log())
    restart_agent()
    now = sca_interval_of(agent_file("ossec.conf").decode("utf-8", "replace"))
    info(f"{label}: the harness set the agent's SCA interval",
         f"{parts[1]} -> {now and now[1]}, results requested by the manager within a minute: a real agent scans every 12 hours, and NeoDesk's "
         "policy is listed only after a scan whose results the agent's buffer kept")
    return mark


def wazuh_lists_policy(wz, agent_id, name, label, mark, start="the job's restart"):
    """Wazuh's listing of the policy file NeoDesk placed, strictly: policy
    neodesk_client with the current file's SHA-256, all its checks, none
    invalid. Right after a start the agent's event buffer is often full and
    drops the policy's results (W101), so a miss right after `start` is
    recorded with the agent's buffer lines (the agent log after `mark`) and
    is no failure; a miss after the agent's next scheduled scan fails. No
    restart. Gives (summary, checks)."""
    kept = sca_interval_of(agent_file("ossec.conf").decode("utf-8", "replace"))
    check(f"{label}: NeoDesk's job left the harness's SCA interval alone", kept is not None and kept[1] == SCA_INTERVAL, kept and kept[1])
    sha = hashlib.sha256(agent_file(name)).hexdigest()

    def scanned():
        items = wz.call("GET", f"/sca/{agent_id}")["data"]["affected_items"]
        mine = [i for i in items if i.get("policy_id") == "neodesk_client" and i.get("hash_file") == sha]
        if not mine or not mine[0].get("total_checks"):
            return None
        checks = wz.call("GET", f"/sca/{agent_id}/checks/neodesk_client?limit=500")["data"]["affected_items"]
        return (mine[0], checks) if len(checks) >= mine[0]["total_checks"] else None

    def agent_lines(pattern):
        return [l for l in agent_log()[mark:].splitlines() if re.search(pattern, l)]
    found = wait_for(scanned, 90, 15)
    if not found:
        full = [l for l in agent_lines(r"Agent buffer") if "full" in l or "flooded" in l]
        listing = sca_listing(wz, agent_id)
        listed = len(wz.call("GET", f"/sca/{agent_id}/checks/neodesk_client?limit=500")["data"]["affected_items"]) \
            if any(i.get("policy_id") == "neodesk_client" for i in listing) else 0
        info(f"{label}: not listed yet after {start}" + (": the agent's buffer was full" if full else ""),
             json.dumps({"policy": name, "sha256": sha, "listing": listing, "checks_listed": listed,
                         "buffer": agent_lines(r"Agent buffer|reloading")[-20:]}))
        found = wait_for(scanned, SCA_NEXT_SCAN, 15)
        if found:
            info(f"{label}: Wazuh listed the policy after the agent's next scan", {k: found[0].get(k) for k in ("hash_file", "end_scan")})
        else:
            info(f"{label}: the agent's SCA, buffer and connection lines since {start}",
                 [l for l in agent_lines(r"sca|Agent buffer|reloading|Connected|Lost connection")
                  if not re.search(r"Rule |Checking|Condition|pattern|Considering|Result for|Beginning evaluation|wm_sca_read_command", l)][-80:])
    summary, checks = found or ({}, [])
    check(f"{label}: Wazuh lists NeoDesk's policy, the current file, with all its checks, none invalid", bool(summary) and summary.get("invalid") == 0,
          {k: summary.get(k) for k in ("policy_id", "hash_file", "total_checks", "pass", "fail", "invalid")} if summary else {"sha256": sha, "listing": sca_listing(wz, agent_id)})
    return summary, checks


def live_policy(c, wz, device_id, conn, agent_id, manager, on_start, start_mark):
    """w: NeoDesk's configuration-check policy on the agent NeoDesk
    installed (neodeskapp/neodesk#995): in place with its rights, named in
    the block, scanned by the agent with no invalid check; a changed policy
    replaces the file; the policy switched off takes file and block line
    away."""
    if not POLICY_LIVE:
        info("w: the policy file", "skipped: the server under test sends no sca_policy")
        return
    managed = managed_state()
    name = managed.get("policy") or ""
    if not check("w: the install placed NeoDesk's policy", re.fullmatch(r"neodesk-client-[0-9a-f]{8}\.yml", name) is not None, name):
        return
    neodesk_policy_part(name, 0, "w: the install's policy")
    summary, checks = wazuh_lists_policy(wz, agent_id, name, "w: the install's policy", start_mark, "the harness's restart")
    info("w: the policy's checks", [(ch.get("id"), ch.get("result"), ch.get("reason") or "", ch.get("title")) for ch in checks][:20])
    # A changed policy (another minimum version) replaces the old file. On
    # Windows the policy has no version check, so its text stays the same
    check("w: the policy's minimum version changes", policy_switch(c, conn, True, "1.6.1") == 200)
    mark = len(agent_log())
    final, _ = wazuh_install(c, device_id, conn, manager, "w: an install with the changed policy", on_start)
    new = managed_state().get("policy") or ""
    if WINDOWS:
        check("w: on Windows the minimum version doesn't change the policy", final.get("state") in ("installed", "connected") and new == name,
              f"{final.get('state')} {final.get('code')} {name} -> {new}")
    else:
        check("w: the changed policy has another name, in place, and the old file is gone",
              final.get("state") in ("installed", "connected") and new and new != name and policy_file(new)[0] and not policy_file(name)[0],
              f"{final.get('state')} {final.get('code')} {name} -> {new}")
        if new and new != name:
            neodesk_policy_part(new, mark, "w: the changed policy")
            wazuh_lists_policy(wz, agent_id, new, "w: the changed policy", mark)
    # The policy switched off: the next job takes the file and the block's line away
    check("w: the policy is switched off", policy_switch(c, conn, False) == 200)
    final, _ = wazuh_install(c, device_id, conn, manager, "w: an install with the policy off", on_start)
    _, block = block_of()
    check("w: with the policy off the file and the block's line are gone",
          final.get("state") in ("installed", "connected") and not policy_file(new)[0] and "<sca>" not in block and not managed_state().get("policy"),
          f"{final.get('state')} {final.get('code')}")
    rows = server_rows("SELECT CAST(payload AS TEXT) FROM device_telemetry_snapshots WHERE device_id = ? AND kind = 'wazuh_agent'", device_id)
    stored = json.loads(rows[0][0]) if rows else {}
    check("w: the device's report names no policy any more", stored.get("policy") == "", stored.get("policy"))
    # On again for the agent NeoDesk takes over later
    check("w: the policy is switched on again", policy_switch(c, conn, True, "1.6.0") == 200)


def linux_wazuh(c, device_id):
    """w: the Wazuh agent installed, enrolled and reported on NeoDesk
    Headless through the console (neodeskapp/neodesk#936, #937, #938 and
    neodeskapp/neodesk-client#272): a manager in Docker on this runner, an
    agent installed by hand left alone and suggested, a cancelled install
    that leaves nothing behind, a package with a wrong SHA-512 refused, the
    real one installed and connected, the link registered and reported by
    the fingerprint of the key, NeoDesk's block in the agent's
    configuration, a second install that changes nothing, the device
    audit file switched on through the connection and read by that agent
    (when the server under test has the switch), and the key in nothing
    the job publishes."""
    env = wazuh_up()
    if not env:
        return
    try:
        # The manager's analysis daemon in debug: "Got summary event",
        # "Requesting dump for policy"
        # (wazuh-control exits 1 while a daemon is still coming up: the
        # API answering is what counts)
        code, out = wazuh_manager_sh("printf '\\nanalysisd.debug=1\\nmonitord.rotate_log=0\\n' >> /var/ossec/etc/local_internal_options.conf && "
                                     "(/var/ossec/bin/wazuh-control restart >/dev/null 2>&1; true)", 300)
        time.sleep(20)
        up = wait_for(lambda: WazuhAdmin(env).call("GET", "/")["data"].get("api_version"), 300, 10)
        check("w: the manager runs again with its analysis daemon in debug", code == 0 and bool(up), out.strip()[-200:])
        manager = env["WAZUH_API_URL"].split("//", 1)[1].rsplit(":", 1)[0]
        # The agents sync is off for a new connection (neodeskapp/neodesk#965);
        # connected, the link's proof and the suggestions all come from it
        status, made = c.json("POST", "/api/integrations/wazuh/connections",
                              {"name": "E2E Wazuh", "api_url": env["WAZUH_API_URL"], "ca_certs": env["CA"], "sync": {"agents": True}})
        made = made.get("data") or made
        conn = made.get("id") or ""
        check("w: a connection to the Wazuh in the run, with the agents sync on", status in (200, 201) and conn and (made.get("sync") or {}).get("agents"),
              f"HTTP {status} {made.get('sync')}")
        status, setup = c.json("POST", f"/api/integrations/wazuh/connections/{conn}/setup",
                               {"api_user": env["WAZUH_API_ADMIN_USER"], "api_password": env["WAZUH_API_ADMIN_PASSWORD"]}, timeout=300)
        if not check("w: NeoDesk's setup makes its own API user and role", status == 200 and (setup.get("data") or {}).get("ok"), f"HTTP {status}"):
            return
        wz = WazuhAdmin(env)
        host = sh("hostname")[1].strip()
        name = re.sub(r"[^A-Za-z0-9_.-]+", "-", host).strip("-.") + "-" + device_id
        on_start = lambda s: remember_key(wz, s["agent_id"])  # noqa: E731
        policy_switch(c, conn, True, "1.6.0")
        sync_off_refusal(c, device_id, conn, manager)

        hand_agent(c, wz, device_id, conn, manager, name)
        cancelled_install(c, wz, device_id, conn, manager, name)

        # A package whose SHA-512 is not the one of the file is never installed
        hand = SRV / "console" / "wazuh" / "agent-packages.json"
        hand.parent.mkdir(parents=True, exist_ok=True)
        url = f"https://packages.wazuh.com/4.x/apt/pool/main/w/wazuh-agent/wazuh-agent_{WAZUH_VERSION}-1_amd64.deb"
        hand.write_text(json.dumps([{"os": "linux", "arch": "x86_64", "format": "deb", "version": WAZUH_VERSION, "url": url, "sha512": "0" * 128}]))
        hand.chmod(0o600)
        final, started = wazuh_install(c, device_id, conn, manager, "w: a tampered package", on_start)
        check("w: a package with another SHA-512 is refused on the device", final.get("state") == "failed" and final.get("code") == "hash_mismatch",
              f"{final.get('state')} {final.get('code')} {final.get('message')}")
        check("w: nothing of it was installed", sh("dpkg -s wazuh-agent")[0] != 0 and not Path("/var/ossec/bin/wazuh-agentd").exists())
        left = sh("sudo ls -A /var/lib/neodesk-wazuh 2>/dev/null")[1].split()
        check("w: the download is gone", left == [], left)
        rights = sh("sudo stat -c '%U %G %a' /var/lib/neodesk-wazuh")[1].split()
        check("w: the download folder is root's, 0750", rights == ["root", "root", "750"], rights)
        gone = wait_for(lambda: wz.agents(f"name={name}&select=id") == [], 180, 10)
        check("w: the failed install's registration leaves Wazuh again", bool(gone), wz.agents(f"name={name}&select=id"))
        hand.unlink()

        # The real package
        final, started = wazuh_install(c, device_id, conn, manager, "w: the package Wazuh publishes", on_start)
        agent_id = started.get("agent_id", "")
        if not agent_id:
            return
        key = remember_key(wz, agent_id)
        check("w: the device's answer confirms the agent", final.get("state") in ("installed", "connected"), f"{final.get('state')} {final.get('code')}")
        connected = synced_state(c, device_id, conn, "connected")
        state = wazuh_state(c, device_id, conn)
        check("w: the agent is installed and connected", bool(connected), f"{state.get('state')} {state.get('code')} {state.get('message')}")
        check("w: the agent is installed by its package", sh("dpkg -s wazuh-agent")[0] == 0, sh("dpkg-query -W wazuh-agent")[1].strip())
        listed = wait_for(lambda: (lambda a: a if a and a[0].get("status") == "active" else None)(wz.agents(f"name={name}&select=id,name,status,version")), 180, 10) or []
        check("w: the manager lists the agent active under <host>-<device id>", len(listed) == 1 and listed[0].get("id") == agent_id,
              f"{name}: {listed}")
        rows = server_rows("SELECT CAST(payload AS TEXT) FROM device_telemetry_snapshots WHERE device_id = ? AND kind = 'wazuh_agent'", device_id)
        stored = json.loads(rows[0][0]) if rows else {}
        check("w: the device reports the fingerprint of the key Wazuh issued, and not the key",
              bool(key) and stored.get("key_fp") == key_fp(key) and stored.get("agent_id") == agent_id and not holds_secret(rows[0][0].encode() if rows else b""),
              f"agent {stored.get('agent_id')}, fingerprint matches: {bool(key) and stored.get('key_fp') == key_fp(key)}")
        def linked():
            c.json("POST", f"/api/integrations/wazuh/connections/{conn}/sync", {})
            _, view = c.json("GET", f"/api/integrations/wazuh/connections/{conn}/agents/{agent_id}")
            agent = view.get("data") or {}
            return agent if agent.get("link_kind") == "reported" else None
        agent = wait_for(linked, 300, 15) or {}
        if not agent:
            _, view = c.json("GET", f"/api/integrations/wazuh/connections/{conn}/agents/{agent_id}")
            agent = view.get("data") or {}
        check("w: NeoDesk links the agent to the device by the device's report of the key's fingerprint", agent.get("device_id") == device_id and agent.get("link_kind") == "reported",
              f"{agent.get('device_id')} {agent.get('link_kind')}")
        keys_id = sh("sudo head -c 10 /var/ossec/etc/client.keys")[1].split(" ")[0]
        check("w: the device's client.keys names the agent NeoDesk registered", keys_id == agent_id, keys_id)
        managed = sh("sudo cat /var/lib/neodesk-wazuh/managed.json")[1]
        try:
            managed = json.loads(managed)
        except ValueError:
            managed = {}
        check("w: NeoDesk's own state names the connection, the agent and the key's fingerprint",
              managed.get("connection") == conn and managed.get("agent_id") == agent_id and managed.get("key_fp") == key_fp(key), sorted(managed))
        conf = sh("sudo cat /var/ossec/etc/ossec.conf")[1]
        block = conf[conf.find("<!-- NeoDesk begin"):conf.find("<!-- NeoDesk end -->")]
        check("w: NeoDesk's block is in the agent's configuration once", conf.count("<!-- NeoDesk begin") == 1 and conf.count("<!-- NeoDesk end -->") == 1)
        check("w: the block names the manager, the labels and the device audit file",
              f"<address>{manager}</address>" in block and f'<label key="neodesk.device_id">{device_id}</label>' in block
              and "<location>/var/lib/neodesk-audit/device-audit.json</location>" in block and "<log_format>json</log_format>" in block
              and "<enabled>no</enabled>" in block, block[:600])
        rights = sh("sudo stat -c '%U %G %a' /var/ossec/etc/ossec.conf /var/ossec/etc/client.keys")[1].split()
        check("w: ossec.conf and client.keys have Wazuh's owner and mode", rights == ["root", "wazuh", "660", "root", "wazuh", "640"], rights)

        # A second install changes nothing on the device, also after the
        # harness's own change outside NeoDesk's block
        start_mark = harness_sca_interval("w: the agent NeoDesk installed")
        files = "sudo sha256sum /var/ossec/etc/ossec.conf /var/ossec/etc/client.keys; sudo stat -c %Y /var/ossec/etc/ossec.conf /var/ossec/etc/client.keys; pidof wazuh-agentd"
        before = sh(files)[1]
        final, again = wazuh_install(c, device_id, conn, manager, "w: a second install", on_start)
        after = sh(files)[1]
        output = fleet_output(c, again.get("task_id"))
        check("w: a second install changes nothing", final.get("state") in ("installed", "connected") and before == after and "nothing changed" in (final.get("message") or ""),
              f"{final.get('state')} same files and agent process: {before == after}")
        check("w: the task's output says so too", "nothing changed" in output)
        check("w: the second install took the same agent", again.get("agent_id") == agent_id, again.get("agent_id"))
        connected = synced_state(c, device_id, conn, "connected")
        check("w: Wazuh's next sync shows it connected again", bool(connected), wazuh_state(c, device_id, conn).get("state"))
        listed = wz.agents(f"name={name}&select=id")
        check("w: Wazuh has one agent for the device", len(listed) == 1, listed)

        answers = json.dumps(wazuh_states(c, device_id)) + output + fleet_output(c, started.get("task_id")) + json.dumps(c.json("GET", f"/api/peers/{device_id}/telemetry")[1])
        check("w: the agent's key is in no answer of the console", not holds_secret(answers.encode()))
        info("w: the agent", f"{agent_id} {name} {listed}")
        live_policy(c, wz, device_id, conn, agent_id, manager, on_start, start_mark)
        wazuh_audit_file(c, wz, device_id, conn, agent_id)

        # Remove, manage, upgrade (neodeskapp/neodesk-client#274)
        remove_through_neodesk(c, wz, device_id, conn, agent_id, "w: the agent NeoDesk installed removed")
        manage_hand_agent(c, wz, env, device_id, conn, manager)
    finally:
        sh("sudo cp /var/ossec/logs/ossec.log '{0}/wazuh-agent-ossec.log' 2>/dev/null; sudo chown $(id -u) '{0}/wazuh-agent-ossec.log' 2>/dev/null; true".format(OUT))
        wazuh_down()


# --- win-desktop-wazuh: the device audit file with the real app on Windows ---


OPENSEARCH_VERSION = "2.19.3"


def wsl_wazuh_stack_up(address):
    """Wazuh for win-desktop-wazuh: the manager and Filebeat under WSL1
    (wazuh-stack.sh) and the indexer as OpenSearch with its security plugin
    natively on Windows (Java under WSL1 starved the runner until GitHub
    lost it). API and indexer answer at the runner's address with a CA made
    in this run; Filebeat ships the manager's alerts to the indexer, from
    where NeoDesk imports them. The indexer's admin password is random,
    kept in memory and in files only for the setup, and scanned for in what
    the job publishes."""
    folder = WORK / "wazuh-stack"
    folder.mkdir(parents=True, exist_ok=True)
    password = base64.urlsafe_b64encode(os.urandom(18)).decode().rstrip("=") + "Aa1."
    remember_secret(password)
    pw = folder / "indexer-password"
    pw.write_text(password, encoding="utf-8")
    # The checkout on Windows has CRLF line ends; bash under WSL wants LF
    script = folder / "wazuh-stack.sh"
    script.write_text((HERE / "wazuh-stack.sh").read_text(encoding="utf-8").replace("\r\n", "\n"), encoding="utf-8", newline="\n")
    try:
        code, out = wsl(f"bash '{wsl_path(script)}' prepare '{WAZUH_VERSION}' '{address}' '{wsl_path(folder)}' '{wsl_path(pw)}'", 1800)
    finally:
        pw.unlink(missing_ok=True)
    (OUT / "wazuh-stack-prepare.log").write_text(mask(out), encoding="utf-8")
    if not check(f"w: Wazuh {WAZUH_VERSION}'s manager and Filebeat are set up under WSL1", code == 0 and (folder / "root-ca.pem").exists(),
                 mask(out).strip()[-400:]):
        return None
    if not windows_opensearch_up(folder, password, address):
        return None
    code, out = wsl(f"bash '{wsl_path(script)}' filebeat", 600)
    (OUT / "wazuh-stack-filebeat.log").write_text(mask(out), encoding="utf-8")
    if not check("w: Filebeat ships the manager's alerts to the indexer (Wazuh's template is in)", code == 0, mask(out).strip()[-300:]):
        return None
    env = {"WAZUH_API_URL": f"https://{address}:55000", "WAZUH_API_ADMIN_USER": "wazuh", "WAZUH_API_ADMIN_PASSWORD": "wazuh",
           "WAZUH_INDEXER_URL": f"https://{address}:9200", "WAZUH_INDEXER_ADMIN_USER": "admin", "WAZUH_INDEXER_ADMIN_PASSWORD": password,
           "CA": (folder / "root-ca.pem").read_text(encoding="utf-8")}
    up = wait_for(lambda: WazuhAdmin(env).call("GET", "/")["data"].get("api_version"), 420, 10)
    check("w: the manager's API answers at the runner's address with the run's certificate", bool(up), up)
    return env if up else None


OPENSEARCH = {}


def windows_opensearch_up(folder, password, address):
    """OpenSearch on Windows as Wazuh's indexer: its security plugin alone,
    the certificates prepare made, the admin of the run, 1 GB of heap."""
    import ssl
    import urllib.request
    zip_path = WORK / "opensearch.zip"
    url = f"https://artifacts.opensearch.org/releases/bundle/opensearch/{OPENSEARCH_VERSION}/opensearch-{OPENSEARCH_VERSION}-windows-x64.zip"
    urllib.request.urlretrieve(url, zip_path)
    code, out = run(["tar", "-xf", str(zip_path), "-C", str(WORK)], 1200)
    zip_path.unlink(missing_ok=True)
    home = WORK / f"opensearch-{OPENSEARCH_VERSION}"
    if not check(f"w: OpenSearch {OPENSEARCH_VERSION} for Windows is unpacked", code == 0 and (home / "bin" / "opensearch.bat").exists(), out[-300:]):
        return False
    for plugin in (home / "plugins").iterdir():
        if plugin.name != "opensearch-security":
            shutil.rmtree(plugin, ignore_errors=True)
    conf = home / "config"
    (conf / "certs").mkdir(exist_ok=True)
    for f in ("root-ca.pem", "indexer.pem", "indexer-key.pem", "admin.pem", "admin-key.pem"):
        shutil.copy(folder / f, conf / "certs" / f)
    data, logs = (home / "data").as_posix(), (home / "logs").as_posix()
    (conf / "opensearch.yml").write_text(f"""network.host: "0.0.0.0"
node.name: "wazuh.indexer"
cluster.name: "wazuh-cluster"
path.data: "{data}"
path.logs: "{logs}"
discovery.type: single-node
compatibility.override_main_response_version: true
plugins.security.ssl.http.pemcert_filepath: certs/indexer.pem
plugins.security.ssl.http.pemkey_filepath: certs/indexer-key.pem
plugins.security.ssl.http.pemtrustedcas_filepath: certs/root-ca.pem
plugins.security.ssl.transport.pemcert_filepath: certs/indexer.pem
plugins.security.ssl.transport.pemkey_filepath: certs/indexer-key.pem
plugins.security.ssl.transport.pemtrustedcas_filepath: certs/root-ca.pem
plugins.security.ssl.http.enabled: true
plugins.security.ssl.transport.enforce_hostname_verification: false
plugins.security.ssl.transport.resolve_hostname: false
plugins.security.authcz.admin_dn:
- "CN=admin,OU=Wazuh,O=Wazuh,L=California,C=US"
plugins.security.nodes_dn:
- "CN=wazuh.indexer,OU=Wazuh,O=Wazuh,L=California,C=US"
plugins.security.restapi.roles_enabled:
- "all_access"
- "security_rest_api_access"
plugins.security.system_indices.enabled: true
plugins.security.allow_default_init_securityindex: true
cluster.routing.allocation.disk.threshold_enabled: false
""", encoding="utf-8")
    env = {**os.environ, "OPENSEARCH_JAVA_HOME": str(home / "jdk"), "JAVA_HOME": str(home / "jdk"),
           "OPENSEARCH_JAVA_OPTS": "-Xms1g -Xmx1g"}
    tools = home / "plugins" / "opensearch-security" / "tools"
    code, out = run(["cmd", "/c", str(tools / "hash.bat"), "-p", password], 300, env=env)
    hashed = next((l.strip() for l in reversed(out.splitlines()) if l.strip().startswith("$2")), "")
    # The hash stays out of the output too
    if not check("w: the indexer admin's password is hashed for OpenSearch", bool(hashed), "" if hashed else mask(out)[-200:]):
        return False
    (conf / "opensearch-security" / "internal_users.yml").write_text(f"""_meta:
  type: "internalusers"
  config_version: 2

admin:
  hash: "{hashed}"
  reserved: true
  backend_roles:
  - "admin"
  description: "Admin of the e2e run"
""", encoding="utf-8")
    log = open(OUT / "opensearch-stdout.log", "w", encoding="utf-8", errors="replace")
    proc = subprocess.Popen(["cmd", "/c", str(home / "bin" / "opensearch.bat")], cwd=str(home), env=env, stdout=log, stderr=subprocess.STDOUT,
                            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    OPENSEARCH["proc"], OPENSEARCH["home"] = proc, home
    ctx = ssl.create_default_context(cafile=str(folder / "root-ca.pem"))

    def answers(auth=None):
        req = urllib.request.Request("https://127.0.0.1:9200/_cluster/health")
        if auth:
            req.add_header("Authorization", "Basic " + base64.b64encode(f"admin:{auth}".encode()).decode())
        try:
            with urllib.request.urlopen(req, context=ctx, timeout=20) as resp:
                return resp.status
        except urllib.error.HTTPError as e:
            return e.code
        except Exception:  # noqa: BLE001
            return 0
    port = wait_for(lambda: answers() in (200, 401, 503), 600, 5)
    if not check("w: OpenSearch answers on port 9200 over https", bool(port), (OUT / "opensearch-stdout.log").read_text(errors="replace")[-400:]):
        return False
    code, out = run(["cmd", "/c", str(tools / "securityadmin.bat"), "-cd", str(conf / "opensearch-security"), "-nhnv", "-icl",
                     "-cacert", str(conf / "certs" / "root-ca.pem"), "-cert", str(conf / "certs" / "admin.pem"),
                     "-key", str(conf / "certs" / "admin-key.pem"), "-h", "127.0.0.1", "-p", "9200"], 600, env=env)
    info("w: securityadmin", f"exit {code} {mask(out).strip()[-200:]}")
    signed_in = wait_for(lambda: answers(password) == 200, 300, 5)
    return check("w: the indexer's admin of the run signs in", bool(signed_in), answers(password))


def wsl_wazuh_stack_down():
    for name, path in (("wazuh-manager-ossec.log", "/var/ossec/logs/ossec.log"), ("filebeat.log", "/var/log/filebeat/filebeat")):
        code, out = wsl(f"tail -n 3000 {path} 2>/dev/null || true", 300)
        (OUT / name).write_text(mask(out), encoding="utf-8")
    home = OPENSEARCH.get("home")
    if home:
        try:
            text = (home / "logs" / "wazuh-cluster.log").read_text(encoding="utf-8", errors="replace")
            (OUT / "opensearch.log").write_text(mask(text[-200000:]), encoding="utf-8")
        except OSError:
            pass
    if OPENSEARCH.get("proc"):
        kill_tree(OPENSEARCH["proc"].pid)
    # The manager and Filebeat are left running: wazuh-control stop hangs
    # under WSL1 on GitHub's runners; the job's end takes the distribution


def win_desktop_join(c, invite):
    """j: NeoDesk Desktop of desktop_run (a non-publishing build of the
    client's main) installs and joins the console by the invite."""
    setups = sorted(Path(os.environ.get("RUN_DESKTOP", "")).glob("neodesk-*.exe")) if os.environ.get("RUN_DESKTOP") else []
    if not check("j: the Desktop of desktop_run is there", bool(setups), os.environ.get("RUN_DESKTOP")):
        return None, None
    exit_code, out = run([str(setups[0]), "--silent-install"], 420)
    info("j: its setup file --silent-install", f"{setups[0].name} exit {exit_code} {out[-200:]}")
    folder = PF / "NeoDesk Desktop"
    check("j: NeoDesk Desktop installs with its service",
          bool(wait_for(lambda: service("NeoDesk Desktop") == "Running", 90, 3)) and (folder / "neodesk.exe").exists(),
          f"service {service('NeoDesk Desktop')}")
    time.sleep(8)
    device_id = cli(folder, "--get-id")
    exit_code, out = run([str(folder / "neodesk.exe"), "--join", invite["link"]], 180)
    info("j: neodesk.exe --join <invite link>", f"exit {exit_code} {out.strip()[-300:]}")
    listed = wait_for(lambda: device_listed(c, device_id), 120, 3)
    check("j: the computer shows up in the console's device list", bool(listed), f"ID {device_id} {short(listed)}")
    online_now = wait_for(lambda: (peer(device_id) or {}).get("live_online") is True, 120, 3)
    check("j: the server sees it online", bool(online_now), short(peer(device_id), ("id", "live_online", "version")))
    return folder, (device_id if listed else None)


def win_audit_switch(lines):
    """The audit_changed lines of lines, as (old, new)."""
    return [((l["neodesk"].get("change") or {}).get("old"), (l["neodesk"].get("change") or {}).get("new"))
            for l in lines if audit_type(l) == "client.audit_changed"]


def manager_alert(pos, agent_id, rules, seconds=120):
    """The first alert after byte pos of the manager's alerts.json on the
    agent with one of the rules, or None."""
    want = {str(r) for r in rules}

    def found():
        for line in wazuh_manager_sh(f"tail -c +{pos + 1} /var/ossec/logs/alerts/alerts.json", 60)[1].splitlines():
            try:
                a = json.loads(line)
            except ValueError:
                continue
            if (a.get("agent") or {}).get("id") == agent_id and (a.get("rule") or {}).get("id") in want:
                return a
        return None
    return wait_for(found, seconds, 5)


def security_tab_alert(c, device_id, conn, rule_id, seconds=420):
    """The device's imported alert of the rule, as the Security tab reads
    it (GET /api/devices/{id}/wazuh/alerts), asking for a poll each round."""
    def found():
        c.json("POST", f"/api/integrations/wazuh/connections/{conn}/alert-import/poll", {})
        _, answer = c.json("GET", f"/api/devices/{device_id}/wazuh/alerts")
        for a in (answer.get("data") or {}).get("alerts") or []:
            if str(a.get("rule_id")) == str(rule_id):
                return a
        return None
    return wait_for(found, seconds, 20)


def win_session(device_id, password, label, mark):
    """A Viewer session to the computer; the audit lines it wrote after
    line mark, and the Viewer's report."""
    report = viewer_session(device_id, password, label)
    wait_for(lambda: [l for l in audit_lines()[mark:] if audit_type(l) == "client.session.started"], 60, 3)
    new = audit_lines()[mark:]
    info(f"{label}: the audit lines after it", [audit_type(l) for l in new])
    return report, new


def win_desktop_wazuh(c, invite):
    """w: the device audit file with the real app on Windows (neodeskapp/neodesk#988,
    #990, #994, #1000): NeoDesk Desktop of the client's main joins a server
    of neodesk's main; a Wazuh manager, indexer and Filebeat under WSL1;
    the content pack through the console; the Wazuh agent installed by
    NeoDesk; the device audit file switched on from the connection; a
    Viewer session that gets in raises the session rule on the device's own
    agent, which NeoDesk imports and shows on the device's Security tab;
    with neodesk-servers kept without this server, the next session raises
    the unknown-server rule. In mode switch-off the connection's switch
    stays off: the checks after it fail, as they must."""
    folder, device_id = win_desktop_join(c, invite)
    if not device_id:
        return
    address = runner_address()
    env = wsl_wazuh_stack_up(address)
    if not env:
        return
    try:
        status, made = c.json("POST", "/api/integrations/wazuh/connections",
                              {"name": "E2E Wazuh", "api_url": env["WAZUH_API_URL"], "indexer_url": env["WAZUH_INDEXER_URL"],
                               "ca_certs": env["CA"], "sync": {"agents": True}, "min_level": 3})
        made = made.get("data") or made
        conn = made.get("id") or ""
        check("w: a connection to the Wazuh in the run with its indexer, the agents sync on", status in (200, 201) and conn,
              f"HTTP {status} {made.get('code')} {made.get('error')}")
        status, setup = c.json("POST", f"/api/integrations/wazuh/connections/{conn}/setup",
                               {"api_user": env["WAZUH_API_ADMIN_USER"], "api_password": env["WAZUH_API_ADMIN_PASSWORD"],
                                "indexer_user": env["WAZUH_INDEXER_ADMIN_USER"], "indexer_password": env["WAZUH_INDEXER_ADMIN_PASSWORD"]},
                               timeout=300)
        if not check("w: NeoDesk's setup makes its own users and roles in the API and the indexer", status == 200 and (setup.get("data") or {}).get("ok"),
                     f"HTTP {status} {setup.get('code')} {json.dumps(setup.get('data') or {})[:300]}"):
            return
        wz = WazuhAdmin(env)

        # The pack through the console; the lists it names are declared as
        # an admin does, and the second install loads them (a reload, 4.13+)
        st = pack_install(c, conn, "w: the pack's first install")
        missing = (st.get("installed") or {}).get("missing_lists") or []
        if missing:
            script = ["conf=/var/ossec/etc/ossec.conf"]
            for n in missing:
                script.append(f"[ -e {LINUX_AUDIT_LISTS}/{n} ] || install -o wazuh -g wazuh -m 0660 /dev/null {LINUX_AUDIT_LISTS}/{n}")
                script.append(f"grep -qF '<list>etc/lists/{n}</list>' $conf || "
                              f"sed -i 's|<rule_dir>etc/rules</rule_dir>|<rule_dir>etc/rules</rule_dir>\\n    <list>etc/lists/{n}</list>|' $conf")
            code, out = wazuh_manager_sh("\n".join(script), 300)
            check("w: the admin declares the pack's lists", code == 0, out.strip()[-300:])
            st = pack_install(c, conn, "w: the pack's second install")
        run_ = st.get("run") or {}
        installed = st.get("installed") or {}
        if not check("w: the whole pack is on the manager", run_.get("result") in ("installed", "unchanged") and not installed.get("partial")
                     and not installed.get("missing_lists"), f"{run_.get('result')} partial {installed.get('partial')}"):
            return
        base = int(st.get("base_rule_id") or installed.get("base_rule_id") or 0)

        # The agent, installed through NeoDesk
        final, started = wazuh_install(c, device_id, conn, address, "w: the agent through NeoDesk", lambda s: remember_key(wz, s["agent_id"]))
        agent_id = started.get("agent_id", "")
        if not check("w: NeoDesk installs the agent on NeoDesk Desktop", bool(agent_id) and final.get("state") in ("installed", "connected"),
                     f"{final.get('state')} {final.get('code')} {final.get('message')}"):
            return
        remember_key(wz, agent_id)
        connected = synced_state(c, device_id, conn, "connected")
        check("w: Wazuh's sync shows the agent connected", bool(connected), wazuh_state(c, device_id, conn).get("state"))
        conf, block = block_of()
        check("w: NeoDesk's block in the agent's configuration reads the device audit file",
              f"<location>{AUDIT_FILE}</location>" in block or "device-audit.json</location>" in block, block[-400:])

        # NeoDesk imports the manager's alerts from the indexer, from level 3
        status, imp = c.json("PATCH", f"/api/integrations/wazuh/connections/{conn}/alert-import",
                             {"enabled": True, "min_level": 3, "backfill_hours": 1})
        check("w: the alert import is on from level 3", status == 200, f"HTTP {status} {imp.get('code')} {imp.get('error')}")

        # The device's own setting off: what is on from here comes from the server
        info("w: neodesk.exe --option nd-audit-file N", cli(folder, "--option", "nd-audit-file", "N"))
        time.sleep(10)
        mark = len(audit_lines())
        if MODE == "switch-off":
            info("w: mode switch-off: the connection's audit file switch stays off; the checks after it must fail")
        else:
            status, answer = c.json("PATCH", f"/api/integrations/wazuh/connections/{conn}", {"audit_file": True})
            check("w: the connection's switch for the device audit file goes on", status == 200 and (answer.get("data") or {}).get("audit_file") is True,
                  f"HTTP {status} {answer.get('code')}")
        on = wait_for(lambda: ("off", "on") in win_audit_switch(audit_lines()[mark:]), 300, 5)
        check("w: NeoDesk Desktop, whose agent NeoDesk installed, switches the file on from the server", bool(on),
              win_audit_switch(audit_lines()[mark:]))

        # A Viewer session that gets in
        password = f"Nd-e2e-{random.randrange(10**6, 10**7)}"
        info("w: neodesk.exe --password", cli(folder, "--password", password))
        pos, mark = alerts_size(), len(audit_lines())
        report, new = win_session(device_id, password, "wazuh-session-1", mark)
        check("w: the Viewer gets in and shows the computer's screen", bool(report.get("frame")), report.get("notes", [])[-3:])
        started_lines = [l for l in new if audit_type(l) == "client.session.started"]
        if check("w: the session's start is in the device audit file", bool(started_lines), [audit_type(l) for l in new]):
            session = started_lines[0]["neodesk"].get("session") or {}
            info("w: the session's line", {k: session.get(k) for k in ("route", "rendezvous_server", "relay_server", "kind", "auth")})
        check("w: no audit line holds the password", password not in audit_text())
        rule = base + (916 if started_lines and (started_lines[0]["neodesk"].get("session") or {}).get("route") == "direct" else 94)
        alert = manager_alert(pos, agent_id, [rule])
        check(f"w: the manager raises rule {rule} on the device's own agent {agent_id}, from the audit file through the device decoder",
              bool(alert) and (alert.get("decoder") or {}).get("name") == "neodesk-device" and "device-audit.json" in alert.get("location", ""),
              f"{(alert.get('decoder') or {}).get('name')} {alert.get('location')}" if alert else f"no alert of {rule} on {agent_id}")
        shown = security_tab_alert(c, device_id, conn, rule)
        check(f"w: NeoDesk imports it and shows rule {rule} on the device's Security tab", bool(shown),
              {k: (shown or {}).get(k) for k in ("rule_id", "level", "agent_id", "device_id", "description")})

        # neodesk-servers kept with another server only: the next session
        # came through an ID server that isn't in it
        code, out = wazuh_manager_sh(f"printf 'neodesk:maintained\\ndesk.example.com:server\\n' > {LINUX_AUDIT_LISTS}/neodesk-servers && "
                                     f"rm -f {LINUX_AUDIT_LISTS}/neodesk-servers.cdb")
        reloaded = False
        try:
            reloaded = code == 0 and wz.call("PUT", "/manager/analysisd/reload").get("error") == 0
        except Exception as e:  # noqa: BLE001
            info("w: analysisd reload", str(e)[:200])
        if check("w: the admin keeps neodesk-servers with another ID server only, and analysisd reloads", reloaded, out.strip()[-200:]):
            time.sleep(15)
            pos, mark = alerts_size(), len(audit_lines())
            report, new = win_session(device_id, password, "wazuh-session-2", mark)
            started_lines = [l for l in new if audit_type(l) == "client.session.started"]
            if check("w: the second session gets in and its start is in the device audit file", bool(report.get("frame")) and bool(started_lines),
                     [audit_type(l) for l in new]):
                session = started_lines[0]["neodesk"].get("session") or {}
                info("w: the second session's line", {k: session.get(k) for k in ("route", "rendezvous_server", "relay_server")})
            route = (started_lines[0]["neodesk"].get("session") or {}).get("route") if started_lines else ""
            rules = [base + 917] if route == "direct" else [base + 908, base + 909]
            alert = manager_alert(pos, agent_id, rules)
            got = (alert.get("rule") or {}) if alert else {}
            check(f"w: the manager raises the unknown-server rule ({'/'.join(map(str, rules))}) on the same agent, with T1219",
                  bool(alert) and "T1219" in ((got.get("mitre") or {}).get("id") or []),
                  f"rule {got.get('id')} level {got.get('level')} hosts {json.dumps((alert or {}).get('data', {}).get('neodesk_hosts'))}"
                  if alert else f"no alert of {rules} on {agent_id}")
            if alert:
                shown = security_tab_alert(c, device_id, conn, got.get("id"))
                check(f"w: NeoDesk shows rule {got.get('id')} on the device's Security tab", bool(shown),
                      {k: (shown or {}).get(k) for k in ("rule_id", "level", "agent_id", "device_id")})

        answers = json.dumps(wazuh_states(c, device_id)) + json.dumps(c.json("GET", f"/api/devices/{device_id}/wazuh/alerts")[1])
        check("w: the agent's key and the indexer's password are in no answer of the console", not holds_secret(answers.encode()))
    finally:
        try:
            shutil.copy(AGENT_WIN / "ossec.log", OUT / "wazuh-agent-ossec.log")
        except OSError:
            pass
        wsl_wazuh_stack_down()


# --- the run -------------------------------------------------------------


# --- device response actions (neodeskapp/neodesk-client#273) ------------

RESPONSE_TARGET = 10  # seconds from the API call to the device's result
OUTSIDE_ADDR6 = "2606:4700:4700::1111"


def open_outside(addr, port=80):
    """A TCP connection to a host outside every allow list, opened now;
    None when it doesn't open (no IPv6 on the runner)."""
    import socket
    family = socket.AF_INET6 if ":" in addr else socket.AF_INET
    s = socket.socket(family, socket.SOCK_STREAM)
    s.settimeout(6)
    try:
        s.connect((addr, port))
        return s
    except OSError:
        s.close()
        return None


def exchange(sock, timeout=4):
    """Sends a request on the connection and reads its answer whole (the
    head of a HEAD request): "answer", "closed" for an orderly close by
    the far end, "reset", or "timeout" when nothing comes."""
    import socket
    sock.settimeout(timeout)
    try:
        sock.sendall(b"HEAD / HTTP/1.1\r\nHost: one.one.one.one\r\nConnection: keep-alive\r\n\r\n")
        got = b""
        while b"\r\n\r\n" not in got:
            chunk = sock.recv(4096)
            if not chunk:
                return "closed" if not got else "answer"
            got += chunk
        return "answer"
    except socket.timeout:
        return "timeout"
    except (ConnectionResetError, ConnectionAbortedError):
        return "reset"
    except OSError as err:
        # WinError 10060/10053/10054 and their kin: the firewall dropped it
        return "timeout" if "timed out" in str(err).lower() else "reset"


def runner_address():
    """This runner's own IPv4 address on its network (not loopback)."""
    import socket
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("192.0.2.1", 9))  # no packet goes out
        return probe.getsockname()[0]
    finally:
        probe.close()
ND_NS = "ndiso"
ND_NS_HOST = "10.231.0.1"
ND_NS_DEVICE = "10.231.0.2"
# Hosts outside every allow list: an address and a name
OUTSIDE_ADDR = "1.1.1.1"
OUTSIDE_NAME = "example.com"


RESPONSE_TOKEN = {"token": ""}


def api_json(method, path, body=None):
    """A call of the server's own API (port 21114) as the admin, where the
    response routes are."""
    for _ in range(2):
        if not RESPONSE_TOKEN["token"]:
            RESPONSE_TOKEN["token"] = api_token()
        status, answer = fetch_json(API + path, method=method, body=body,
                                    headers={"Authorization": f"Bearer {RESPONSE_TOKEN['token']}"})
        if status != 401:
            return status, answer
        RESPONSE_TOKEN["token"] = ""
    return status, answer


def response_state(c, device_id):
    status, answer = api_json("GET", f"/api/peers/{device_id}/response")
    return answer if status == 200 else {}


def response_post(c, device_id, body):
    """POST an action; (HTTP status, answer, time of the call)."""
    t0 = time.time()
    status, answer = api_json("POST", f"/api/peers/{device_id}/response", body)
    return status, answer, t0


def response_action(c, device_id, action_id):
    for a in response_state(c, device_id).get("actions") or []:
        if a.get("action_id") == action_id:
            return a
    return None


FINAL = ("done", "refused", "failed", "timeout", "expired", "withdrawn", "superseded")


def response_wait(c, device_id, action_id, statuses=FINAL, seconds=90, every=0.5):
    """The action once its status is one of `statuses`, and the seconds it
    took from now."""
    t0 = time.time()
    found = wait_for(lambda: (lambda a: a if a and a.get("status") in statuses else None)(
        response_action(c, device_id, action_id)), seconds, every)
    return found, time.time() - t0


def response_run(c, device_id, label, body, statuses=FINAL, seconds=90):
    """Takes an action through the API and waits for the device's result.
    Returns the action as the server keeps it, or None."""
    status, answer, t0 = response_post(c, device_id, body)
    action = answer.get("action") or {}
    if not check(f"{label}: the API takes it", status == 202 and action.get("action_id"), f"HTTP {status} {json.dumps(answer)[:300]}"):
        return None
    found, _ = response_wait(c, device_id, action["action_id"], statuses, seconds)
    took = time.time() - t0
    info(f"{label}: the device's result", f"{json.dumps(found)[:600]} after {took:.1f} s")
    return dict(found or {}, took=took)


def report_of(c, device_id):
    return ((response_state(c, device_id).get("state") or {}).get("report")) or {}


def local_release_seen(c, device_id):
    """The device's report says released_by local_admin, or the server
    recorded that report: the field lasts only until the device applies the
    server's next revision, which the server sends at once."""
    report = report_of(c, device_id) or {}
    if report.get("released_by") == "local_admin":
        return report
    # The server writes it to the console's audit log
    _, answer = c.json("GET", "/api/settings/audit?limit=200")
    for row in (answer or {}).get("data") or []:
        text = json.dumps(row)
        if device_id in text and "released_by=local_admin" in text:
            return row
    return None


def report_wait(c, device_id, test, seconds=90, every=1):
    return wait_for(lambda: (lambda r: r if r and test(r) else None)(report_of(c, device_id)), seconds, every)


def response_capabilities(c, device_id, want, prefix):
    """The server's view of what the device listed: `want` maps each
    member of the answer's capabilities to the value it must have."""
    caps = wait_for(lambda: (lambda s: s.get("capabilities") if (s.get("capabilities") or {}).get("nudge") else None)(
        response_state(c, device_id)), 150, 3) or {}
    info(f"{prefix}: what the server says the device can do", caps)
    for key, value in want.items():
        check(f"{prefix}: capabilities: {key} is {value}", caps.get(key) == value, caps)


def held_session(device_id, password, label):
    """A Viewer session to the device, held open in the background: the
    report's holder and the thread, once the session is up; (None, None)
    when it doesn't come up."""
    pw = WORK / f"{label}-device-password"
    pw.write_text(password, encoding="utf-8")
    up = WORK / f"{label}-up"
    up.unlink(missing_ok=True)
    holder = {}
    env = dict(os.environ, VIEWER_HOLD_FILE=str(up), VIEWER_HOLD_SECONDS="90")

    def go():
        code, out = run([sys.executable, str(HERE / "viewer.py"), CONSOLE, "admin", str(WORK / "admin-password"),
                         str(device_id), str(pw), str(OUT), label], 420, env=env)
        try:
            holder["report"] = json.loads(out.strip().splitlines()[-1])
        except (ValueError, IndexError):
            holder["report"] = {"notes": [out[-400:]]}
    t = threading.Thread(target=go, daemon=True)
    t.start()
    if wait_for(lambda: up.exists() or not t.is_alive(), 240, 2) and up.exists():
        return holder, t
    t.join(30)
    info(f"{label}: the session didn't come up", holder.get("report"))
    return None, None


def response_one_shots(c, device_id, prefix, message, set_password):
    """End sessions with a session open, and the message where the device
    shows it, else refused at once by the server. `set_password` gives the
    device a password for the Viewer."""
    password = f"Nd-e2e-{random.randrange(10**8, 10**9)}"
    remember_secret(password)
    set_password(password)
    holder, viewer = held_session(device_id, password, "response-session")
    # NeoDesk Headless takes shell and file sessions; the Viewer opens a
    # remote-desktop session, which Headless doesn't keep. What it proves
    # here is the refusal path; ending a running session is in the
    # client's own tests and the desktop parts
    # held_session's holder fills only when the Viewer ends; the thread says
    # whether the session came up
    info(f"{prefix}: a Viewer session to the device", "open" if viewer is not None else "not open")
    ended = response_run(c, device_id, f"{prefix}: end sessions", {"action": "end_sessions"})
    data = {}
    if ended:
        data = (ended.get("result") or {}).get("data") or ended.get("result") or {}
        check(f"{prefix}: end sessions is done", ended.get("status") == "done", ended)
        info(f"{prefix}: end sessions ended", data)
        check(f"{prefix}: end sessions: from the API call to the result in under {RESPONSE_TARGET} s (the nudge)",
              ended["took"] < RESPONSE_TARGET, f"{ended['took']:.1f} s")
    after = ""
    if viewer:
        viewer.join(150)
        report = holder.get("report") or {}
        after = str(report.get("after_end") or report.get("notes") or "")
        info(f"{prefix}: the Viewer's session at the end", after)
    if WINDOWS:
        # Headless on Windows keeps the Viewer's remote session: it must end
        check(f"{prefix}: end sessions ended the Viewer's remote session",
              (data.get("ended") or 0) >= 1 and "remote" in (data.get("kinds") or []), data)
        check(f"{prefix}: the Viewer says its session ended", re.search(r"\bended\b", after, re.I) is not None, after[:300])
    # Sent again under the same action the device answers from its ledger:
    # the server counts it once (the server's own tests cover the resend)
    if message is None:
        status, answer, _ = response_post(c, device_id, {"action": "message", "title": "Notice", "text": "Hello"})
        check(f"{prefix}: a message to a device that can't show it is refused at once (capability_missing)",
              status == 409 and answer.get("error") == "capability_missing", f"HTTP {status} {answer}")
    else:
        message()
    return password


def blocked_session(device_id, password, prefix):
    """A new Viewer session while the device's IT blocks new sessions: it
    doesn't come up, and the page says it is blocked."""
    report = viewer_session(device_id, password, "response-blocked")
    text = " ".join([str(report.get("text", ""))] + [str(n) for n in report.get("notes", [])])
    check(f"{prefix}: blocked: a new session doesn't come up", not report.get("frame") and not report.get("connected"),
          report.get("notes"))
    check(f"{prefix}: blocked: the caller is told the sessions are blocked", re.search(r"blocked", text, re.I) is not None,
          text[:400])


def linux_ns_password(password):
    """The device's password for the Viewer, through a root-only file: no
    secret on a sudo command line."""
    path = WORK / "ns-password"
    path.write_text(password, encoding="utf-8")
    sh(f"sudo install -m 0600 -o root '{path}' /root/.nd-e2e-pw && rm -f '{path}'", 30)
    linux_ns('neodesk --password "$(cat /root/.nd-e2e-pw)"; rm -f /root/.nd-e2e-pw', 60)


def linux_ns(script, timeout=120):
    """Runs `script` as root in the device's network namespace."""
    return sh(f"sudo ip netns exec {ND_NS} bash -c {shlex.quote(script)}", timeout)


def linux_ns_up():
    """A network namespace for the device with its own firewall, reaching
    this runner at ND_NS_HOST and the internet through NAT. Nothing of the
    isolation can reach the runner's own firewall."""
    # nftables, the tool the device prefers (its iptables chains are tested
    # in the client's own tests)
    sh("sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq nftables >/dev/null", 300)
    code, out = sh(f"""set -e
sudo ip netns add {ND_NS}
sudo ip link add nd-host type veth peer name nd-dev
sudo ip link set nd-dev netns {ND_NS}
sudo ip addr add {ND_NS_HOST}/24 dev nd-host
sudo ip link set nd-host up
sudo ip netns exec {ND_NS} ip addr add {ND_NS_DEVICE}/24 dev nd-dev
sudo ip netns exec {ND_NS} ip link set nd-dev up
sudo ip netns exec {ND_NS} ip link set lo up
sudo ip netns exec {ND_NS} ip route add default via {ND_NS_HOST}
sudo sysctl -qw net.ipv4.ip_forward=1
sudo iptables -t nat -A POSTROUTING -s {ND_NS_DEVICE}/32 -j MASQUERADE -m comment --comment nd-response-e2e
sudo iptables -I FORWARD 1 -s {ND_NS_DEVICE}/32 -j ACCEPT -m comment --comment nd-response-e2e
sudo iptables -I FORWARD 1 -d {ND_NS_DEVICE}/32 -j ACCEPT -m comment --comment nd-response-e2e
# The namespace's own resolver: the runner's upstream, not its 127.0.0.53
up=$(awk '/^nameserver/ {{print $2; exit}}' /run/systemd/resolve/resolv.conf 2>/dev/null || true)
sudo mkdir -p /etc/netns/{ND_NS}
echo "nameserver ${{up:-168.63.129.16}}" | sudo tee /etc/netns/{ND_NS}/resolv.conf >/dev/null
""", 120)
    check("i: the device's network namespace is up", code == 0, out.strip()[-400:])
    return code == 0


def linux_ns_down():
    """Takes the namespace away with everything in it, the device's rules
    too. Runs whatever happened before."""
    sh(f"""sudo ip netns pids {ND_NS} 2>/dev/null | xargs -r sudo kill -9
sudo ip netns del {ND_NS} 2>/dev/null
sudo ip link del nd-host 2>/dev/null
while sudo iptables -t nat -D POSTROUTING -s {ND_NS_DEVICE}/32 -j MASQUERADE -m comment --comment nd-response-e2e 2>/dev/null; do :; done
while sudo iptables -D FORWARD -s {ND_NS_DEVICE}/32 -j ACCEPT -m comment --comment nd-response-e2e 2>/dev/null; do :; done
while sudo iptables -D FORWARD -d {ND_NS_DEVICE}/32 -j ACCEPT -m comment --comment nd-response-e2e 2>/dev/null; do :; done
sudo rm -rf /etc/netns/{ND_NS}
sudo systemctl stop neodesk 2>/dev/null
sudo systemctl stop neodesk-isolation 2>/dev/null
sudo rm -f {NS_DROPIN} {NS_DROPIN_BOOT}
sudo systemctl daemon-reload
true""", 60)
    # The runner itself was never isolated: nothing of NeoDesk's is in its
    # firewall
    _, tables = sh("sudo nft list tables 2>/dev/null; sudo iptables -S 2>/dev/null | grep -c NEODESK_ISO || true")
    check("i: the runner's own firewall has nothing of the isolation", "neodesk_isolation" not in tables and tables.strip().endswith("0"), tables.strip()[-300:])


NS_DROPIN = "/etc/systemd/system/neodesk.service.d/e2e-netns.conf"
# The boot unit loads the saved rules: in the device's namespace too, never
# into the runner's own network
NS_DROPIN_BOOT = "/etc/systemd/system/neodesk-isolation.service.d/e2e-netns.conf"
BOOT_DIR = "/var/lib/neodesk-isolation"
BOOT_SCRIPT = BOOT_DIR + "/isolation.nft"


def linux_headless_ns(c):
    """k: NeoDesk Headless of desktop_run, its service in the network
    namespace from its first start (systemd's NetworkNamespacePath), enrolled
    from there with the server's address on the runner's side of the
    namespace. Nothing of the device runs in the runner's own network."""
    if not linux_ns_up():
        return None
    for dropin in (NS_DROPIN, NS_DROPIN_BOOT):
        sh(f"sudo mkdir -p {Path(dropin).parent} && printf '[Service]\\nNetworkNamespacePath=/run/netns/{ND_NS}\\n' | sudo tee {dropin} >/dev/null", 60)
    sh("sudo systemctl daemon-reload", 60)
    folder = Path(os.environ.get("RUN_HEADLESS", "run-headless"))
    deb = next(iter(sorted(folder.glob("*amd64.deb")) or sorted(folder.glob("*.deb"))), None)
    check("k: the Headless build's deb is there", bool(deb), str(folder))
    if not deb:
        return None
    code, out = sh(f"sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq '{deb}'", 900)
    check("k: NeoDesk Headless installs with its service", code == 0 and sh("systemctl is-active neodesk")[1].strip() == "active", out.strip()[-300:])
    pid = sh("systemctl show -p MainPID --value neodesk")[1].strip()
    same = sh(f"sudo readlink /proc/{pid}/ns/net; sudo ip netns exec {ND_NS} readlink /proc/self/ns/net")[1].split()
    check("k: the service runs in the device's namespace", len(same) == 2 and same[0] == same[1], same)
    status, made = c.json("POST", "/api/panel/tokens", {"name": "e2e headless"})
    token = made.get("token") or (made.get("data") or {}).get("token") or ""
    remember_secret(token)
    api = f"http://{ND_NS_HOST}:21114"
    # The token through a root-only file: no secret on a sudo command line
    tfile = WORK / "ns-token"
    tfile.write_text(token, encoding="utf-8")
    sh(f"sudo install -m 0600 -o root '{tfile}' /root/.nd-e2e-token && rm -f '{tfile}'", 30)
    code, out = linux_ns(f"neodesk --enroll --server {ND_NS_HOST} --key '{server_key()}' --token \"$(cat /root/.nd-e2e-token)\" --api '{api}'; "
                         "rc=$?; rm -f /root/.nd-e2e-token; exit $rc", 120)
    info("k: neodesk --enroll in the namespace", f"exit {code} {out.replace(token, '<token>').strip()[-300:]}")

    def headless_id():
        lines = linux_ns("neodesk --get-id")[1].strip().splitlines()
        found = lines[-1].strip() if lines else ""
        return found if re.fullmatch(r"\d{6,}", found) else None
    device_id = wait_for(headless_id, 60, 3) or ""
    listed = wait_for(lambda: device_listed(c, device_id), 150, 5) if device_id else None
    check("k: Headless is in the console's device list, enrolled by its token", bool(listed), f"ID {device_id} {short(listed)}")
    return device_id if listed else None


def ns_reaches(target, timeout=6):
    """Whether a TCP connection from the device's namespace to target
    (host:port) opens."""
    host, port = target.rsplit(":", 1)
    code, _ = linux_ns(f"timeout {timeout} bash -c 'exec 3<>/dev/tcp/{host}/{port}'", timeout + 5)
    return code == 0


def ns_has_connection(target):
    """Whether a process in the namespace talks to target (host:port) now
    or did a moment ago."""
    return target in linux_ns("ss -tan")[1]


def ns_resolves(name):
    code, out = linux_ns(f"getent ahostsv4 {name} | head -1", 20)
    return code == 0 and out.strip() != ""


def ns_table():
    return linux_ns("nft list table inet neodesk_isolation 2>/dev/null")[1]


def ns_cut(on):
    """The device can't reach the NeoDesk server (a table of the test's own
    in the namespace, before NeoDesk's), or can again."""
    if on:
        return linux_ns(f"nft -f - <<'EOF'\ntable inet e2e_cut {{\n\tchain out {{\n\t\ttype filter hook output priority filter - 20; policy accept;\n\t\tip daddr {ND_NS_HOST} drop\n\t}}\n}}\nEOF")[0] == 0
    return linux_ns("nft delete table inet e2e_cut 2>/dev/null; true")[0] == 0


def linux_response(c, device_id):
    """r: the response actions on NeoDesk Headless for Linux, each through
    the server's API, with the device in a network namespace of its own
    (linux_headless_ns): the runner itself is never isolated."""
    prefix = "r"
    response_capabilities(c, device_id, {"nudge": True, "end_sessions": "typed", "block_sessions": "device",
                                         "lock_screen": True, "isolate": True, "message": False}, prefix)
    password = response_one_shots(c, device_id, prefix, None, linux_ns_password)
    locked = response_run(c, device_id, f"{prefix}: lock the screen", {"action": "lock_screen"})
    if locked:
        # Nobody is signed in on a runner's desktop
        check(f"{prefix}: lock the screen with nobody signed in is refused no_user_session",
              locked.get("status") == "refused" and locked.get("code") == "no_user_session", locked)
        check(f"{prefix}: lock: result in under {RESPONSE_TARGET} s", locked["took"] < RESPONSE_TARGET, f"{locked['took']:.1f} s")
    # Block and allow again
    blocked = response_run(c, device_id, f"{prefix}: block new sessions", {"action": "block_sessions"}, ("done", "refused", "failed"))
    report = report_wait(c, device_id, lambda r: r.get("blocked") is True, 60)
    check(f"{prefix}: the device reports the block", bool(report) and report.get("blocked_since"), report)
    if blocked:
        check(f"{prefix}: block: the device's report in under {RESPONSE_TARGET} s", blocked["took"] < RESPONSE_TARGET, f"{blocked['took']:.1f} s")
    blocked_session(device_id, password, prefix)
    response_run(c, device_id, f"{prefix}: allow new sessions", {"action": "allow_sessions"}, ("done", "refused", "failed"))
    check(f"{prefix}: the device reports the block lifted", bool(report_wait(c, device_id, lambda r: r.get("blocked") is False, 60)))

    # The device audit file records the local release (switched on here)
    linux_ns("neodesk --option nd-audit-file Y", 60)

    # Isolation; the device runs in its own namespace
    check(f"{prefix}: before isolating, the namespace reaches the internet", ns_reaches(f"{OUTSIDE_ADDR}:443"))
    check(f"{prefix}: before isolating, the namespace resolves names", ns_resolves(OUTSIDE_NAME))
    check(f"{prefix}: the namespace reaches the NeoDesk server's API", ns_reaches(f"{ND_NS_HOST}:21114"))

    # Isolate: confirmed, outside blocked, server and names reachable
    iso = response_run(c, device_id, f"{prefix}: isolate", {"action": "isolate", "override_protected": True},
                       ("done", "refused", "failed"))
    if iso:
        check(f"{prefix}: isolate is done", iso.get("status") == "done", iso)
        check(f"{prefix}: isolate: from the API call to the device's report in under {RESPONSE_TARGET} s",
              iso["took"] < RESPONSE_TARGET, f"{iso['took']:.1f} s")
    table = ns_table()
    (OUT / "isolation-nftables.txt").write_text(table, encoding="utf-8")
    check(f"{prefix}: the namespace has NeoDesk's table, dropping the rest", "policy drop" in table, table[:400])
    check(f"{prefix}: isolated: a host outside the allow list can't be reached", not ns_reaches(f"{OUTSIDE_ADDR}:443"))
    check(f"{prefix}: isolated: the NeoDesk server stays reachable", ns_reaches(f"{ND_NS_HOST}:21114"))
    check(f"{prefix}: isolated: names resolve", ns_resolves(OUTSIDE_NAME))
    confirmed = report_wait(c, device_id, lambda r: r.get("isolated") and r.get("confirmed"), 150, 3)
    check(f"{prefix}: the device confirms the isolation with the next sealed answer", bool(confirmed), report_of(c, device_id))

    # A restart of the service: the table is gone as after a reboot and
    # comes back before the device connects
    sh("sudo systemctl stop neodesk", 60)
    linux_ns("nft delete table inet neodesk_isolation")
    check(f"{prefix}: with the service stopped and the table removed (a reboot), the namespace reaches the internet",
          ns_reaches(f"{OUTSIDE_ADDR}:443"))
    t0 = time.time()
    sh("sudo systemctl start neodesk", 60)
    back = wait_for(lambda: "policy drop" in ns_table(), 30, 0.5)
    check(f"{prefix}: after the restart the isolation is back at once", bool(back), f"{time.time() - t0:.1f} s")
    check(f"{prefix}: after the restart a host outside can't be reached", not ns_reaches(f"{OUTSIDE_ADDR}:443"))
    check(f"{prefix}: after the restart the device reports it isolated and confirmed",
          bool(report_wait(c, device_id, lambda r: r.get("isolated") and r.get("confirmed"), 150, 3)))

    # At boot: the oneshot unit loads the saved rules before the network.
    # A runner can't reboot; what stands in: the service stopped, the table
    # flushed, and the unit started alone (in the device's namespace)
    check(f"{prefix}: the saved rules are on disk for the next boot", sh(f"sudo test -s {BOOT_SCRIPT}")[0] == 0)
    unit = sh("systemctl is-enabled neodesk-isolation; systemctl show neodesk-isolation -p Before -p WantedBy --value")[1]
    check(f"{prefix}: the boot unit is enabled and runs before network-pre.target",
          unit.startswith("enabled") and "network-pre.target" in unit, unit.strip())
    sh("sudo systemctl stop neodesk", 60)
    linux_ns("nft delete table inet neodesk_isolation")
    check(f"{prefix}: with the service stopped and the table flushed, the namespace reaches the internet",
          ns_reaches(f"{OUTSIDE_ADDR}:443"))
    code, out = sh("sudo systemctl restart neodesk-isolation", 60)
    check(f"{prefix}: the boot unit alone puts the isolation back", code == 0 and "policy drop" in ns_table(), out.strip()[-200:])
    check(f"{prefix}: ... and a host outside can't be reached", not ns_reaches(f"{OUTSIDE_ADDR}:443"))
    check(f"{prefix}: ... in the device's namespace only, not on the runner",
          "neodesk_isolation" not in sh("sudo nft list tables")[1])
    sh("sudo systemctl start neodesk", 60)
    check(f"{prefix}: the service takes over and reports it isolated",
          bool(report_wait(c, device_id, lambda r: r.get("isolated") and r.get("confirmed"), 150, 3)))
    rights = sh(f"sudo stat -c '%U %a' {BOOT_DIR} {BOOT_SCRIPT}")[1].split()
    check(f"{prefix}: the boot script's folder and the script are root's alone", rights == ["root", "700", "root", "600"], rights)

    # A flush of the ruleset (`systemctl reload nftables`) takes NeoDesk's
    # table away: the device puts it back at its next tick
    linux_ns("nft flush ruleset")
    back = wait_for(lambda: "policy drop" in ns_table(), 45, 3)
    check(f"{prefix}: after a flush of the ruleset the table is back within 45 s", bool(back))
    check(f"{prefix}: ... and a host outside can't be reached", not ns_reaches(f"{OUTSIDE_ADDR}:443"))
    check(f"{prefix}: ... and the device still reports it isolated",
          bool(report_wait(c, device_id, lambda r: r.get("isolated") and r.get("confirmed"), 60, 3)))

    # Confirmed, then the server goes away: it holds past 10 minutes
    ns_cut(True)
    info(f"{prefix}: the NeoDesk server is cut off from the device for 10.5 minutes")
    time.sleep(630)
    check(f"{prefix}: a confirmed isolation holds while the server is away", "policy drop" in ns_table())
    check(f"{prefix}: ... and a host outside still can't be reached", not ns_reaches(f"{OUTSIDE_ADDR}:443"))
    ns_cut(False)
    released = response_run(c, device_id, f"{prefix}: release the isolation", {"action": "release"}, ("done", "refused", "failed"), 120)
    gone = wait_for(lambda: "neodesk_isolation" not in ns_table() and "policy drop" not in ns_table(), 60, 1)
    check(f"{prefix}: released: NeoDesk's table is gone", bool(gone))
    check(f"{prefix}: released: the saved rules for the boot are gone", sh(f"sudo test -e {BOOT_SCRIPT}")[0] != 0)
    check(f"{prefix}: released: the namespace reaches the internet again", ns_reaches(f"{OUTSIDE_ADDR}:443"))
    if released:
        check(f"{prefix}: release is done", released.get("status") == "done", released)

    # Isolated, then the server is cut off before the confirmation: it
    # rolls back after 10 minutes and says so. A watcher in the
    # namespace cuts within milliseconds of NeoDesk's table appearing,
    # before the device's next sealed heartbeat can confirm it.
    watcher = subprocess.Popen(["sudo", "ip", "netns", "exec", ND_NS, "bash", "-c",
                                "until nft list table inet neodesk_isolation >/dev/null 2>&1; do sleep 0.02; done; "
                                f"printf 'table inet e2e_cut {{\\n chain out {{\\n  type filter hook output priority filter - 20; policy accept;\\n  ip daddr {ND_NS_HOST} drop\\n }}\\n}}\\n' | nft -f -"])
    status, answer, _ = response_post(c, device_id, {"action": "isolate", "override_protected": True})
    action_id = (answer.get("action") or {}).get("action_id")
    try:
        watcher.wait(60)
    except subprocess.TimeoutExpired:
        watcher.kill()
    applied = "policy drop" in ns_table()
    cut = "e2e_cut" in linux_ns("nft list tables")[1]
    check(f"{prefix}: isolated again and cut off right after", status == 202 and applied and cut, f"HTTP {status} applied={applied} cut={cut}")
    info(f"{prefix}: the report before the cut", report_of(c, device_id))
    time.sleep(570)
    check(f"{prefix}: within the 10 minutes it is still isolated", "policy drop" in ns_table())
    rolled = wait_for(lambda: "policy drop" not in ns_table(), 90, 2)
    check(f"{prefix}: unconfirmed, the isolation rolls back after 10 minutes", bool(rolled))
    check(f"{prefix}: rolled back: the namespace reaches the internet", ns_reaches(f"{OUTSIDE_ADDR}:443"))
    ns_cut(False)
    report = report_wait(c, device_id, lambda r: r.get("released_by") == "server_unreachable", 150, 3)
    check(f"{prefix}: the device reports released_by server_unreachable", bool(report), report_of(c, device_id))
    if action_id:
        info(f"{prefix}: the server's view of that isolation", response_action(c, device_id, action_id))

    # The administrator's way out on the device
    iso = response_run(c, device_id, f"{prefix}: isolate for the local release", {"action": "isolate", "override_protected": True},
                       ("done", "refused", "failed"))
    code, out = linux_ns("neodesk --release-response", 60)
    check(f"{prefix}: neodesk --release-response as root releases", code == 0 and "Released" in out, out.strip()[-200:])
    check(f"{prefix}: released locally: NeoDesk's table is gone", "policy drop" not in ns_table())
    report = wait_for(lambda: local_release_seen(c, device_id), 120, 3)
    check(f"{prefix}: the device reports released_by local_admin", bool(report), report or report_of(c, device_id))
    audit = wait_for(lambda: "client.response.released" in sh(f"sudo cat {LINUX_AUDIT} 2>/dev/null")[1], 30, 2)
    check(f"{prefix}: the local release is in the device audit file", bool(audit))


def win_firewall_rules():
    return ps("Get-NetFirewallRule -ErrorAction SilentlyContinue | Where-Object { $_.DisplayName -like 'NeoDesk-isolation-*' } | "
              "ForEach-Object { $_.DisplayName }").splitlines()


def win_reaches(host, port, timeout=6):
    out = ps(f"$c = New-Object System.Net.Sockets.TcpClient; $t = $c.ConnectAsync('{host}', {port}); "
             f"if ($t.Wait({timeout * 1000}) -and $c.Connected) {{ 'open' }} else {{ 'closed' }}; $c.Close()", timeout + 20)
    return out.strip().endswith("open")


def win_resolves(name):
    return bool(ps(f"(Resolve-DnsName -Name '{name}' -Type A -DnsOnly -ErrorAction SilentlyContinue | Where-Object {{ $_.IPAddress }}).IPAddress"))


def win_cleanup():
    """Whatever happened: no rule of the isolation stays on the runner."""
    ps("Get-NetFirewallRule -ErrorAction SilentlyContinue | Where-Object { $_.DisplayName -like 'NeoDesk-isolation-*' } | Remove-NetFirewallRule")
    check("i: the runner has no isolation rule left", not win_firewall_rules(), win_firewall_rules())


def win_message(c, device_id, prefix):
    title = f"E2E notice {random.randrange(1000, 9999)}"
    status, answer, t0 = response_post(c, device_id, {"action": "message", "title": title,
                                                     "text": "Please save your work.\nhttps://example.com stays text.",
                                                     "wait_seconds": 120})
    action_id = (answer.get("action") or {}).get("action_id")
    if not check(f"{prefix}: the API takes the message", status == 202 and action_id, f"HTTP {status} {answer}"):
        return
    shown, _ = response_wait(c, device_id, action_id, ("running",) + FINAL, 60)
    took = time.time() - t0
    check(f"{prefix}: the message window is shown (running with shown_at)",
          bool(shown) and shown.get("status") == "running" and shown.get("shown_at"), shown)
    check(f"{prefix}: message shown in under {RESPONSE_TARGET} s from the API call", took < RESPONSE_TARGET, f"{took:.1f} s")
    time.sleep(2)
    shot("response-message")
    dump = ui("dump", title)[1]
    (OUT / "response-message-ui.txt").write_text(dump, encoding="utf-8")
    # The box Windows draws for the service has no accessibility elements:
    # the screenshot shows its text, and Enter presses its one button
    check(f"{prefix}: the message window is on the screen with its title", dump.startswith("WINDOW"), dump[:300])
    code, out = ui("keys", title, text="{ENTER}")
    info(f"{prefix}: pressing OK", out.strip()[-200:])
    done, _ = response_wait(c, device_id, action_id, FINAL, 60)
    check(f"{prefix}: OK pressed: the message is done with confirmed_at",
          bool(done) and done.get("status") == "done" and "confirmed_at" in json.dumps(done.get("result")), done)


def win_response(c, device_id):
    """r: the response actions on NeoDesk Headless for Windows (its service
    as SYSTEM), each through the console's API. Isolation is short here:
    the runner itself is isolated, so the 10-minute roll-back is tested on
    Linux only."""
    prefix = "r"
    response_capabilities(c, device_id, {"nudge": True, "end_sessions": "typed", "block_sessions": "device",
                                         "lock_screen": True, "isolate": True, "message": True}, prefix)
    password = response_one_shots(c, device_id, prefix, lambda: win_message(c, device_id, prefix),
                                  lambda pw: cli(HEADLESS_WIN, "--password", pw))
    blocked = response_run(c, device_id, f"{prefix}: block new sessions", {"action": "block_sessions"}, ("done", "refused", "failed"))
    check(f"{prefix}: the device reports the block", bool(report_wait(c, device_id, lambda r: r.get("blocked") is True, 60)))
    if blocked:
        check(f"{prefix}: block: the device's report in under {RESPONSE_TARGET} s", blocked["took"] < RESPONSE_TARGET, f"{blocked['took']:.1f} s")
    blocked_session(device_id, password, prefix)
    response_run(c, device_id, f"{prefix}: allow new sessions", {"action": "allow_sessions"}, ("done", "refused", "failed"))
    # Each isolation of the runner lasts seconds: GitHub's runner can't
    # renew its job while new connections are blocked (the step was
    # cancelled 45 s into one). A watchdog removes the rules after 35 s
    # whatever the test does; the long windows run on Linux in a namespace.
    def window(label, inside):
        dog = threading.Timer(35, lambda: ps("Get-NetFirewallRule -ErrorAction SilentlyContinue | Where-Object { $_.DisplayName -like 'NeoDesk-isolation-*' } | Remove-NetFirewallRule"))
        t0 = time.time()
        status, answer, _ = response_post(c, device_id, {"action": "isolate", "override_protected": True})
        action_id = (answer.get("action") or {}).get("action_id")
        if not check(f"{prefix}: {label}: the API takes the isolation", status == 202 and action_id, f"HTTP {status} {answer}"):
            return
        dog.start()
        try:
            applied = wait_for(lambda: len(win_firewall_rules()) >= 5, 15, 0.5)
            check(f"{prefix}: {label}: Windows Firewall has NeoDesk's block rules in under {RESPONSE_TARGET} s",
                  bool(applied) and time.time() - t0 < RESPONSE_TARGET, f"{time.time() - t0:.1f} s")
            inside(action_id)
        finally:
            dog.cancel()
        done, _ = response_wait(c, device_id, action_id, ("done", "refused", "failed"), 30)
        info(f"{prefix}: {label}: the server's view of the isolation", done)

    def first(_action_id):
        # Connections opened before the isolation (wire format 5.2: every
        # connection in and out except the allow list)
        for label, sock in early:
            if sock is None:
                info(f"{prefix}: no {label} connection to the outside before isolating (no route)")
                continue
            # Cut: the request goes nowhere (a timeout) or the connection is
            # reset; an orderly close by the far end proves nothing
            seen = exchange(sock)
            sock.close()
            check(f"{prefix}: isolated: a {label} connection opened before the isolation is cut (timeout or reset)",
                  seen in ("timeout", "reset"), seen)
        check(f"{prefix}: isolated: {OUTSIDE_ADDR}:443 can't be reached", not win_reaches(OUTSIDE_ADDR, 443, 3))
        check(f"{prefix}: isolated: the NeoDesk server stays reachable", fetch(API + "/api/health", timeout=5)[0] == 200)
        check(f"{prefix}: isolated: names resolve", win_resolves(OUTSIDE_NAME))
        # One listing (fast): the window has seconds
        listing = run(["netsh", "advfirewall", "firewall", "show", "rule", "name=all", "verbose"], 30)[1]
        blocks = [b for b in re.split(r"\r?\n\s*\r?\n", listing) if "NeoDesk-isolation-" in b]
        (OUT / "isolation-windows-rules.txt").write_text("\n\n".join(blocks), encoding="utf-8")
        t0 = time.time()
        status, _, _ = response_post(c, device_id, {"action": "release"})
        gone = wait_for(lambda: not win_firewall_rules(), 15, 0.5)
        check(f"{prefix}: released through the console in under {RESPONSE_TARGET} s: no rule of NeoDesk's is left",
              status == 202 and bool(gone) and time.time() - t0 < RESPONSE_TARGET, f"HTTP {status} {time.time() - t0:.1f} s")

    def local():
        code, out = run([str(HEADLESS_WIN / "neodesk.exe"), "--release-response"], 30)
        check(f"{prefix}: neodesk --release-response elevated releases", "Released" in out, f"exit {code} {out.strip()[-200:]}")
        check(f"{prefix}: released locally: no rule of NeoDesk's is left", bool(wait_for(lambda: not win_firewall_rules(), 10, 0.5)), win_firewall_rules())

    def restart(action_id):
        # Windows keeps the rules over a restart of the service (and a
        # reboot); the service finds its state and keeps them. The restart
        # waits until the device has saved the isolation (its result is
        # in): a process stopped in the middle of one saves nothing
        done, _ = response_wait(c, device_id, action_id, ("done", "refused", "failed"), 15)
        check(f"{prefix}: before the restart the device has taken the isolation", bool(done) and done.get("status") == "done", done)
        ps("Restart-Service -Name 'NeoDesk Headless' -Force", 60)
        check(f"{prefix}: after a restart of the service the rules are in force", len(win_firewall_rules()) >= 5, win_firewall_rules()[:3])
        check(f"{prefix}: after the restart {OUTSIDE_ADDR}:443 still can't be reached", not win_reaches(OUTSIDE_ADDR, 443, 4))
        # The restarted service reconnects to the signal server first; the
        # administrator's way out is at hand at once
        local()

    try:
        check(f"{prefix}: before isolating, the runner reaches {OUTSIDE_ADDR}:443", win_reaches(OUTSIDE_ADDR, 443))
        early = [("IPv4", open_outside(OUTSIDE_ADDR)), ("IPv6", open_outside(OUTSIDE_ADDR6))]
        for label, sock in early:
            if sock is not None:
                # The same connection carries a request and its whole answer
                # now, and stays open
                seen = exchange(sock)
                check(f"{prefix}: before isolating, the {label} connection to the outside carries a request", seen == "answer", seen)
        window("isolate", first)
        check(f"{prefix}: released: {OUTSIDE_ADDR}:443 is reachable again", win_reaches(OUTSIDE_ADDR, 443))
        window("isolate, restart the service and release on the device", restart)
        seen = wait_for(lambda: local_release_seen(c, device_id), 60, 3)
        check(f"{prefix}: the device reports released_by local_admin", bool(seen), seen or report_of(c, device_id))
    finally:
        win_cleanup()
    # Lock last: the runner's session stays locked
    locked = response_run(c, device_id, f"{prefix}: lock the screen", {"action": "lock_screen"})
    if locked:
        check(f"{prefix}: lock the screen is done", locked.get("status") == "done", locked)
        check(f"{prefix}: lock: result in under {RESPONSE_TARGET} s", locked["took"] < RESPONSE_TARGET, f"{locked['took']:.1f} s")
        logon_ui = ps("Get-Process LogonUI -ErrorAction SilentlyContinue | ForEach-Object { $_.SessionId }")
        check(f"{prefix}: the session shows the lock screen (LogonUI runs)", bool(logon_ui.strip()), logon_ui)


def main():
    new_binary, old_binary = os.environ["SERVER_NEW"], os.environ.get("SERVER_OLD", "")
    wants_import = PART in ("linux", "win-companion") or PAIRING
    made = {}
    if PART.endswith("-wazuh") or PART.endswith("-response"):
        hold_output()
    info("part and mode", f"{PART} {MODE}")
    if PART == "mac-move":
        try:
            mac_move()
        finally:
            keep_app_logs()
        return summary()
    if PART in UPDATE_PARTS:
        update_main(new_binary)
        return summary()
    if PART == "win-rdp":
        server = Server(new_binary, "new")
        server.start()
        try:
            win_rdp(sign_in("new"))
        finally:
            keep_app_logs()
            info("processes at the end", processes())
            server.stop()
        return summary()

    if MODE == "upgrade":
        with section("g: links made on the released server"):
            made = old_server_phase(old_binary, wants_import and not PAIRING)
    elif wants_import and not PAIRING and not REAL and not RUNS:
        with section("c: the old release from GitHub"):
            first = Server(new_binary, "new-default-key")
            first.start()
            try:
                import_old_release(sign_in("new"))
            finally:
                first.stop()

    if PART == "win-companion" and MODE != "upgrade":
        # j's virtual screens: the driver comes from GitHub, which the
        # stand-in answers for once it runs
        info("j: the virtual screen driver", ps(f". '{DISPLAYS}'; Get-NdVirtualScreenDriver", 240))
    server = None
    try:
        extra = {} if REAL else fake_github_on()
        if not REAL and not RUNS:
          extra.update({
            "NEODESK_COMPANION_RELEASE_REPO": REPO,
            "NEODESK_COMPANION_RELEASE_PUBLIC_KEY": os.environ["COMPANION_KEY"],
            "NEODESK_CLIENT_REPO": REPO,
            "NEODESK_CLIENT_RELEASE_PUBLIC_KEY": os.environ["DESKTOP_KEY"],
          })
        if PART in TLS_PARTS:
            extra.update(api_tls())
        if PART.endswith("-response"):
            # An isolation needs the server's public address (wire format
            # 5.3): the namespace's side of the runner on Linux, the
            # runner's own address on Windows
            extra["PANEL_PUBLIC_HOST"] = ND_NS_HOST if not WINDOWS else runner_address()
        if PART.endswith("-wazuh"):
            # The integrations' key file, which seals the Wazuh passwords and
            # the agent's enrolment key, is made in the keys folder
            extra["KEYS_PATH"] = str(SRV)
        server = Server(new_binary, "new", extra)
        server.start()
        c = sign_in("new")
        _, mode = c.json("GET", "/api/panel/enrollment/mode")
        info("enrollment mode", (mode.get("data") or {}).get("mode"))
        label = "the link made before the update" if MODE == "upgrade" else "the link"
        invite_label = "the invite made before the update" if MODE == "upgrade" else "the invite"

        portal = {}
        if wants_import:
            with section("c: release import"):
                if MODE == "upgrade" and not PAIRING:
                    tags = listed_releases(c)
                    check("g: the release imported by the old server is listed by the new one (data folder moved)", OLD_COMPANION_TAG in tags, tags)
                    check("g: the release folder has its new name", (SRV / "console" / "modules" / "neodesk-companion-releases" / OLD_COMPANION_TAG).is_dir() and not (SRV / "console" / "modules" / "neodesk-support-releases").exists(),
                          sorted(p.name for p in (SRV / "console" / "modules").iterdir()))
                if PAIRING:
                    status, answer = sync_release(c)
                    check(f"the console imports {COMPANION_TAG}", status == 201 and answer.get("tag") == COMPANION_TAG, f"HTTP {status} {answer.get('error')}")
                    _, portal = c.json("GET", "/api/portal/installers")
                else:
                    portal = import_new_release(c)

        invite = made.get("invite") or make_invite(c, "E2E reception")
        support = made.get("support") or make_support(c, "E2E person")
        if MODE == "upgrade":
            _, invites = c.json("GET", "/api/onboard/invites")
            check("g: the new server lists the invite made before the update", invite["invite"]["id"] in json.dumps(invites), json.dumps(invites)[:300])
            _, sessions = c.json("GET", "/api/support/sessions")
            check("g: the new server lists the quick support session made before the update", support["session"]["id"] in json.dumps(sessions), json.dumps(sessions)[:300])
        check("the links name the test releases (the server read both from the stand-in for GitHub)", wait_for_releases(support["code"], invite["code"]))
        _, status_now = c.json("GET", "/api/onboard/status")
        info("release the invites hand out", status_now.get("release"))

        if PART == "linux":
            with section("d: what the quick support link hands out"):
                page, _ = support_page(support["code"], label)
            with section("a: an invite on Linux"):
                linux_invite(c, invite, invite_label)
            with section("d: quick support on Linux"):
                linux_quick_support(c, support, label, page)
        elif PART == "win-desktop":
            with section("a: an invite on Windows"):
                win_desktop(c, invite, invite_label)
        elif PART == "win-companion":
            with section("d: quick support on Windows"):
                win_quick_support(c, support, label)
            if MODE != "upgrade":
                device_id = None
                with section("e: silent install from the console"):
                    device_id = win_silent_install(c)
                if device_id:
                    with section("h: resource control rules (neodeskapp/neodesk#481)"):
                        win_resource_rules(c, PF / "NeoDesk Companion", device_id, "NeoDesk Companion")
                    with section("j: monitor rules (neodeskapp/neodesk#707)"):
                        win_monitor_rules(c, device_id, "NeoDesk Companion")
                    with section("k: Log disc drive use (neodeskapp/neodesk#710)"):
                        win_disc_log(c, device_id, "NeoDesk Companion")
        elif PART == "win-rules":
            device_id = None
            with section("j: NeoDesk Headless joins the console"):
                device_id = win_headless(c)
            if device_id:
                win_disk_and_usage_rules(c, device_id, "NeoDesk Headless")
        elif PART == "linux-rules":
            device_id = None
            with section("k: NeoDesk Headless joins the console"):
                device_id = linux_headless(c)
            if device_id:
                linux_disk_and_usage_rules(c, device_id)
        elif PART == "linux-wazuh":
            device_id = None
            with section("k: NeoDesk Headless joins the console"):
                device_id = linux_headless(c)
            if device_id:
                with section("w: the Wazuh agent through the console (neodeskapp/neodesk-client#272)"):
                    linux_wazuh(c, device_id)
        elif PART == "win-desktop-wazuh":
            with section("w: the device audit file with NeoDesk Desktop and its Wazuh agent (neodeskapp/neodesk#988, #1000)"):
                win_desktop_wazuh(c, invite)
        elif PART == "win-wazuh":
            device_id = None
            with section("j: NeoDesk Headless joins the console"):
                device_id = win_headless(c)
            if device_id:
                with section("w: the Wazuh agent on Windows through the console (neodeskapp/neodesk#949)"):
                    win_wazuh(c, device_id)
        elif PART == "linux-response":
            try:
                device_id = None
                with section("k: NeoDesk Headless joins the console from its own network namespace"):
                    device_id = linux_headless_ns(c)
                if device_id:
                    with section("r: the response actions on Linux (neodeskapp/neodesk-client#273)"):
                        linux_response(c, device_id)
            finally:
                linux_ns_down()
        elif PART == "win-response":
            device_id = None
            with section("j: NeoDesk Headless joins the console"):
                device_id = win_headless(c)
            if device_id:
                with section("r: the response actions on Windows (neodeskapp/neodesk-client#273)"):
                    win_response(c, device_id)
        elif PART == "mac":
            with section("d: quick support on macOS"):
                mac_quick_support(c, support, label)
        elif PART == "linux-pair":
            with section("b: a Companion on Linux waits for approval"):
                linux_pair(c, portal)
        elif PART == "linux-rules-https":
            with section("n: the Companion's rules over HTTPS on Linux (neodeskapp/neodesk#826)"):
                linux_companion_rules(c, portal)
        elif PART == "mac-rules-https":
            with section("m: the Companion's rules over HTTPS on macOS (neodeskapp/neodesk#826, #831)"):
                mac_rules(c)
        elif PART == "mac-links":
            with section("l: neodesk:// links with Desktop and the Companion on one Mac (neodeskapp/neodesk#812)"):
                mac_links(c)
        elif PART == "mac-pair":
            with section("b: a Companion on macOS waits for approval"):
                mac_pair(c, portal)
        elif PART == "win-connect":
            with section("b: the Companion's program started without installing"):
                win_program(c, portal)
        elif PAIRING:
            with section("b: a Companion installed by hand joins with an invite"):
                win_pair(c, portal, invite)
    finally:
        keep_app_logs()
        if WINDOWS:
            info("processes at the end", processes())
        if server:
            server.stop()
        fake_github_off()
        publication_scan()
    return summary()


def summary():
    print("== results")
    text = RESULTS.read_text(encoding="utf-8")
    failed = [line for line in text.splitlines() if line.startswith("FAIL")]
    print(f"{sum(1 for line in text.splitlines() if line.startswith('PASS'))} passed, {len(failed)} failed")
    for line in failed:
        print(line)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
