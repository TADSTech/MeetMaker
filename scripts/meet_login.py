"""One-command Google Meet sign-in script (zero extra browser downloads, cross-OS).

Uses your already-installed Chrome/Edge/Brave (0 MB download) with local CDP to
export decrypted Google session cookies into an OS-independent storage_state.json
(~15 KB) that works on any Linux Docker VPS (DigitalOcean, Hetzner, AWS, instabox).
"""

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request


def find_system_browsers() -> list[str]:
    """Return all already-installed Chromium-based browsers on Windows, macOS, or Linux."""
    system = platform.system()
    candidates: list[str] = []

    if system == "Windows":
        local_app = os.environ.get("LOCALAPPDATA", "")
        prog_files = os.environ.get("PROGRAMFILES", r"C:\Program Files")
        prog_x86 = os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")
        candidates = [
            rf"{prog_files}\BraveSoftware\Brave-Browser\Application\brave.exe",
            rf"{local_app}\BraveSoftware\Brave-Browser\Application\brave.exe",
            rf"{prog_x86}\Microsoft\Edge\Application\msedge.exe",
            rf"{prog_files}\Microsoft\Edge\Application\msedge.exe",
            rf"{prog_files}\Google\Chrome\Application\chrome.exe",
            rf"{prog_x86}\Google\Chrome\Application\chrome.exe",
            rf"{local_app}\Google\Chrome\Application\chrome.exe",
        ]
    elif system == "Darwin":
        candidates = [
            "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        ]
    else:
        for name in ("brave-browser", "microsoft-edge", "google-chrome", "chromium", "chromium-browser"):
            found = shutil.which(name)
            if found:
                candidates.append(found)

    seen: list[str] = []
    for path in candidates:
        if path and Path(path).exists() and path not in seen:
            seen.append(path)
    return seen


def find_system_browser() -> str | None:
    browsers = find_system_browsers()
    return browsers[0] if browsers else None


def _cdp_get_cookies(port: int = 9222) -> list[dict]:
    """Fetch decrypted cookies from local browser CDP using Python stdlib only."""
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=5) as resp:
        targets = json.loads(resp.read().decode("utf-8"))

    ws_url = next((t["webSocketDebuggerUrl"] for t in targets if t.get("webSocketDebuggerUrl")), None)
    if not ws_url:
        raise RuntimeError("No WebSocket debugger target found on browser.")

    # Parse ws://127.0.0.1:port/path
    without_scheme = ws_url.split("://", 1)[1]
    host_port, path = without_scheme.split("/", 1)
    host, port_str = host_port.split(":")
    path = "/" + path

    sock = socket.create_connection((host, int(port_str)), timeout=10)
    try:
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port_str}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        sock.sendall(req.encode("ascii"))
        buf = b""
        while b"\r\n\r\n" not in buf:
            buf += sock.recv(4096)

        # Send masked text frame: {"id": 1, "method": "Network.getAllCookies"}
        payload = json.dumps({"id": 1, "method": "Network.getAllCookies"}).encode("utf-8")
        mask = os.urandom(4)
        header = bytearray([0x81])
        length = len(payload)
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        header.extend(mask)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        sock.sendall(bytes(header) + masked)

        # Read server response frame(s)
        def recv_exact(n: int) -> bytes:
            data = bytearray()
            while len(data) < n:
                chunk = sock.recv(n - len(data))
                if not chunk:
                    raise RuntimeError("CDP WebSocket closed unexpectedly")
                data.extend(chunk)
            return bytes(data)

        while True:
            b1, b2 = recv_exact(2)
            plen = b2 & 0x7F
            if plen == 126:
                plen = struct.unpack("!H", recv_exact(2))[0]
            elif plen == 127:
                plen = struct.unpack("!Q", recv_exact(8))[0]
            if b2 & 0x80:
                _ = recv_exact(4)
            frame = recv_exact(plen)
            if (b1 & 0x0F) == 0x1:
                msg = json.loads(frame.decode("utf-8"))
                if msg.get("id") == 1:
                    return msg.get("result", {}).get("cookies", [])
    finally:
        sock.close()


def _to_playwright_cookies(cdp_cookies: list[dict]) -> list[dict]:
    """Convert CDP cookies for Google domains into Playwright storage_state format."""
    out: list[dict] = []
    for c in cdp_cookies:
        domain = c.get("domain", "")
        if "google.com" not in domain:
            continue
        same_site = c.get("sameSite", "Lax")
        if same_site not in ("Strict", "Lax", "None"):
            same_site = "Lax"
        out.append(
            {
                "name": c["name"],
                "value": c["value"],
                "domain": domain,
                "path": c.get("path", "/"),
                "expires": c.get("expires", -1),
                "httpOnly": bool(c.get("httpOnly", False)),
                "secure": bool(c.get("secure", True)),
                "sameSite": same_site,
            }
        )
    return out


def _wait_for_cdp(port: int, timeout: float = 8.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=1) as resp:
                if resp.status == 200:
                    return True
        except Exception:
            time.sleep(0.4)
    return False


def local_login(profile_dir: Path, sync_host: str | None) -> None:
    browsers = find_system_browsers()
    if not browsers:
        print("No installed Brave/Edge/Chrome found. Use --remote <ssh-host> instead.")
        sys.exit(1)

    profile_dir.mkdir(parents=True, exist_ok=True)
    port = 9222
    tmp_profile = Path(tempfile.mkdtemp(prefix="mm_cdp_"))
    proc = None

    for browser in browsers:
        print(f"Launching browser: {browser}")
        proc = subprocess.Popen(
            [
                browser,
                f"--user-data-dir={tmp_profile}",
                f"--remote-debugging-port={port}",
                "--new-window",
                "--no-first-run",
                "--no-default-browser-check",
                "https://accounts.google.com/ServiceLogin?continue=https://meet.google.com/",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if _wait_for_cdp(port, timeout=8.0):
            break
        print(f"Browser did not expose CDP on port {port}; trying next browser...")
        proc.terminate()
        proc = None

    if proc is None:
        shutil.rmtree(tmp_profile, ignore_errors=True)
        print("Could not launch a local browser with CDP. Use --remote <ssh-host> instead.")
        sys.exit(1)

    print("\n1. Sign into your Google account in the browser window that just opened.")
    print("2. Wait until you land on https://meet.google.com (signed in).")
    print("3. Leave the window open and press Enter here.\n")

    try:
        while True:
            input("Press Enter AFTER you finish signing into Google Meet... ")
            cdp_cookies = _cdp_get_cookies(port)
            pw_cookies = _to_playwright_cookies(cdp_cookies)
            cookie_names = {c["name"] for c in pw_cookies}
            if cookie_names & {"SID", "HSID", "__Secure-1PSID", "__Secure-3PSID"}:
                break
            print(
                "Not signed in yet (no Google auth cookies found). "
                "Complete Google Sign-In in the opened browser window, then press Enter again."
            )

        state_file = profile_dir / "storage_state.json"
        state_file.write_text(json.dumps({"cookies": pw_cookies}, indent=2), encoding="utf-8")
        print(f"Saved {len(pw_cookies)} Google cookies to {state_file} ({state_file.stat().st_size // 1024 + 1} KB)")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except Exception:
            pass
        shutil.rmtree(tmp_profile, ignore_errors=True)

    if sync_host:
        print(f"Uploading storage_state.json to {sync_host}...")
        subprocess.run(["scp", str(state_file), f"{sync_host}:/tmp/mm_state.json"], check=True)
        subprocess.run(
            [
                "ssh",
                sync_host,
                "cd ~/MeetMaker && docker compose exec -T meetmaker mkdir -p /data/meetmaker/profiles/google_meet && "
                "docker compose cp /tmp/mm_state.json meetmaker:/data/meetmaker/profiles/google_meet/storage_state.json && "
                "rm -f /tmp/mm_state.json",
            ],
            check=True,
        )
        print("Synced Google Meet session into the remote MeetMaker container.")


def remote_login(ssh_host: str) -> None:
    print(f"Preparing desktop display :1 on {ssh_host}...")
    print("Open the Computer tab for 'beatforge' in your instabox dashboard, sign into https://meet.google.com, then close Chromium.")
    remote_cmd = (
        "STARTED_VNC=0; "
        "if [ ! -S /tmp/.X11-unix/X1 ]; then "
        "  Xvnc :1 -rfbport 5901 -geometry 1280x800 -SecurityTypes None -localhost >/tmp/mm_vnc.log 2>&1 & "
        "  VNC_PID=$!; STARTED_VNC=1; sleep 2; "
        "fi; "
        "mkdir -p /tmp/mm_login && "
        "DISPLAY=:1 chromium --user-data-dir=/tmp/mm_login --no-first-run --window-size=1280,800 https://meet.google.com/; "
        "STATUS=$?; "
        "if [ $STARTED_VNC -eq 1 ]; then kill $VNC_PID 2>/dev/null || true; fi; "
        "if [ $STATUS -eq 0 ]; then "
        "  cd ~/MeetMaker && "
        "  docker compose exec -T meetmaker mkdir -p /data/meetmaker/profiles/google_meet && "
        "  docker compose cp /tmp/mm_login/. meetmaker:/data/meetmaker/profiles/google_meet/; "
        "fi; "
        "rm -rf /tmp/mm_login; "
        "exit $STATUS"
    )
    subprocess.run(["ssh", ssh_host, remote_cmd], check=True)
    print("Google Meet session saved directly into the MeetMaker container.")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Lightweight one-time Google Meet sign-in (0 MB browser download, cross-OS)."
    )
    parser.add_argument(
        "--profile-dir",
        type=Path,
        default=Path("./data/meetmaker/profiles/google_meet"),
        help="Local profile path (default: ./data/meetmaker/profiles/google_meet)",
    )
    parser.add_argument(
        "--sync",
        metavar="SSH_HOST",
        help="Export decrypted Google cookies (~15 KB storage_state.json) to any remote Docker VPS",
    )
    parser.add_argument(
        "--remote",
        metavar="SSH_HOST",
        help="Sign in directly on a remote host desktop (e.g., instabox DISPLAY=:1)",
    )
    args = parser.parse_args()

    if args.remote:
        remote_login(args.remote)
    else:
        local_login(args.profile_dir, args.sync)


if __name__ == "__main__":
    main()
