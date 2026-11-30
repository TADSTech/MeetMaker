"""One-command Google Meet profile sign-in script (zero extra browser downloads).

Uses your already-installed Chrome/Edge/Chromium (0 MB download) or an instabox/VPS
desktop (--remote), and optionally syncs only the lightweight auth/session files
(skipping caches) into the Docker volume.
"""

import argparse
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import time

CACHE_DIRS = {
    "Cache",
    "Code Cache",
    "GPUCache",
    "ShaderCache",
    "GrShaderCache",
    "GraphiteDawnCache",
    "DawnCache",
    "Crashpad",
}


def find_system_browser() -> str | None:
    """Locate an already-installed Chromium-based browser on Windows, macOS, or Linux."""
    system = platform.system()
    candidates: list[str] = []

    if system == "Windows":
        local_app = os.environ.get("LOCALAPPDATA", "")
        prog_files = os.environ.get("PROGRAMFILES", r"C:\Program Files")
        prog_x86 = os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")
        candidates = [
            rf"{prog_files}\Google\Chrome\Application\chrome.exe",
            rf"{prog_x86}\Google\Chrome\Application\chrome.exe",
            rf"{local_app}\Google\Chrome\Application\chrome.exe",
            rf"{prog_x86}\Microsoft\Edge\Application\msedge.exe",
            rf"{prog_files}\Microsoft\Edge\Application\msedge.exe",
            rf"{prog_files}\BraveSoftware\Brave-Browser\Application\brave.exe",
        ]
    elif system == "Darwin":
        candidates = [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
        ]
    else:
        for name in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge", "brave-browser"):
            found = shutil.which(name)
            if found:
                return found

    for path in candidates:
        if path and Path(path).exists():
            return path
    return None


def copy_lightweight_profile(src: Path, dst: Path) -> None:
    """Copy profile excluding heavy browser caches to save storage and bandwidth."""
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(
        src,
        dst,
        ignore=lambda _d, names: [n for n in names if n in CACHE_DIRS],
    )


def local_login(profile_dir: Path, sync_host: str | None) -> None:
    browser = find_system_browser()
    if not browser:
        print("No installed Chrome/Edge/Chromium found. Use --remote <ssh-host> instead.")
        sys.exit(1)

    profile_dir.mkdir(parents=True, exist_ok=True)
    print(f"Using system browser: {browser}")
    print(f"Profile directory:    {profile_dir.resolve()}")
    print("\n1. Sign into your Google account in the browser window that opens.")
    print("2. Once https://meet.google.com shows you signed in, CLOSE the browser window.\n")

    started = time.monotonic()
    subprocess.run(
        [
            browser,
            f"--user-data-dir={profile_dir.resolve()}",
            "--new-window",
            "--disable-background-mode",
            "--no-first-run",
            "--no-default-browser-check",
            "https://meet.google.com/",
        ],
        check=False,
    )
    if (time.monotonic() - started) < 5.0:
        input("Browser opened in an existing process. Close that Chrome window after signing in, then press Enter... ")

    if sync_host:
        cookies_file = profile_dir / "Default" / "Network" / "Cookies"
        while cookies_file.exists():
            try:
                with cookies_file.open("rb"):
                    break
            except PermissionError:
                input("Chrome is still locking the Cookies file. Close the Chrome window completely and press Enter to retry... ")

        slim_dir = profile_dir.parent / "_slim_google_meet"
        copy_lightweight_profile(profile_dir, slim_dir)
        print(f"\nSyncing lightweight session (caches excluded) to {sync_host}...")
        tar_proc = subprocess.Popen(
            ["tar", "-C", str(slim_dir), "-cf", "-", "."],
            stdout=subprocess.PIPE,
        )
        subprocess.run(
            [
                "ssh",
                sync_host,
                "mkdir -p /tmp/mm_profile && rm -rf /tmp/mm_profile/* && tar -xf - -C /tmp/mm_profile && "
                "cd ~/MeetMaker && docker compose cp /tmp/mm_profile/. meetmaker:/data/meetmaker/profiles/google_meet/ && "
                "rm -rf /tmp/mm_profile",
            ],
            stdin=tar_proc.stdout,
            check=True,
        )
        tar_proc.wait()
        shutil.rmtree(slim_dir, ignore_errors=True)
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
        description="Lightweight one-time Google Meet sign-in (uses existing browser, 0 MB download)."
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
        help="After local login, copy lightweight session (no caches) to remote Docker container",
    )
    parser.add_argument(
        "--remote",
        metavar="SSH_HOST",
        help="Sign in directly on a remote host desktop (e.g., instabox DISPLAY=:1) with zero local storage",
    )
    args = parser.parse_args()

    if args.remote:
        remote_login(args.remote)
    else:
        local_login(args.profile_dir, args.sync)


if __name__ == "__main__":
    main()
