#!/usr/bin/env python3
"""Opens a session to a device in the NeoDesk Viewer (the console's browser
client at /remote) with Playwright (test repo only).

    viewer.py <console> <user> <password file> <device id> <device password file> <out dir> <label>

Signs in on the Viewer's own sign-in page, opens /remote/<id>?standalone=1,
types the device password when asked and waits for a picture. Prints one
JSON object: how far it got (loaded, signed_in, viewer_opened,
password_asked, connected, frame, and with VIEWER_SWITCH_SESSION switch),
what the page said, and the console's
/api/remote/sessions while the session ran. Screenshots go to <out dir> as
<label>-*.png.
"""

import json
import os
import re
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

console, user, password_file, device, device_password_file, out, label = sys.argv[1:8]
password = Path(password_file).read_text(encoding="utf-8").strip()
device_password = Path(device_password_file).read_text(encoding="utf-8").strip()
out_dir = Path(out)
out_dir.mkdir(parents=True, exist_ok=True)
result = {
    "loaded": False, "signed_in": False, "viewer_opened": False, "password_asked": False,
    "connected": False, "frame": False, "notes": [], "sessions": None, "console": [],
}


def shot(page, name):
    try:
        page.screenshot(path=str(out_dir / f"{label}-{name}.png"))
    except Exception as err:  # noqa: BLE001
        result["notes"].append(f"screenshot {name}: {err!r}"[:200])


def visible_text(page):
    try:
        return " ".join(page.inner_text("body").split())[:1500]
    except Exception:  # noqa: BLE001
        return ""


def controls(page):
    try:
        return page.evaluate(
            """() => [...document.querySelectorAll('input,button,canvas,video,[role=dialog],[role=alert]')]
              .filter(e => e.offsetParent !== null || e.tagName === 'CANVAS' || e.tagName === 'VIDEO')
              .slice(0, 80)
              .map(e => [e.tagName, e.type || '', e.id || '', (e.getAttribute('aria-label') || e.placeholder || e.innerText || '').slice(0, 60),
                         e.tagName === 'CANVAS' || e.tagName === 'VIDEO' ? e.width + 'x' + e.height : ''].join('|'))"""
        )
    except Exception as err:  # noqa: BLE001
        return [repr(err)[:200]]


def painted(page):
    """Whether a canvas or video holds a picture that is not one flat colour."""
    try:
        return page.evaluate(
            """() => {
              const out = [];
              for (const el of document.querySelectorAll('canvas,video')) {
                const w = el.videoWidth || el.width, h = el.videoHeight || el.height;
                if (!w || !h || w < 64 || h < 64) continue;
                const c = document.createElement('canvas');
                c.width = 64; c.height = 64;
                const g = c.getContext('2d');
                try { g.drawImage(el, 0, 0, 64, 64); } catch (e) { out.push({tag: el.tagName, w, h, error: String(e)}); continue; }
                const d = g.getImageData(0, 0, 64, 64).data;
                const seen = new Set();
                for (let i = 0; i < d.length; i += 4) seen.add((d[i] >> 3) + ',' + (d[i + 1] >> 3) + ',' + (d[i + 2] >> 3));
                out.push({tag: el.tagName, w, h, colours: seen.size});
              }
              return out;
            }"""
        )
    except Exception as err:  # noqa: BLE001
        return [{"error": repr(err)[:200]}]


# VIEWER_SWITCH_SESSION: after the first picture, pick the Windows session
# whose name starts with this under Keyboard, Windows sessions, reconnect
# once the device ends the connection, and wait for a picture again
# (result "switch").
SWITCH = os.environ.get("VIEWER_SWITCH_SESSION", "")
# VIEWER_HOLD_FILE: once the session is up (a picture, or the password
# taken and the session open for 15 s), write "up" to this file and keep the
# session open for up to VIEWER_HOLD_SECONDS, watching whether the device
# ends it (result "ended_by_device", "after_end").
HOLD = os.environ.get("VIEWER_HOLD_FILE", "")
HOLD_SECONDS = int(os.environ.get("VIEWER_HOLD_SECONDS", "120"))


def hold(page):
    Path(HOLD).write_text("up", encoding="utf-8")
    result["ended_by_device"] = False
    deadline = time.time() + HOLD_SECONDS
    while time.time() < deadline:
        time.sleep(1)
        text = visible_text(page)
        button = page.get_by_role("button", name="Reconnect")
        # The toolbar's own Disconnect button is no sign: the tab's status
        # ("Ended") and the Reconnect button are
        ended = (button.count() > 0 and button.first.is_visible()) or re.search(
            r"\bended\b|\bclosed\b|web console", text, re.I)
        if ended:
            result["ended_by_device"] = True
            result["after_end"] = text[:600]
            shot(page, "11-ended")
            return


def switch_session(page):
    sw = result["switch"] = {"clicked": False, "reconnected": False, "frame": False}
    try:
        page.locator('button[aria-haspopup="menu"]', has_text="Keyboard").first.click(timeout=15000)
        time.sleep(1)
        shot(page, "7-keyboard-menu")
        sw["sessions"] = page.get_by_role("menuitemradio").all_inner_texts()
        target = page.get_by_role("menuitemradio", name=re.compile("^" + re.escape(SWITCH)))
        target.first.click(timeout=10000)
        sw["clicked"] = True
        deadline = time.time() + 90
        while time.time() < deadline:
            time.sleep(2)
            button = page.get_by_role("button", name="Reconnect")
            if button.count() > 0 and button.first.is_visible():
                shot(page, "8-ended")
                button.first.click()
                sw["reconnected"] = True
                break
        deadline = time.time() + 180
        last = ""
        while time.time() < deadline:
            time.sleep(2)
            pictures = painted(page)
            last = json.dumps(pictures)
            if sw["reconnected"] and any(pic.get("colours", 0) > 8 for pic in pictures):
                sw["frame"] = True
                break
        sw["pictures"] = last
        sw["text"] = visible_text(page)[:800]
        shot(page, "9-after-switch")
        if sw["frame"]:
            time.sleep(25)
            shot(page, "10-after-switch-later")
    except Exception as err:  # noqa: BLE001
        sw["error"] = repr(err)[:400]
        shot(page, "9-switch-stopped")


with sync_playwright() as p:
    browser = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"])
    context = browser.new_context(viewport={"width": 1280, "height": 800})
    page = context.new_page()
    page.on("console", lambda m: result["console"].append(f"{m.type}: {m.text}"[:300]) if len(result["console"]) < 60 else None)
    try:
        page.goto(f"{console}/remote", wait_until="networkidle", timeout=60000)
        result["loaded"] = True
        result["notes"].append(f"/remote led to {page.url}")
        shot(page, "1-remote")
        if "/login" not in page.url:
            page.goto(f"{console}/remote/login", wait_until="networkidle", timeout=60000)
        page.fill('input[id$="-user"]', user)
        page.fill('input[id$="-pw"]', password)
        shot(page, "2-sign-in")
        page.click('button[type="submit"]')
        page.wait_for_url(lambda url: "/login" not in url, timeout=30000)
        page.wait_for_load_state("networkidle", timeout=30000)
        result["signed_in"] = True
        result["notes"].append(f"after sign-in: {page.url}")
        shot(page, "3-signed-in")

        page.goto(f"{console}/remote/{device}?standalone=1", wait_until="domcontentloaded", timeout=60000)
        deadline = time.time() + 120
        typed = False
        typed_at = None
        last = ""
        while time.time() < deadline:
            if HOLD and typed_at and time.time() - typed_at > 15 and page.locator("canvas, video").count() > 0 \
                    and not re.search(r"wrong|failed|refused|blocked|not allowed", visible_text(page), re.I):
                result["connected"] = True
                break
            time.sleep(2)
            if not result["viewer_opened"] and page.locator("canvas, video").count() > 0:
                result["viewer_opened"] = True
            field = page.locator('input[type="password"]:visible')
            if not typed and field.count() > 0:
                result["password_asked"] = True
                shot(page, "4-password")
                field.first.fill(device_password)
                field.first.press("Enter")
                typed = True
                typed_at = time.time()
                continue
            pictures = painted(page)
            last = json.dumps(pictures)
            if any(pic.get("colours", 0) > 8 for pic in pictures):
                result["frame"] = True
                result["connected"] = True
                break
        result["notes"].append(f"pictures: {last}")
        result["notes"].append(f"url: {page.url}")
        result["text"] = visible_text(page)
        result["controls"] = controls(page)
        shot(page, "5-session")
        try:
            answer = context.request.get(f"{console}/api/remote/sessions")
            result["sessions"] = answer.json()
        except Exception as err:  # noqa: BLE001
            result["notes"].append(f"sessions: {err!r}"[:200])
        if result["frame"]:
            time.sleep(5)
            shot(page, "6-later")
        if result["frame"] and SWITCH:
            switch_session(page)
        if HOLD and result["connected"]:
            hold(page)
    except Exception as err:  # noqa: BLE001
        result["notes"].append(f"stopped: {err!r}"[:600])
        result["text"] = visible_text(page)
        result["controls"] = controls(page)
        shot(page, "9-stopped")
    finally:
        browser.close()

print(json.dumps(result))
