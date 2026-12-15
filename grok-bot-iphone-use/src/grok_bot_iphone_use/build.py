"""Everything between "we have settings" and "both apps are on the phone"."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from .config import BUILD_DIR, IOS_DIR, PHONE_PORT, PLAYBOOKS_DIR, WDA_DIR, WDA_REPO, WDA_TAG, write_private


class BuildError(Exception):
    """A failure the user can act on; shown without a traceback."""


# The first install from an Apple account can't open until the user trusts the developer.
TRUST_STEPS = (
    "On the iPhone: Settings > General > VPN & Device Management.",
    "Under Developer App, tap your Apple ID, then Trust.",
)


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    """Run a command, capturing text output."""
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def check_tools() -> list[str]:
    """Check the Mac has what the build needs.

    Returns:
        Human-readable problems; empty when everything is in place.
    """
    problems = []
    if sys.platform != "darwin":
        return ["This template builds an iPhone app, so setup has to run on a Mac."]
    if run(["xcodebuild", "-version"]).returncode != 0:
        problems.append("Xcode isn't installed (or `xcode-select` points elsewhere). Install Xcode from the App Store and open it once.")
    if not shutil.which("cargo") or not shutil.which("rustup"):
        problems.append("Rust isn't installed. Install it from https://rustup.rs and run setup again.")
    if not shutil.which("git"):
        problems.append("git isn't installed.")
    return problems


def ensure_rust_target() -> None:
    """Add the iPhone compile target to the Rust toolchain if it's missing."""
    if "aarch64-apple-ios" not in run(["rustup", "target", "list", "--installed"]).stdout:
        r = run(["rustup", "target", "add", "aarch64-apple-ios"])
        if r.returncode != 0:
            raise BuildError(f"Couldn't add the iPhone Rust target: {r.stderr.strip()}")


def ensure_wda() -> Path:
    """Clone WebDriverAgent (pinned) into .build/ if it isn't there.

    Returns:
        Path to WebDriverAgent.xcodeproj.
    """
    proj = WDA_DIR / "WebDriverAgent.xcodeproj"
    if not proj.exists():
        BUILD_DIR.mkdir(parents=True, exist_ok=True)
        r = run(["git", "clone", "--depth", "1", "--branch", WDA_TAG, WDA_REPO, str(WDA_DIR)])
        if r.returncode != 0:
            raise BuildError(f"Couldn't download WebDriverAgent: {r.stderr.strip()[-300:]}")
    return proj


def _devicectl_json(args: list[str]) -> dict:
    with tempfile.NamedTemporaryFile(suffix=".json") as f:
        r = run(["xcrun", "devicectl", *args, "--json-output", f.name], cwd="/tmp")
        if r.returncode != 0:
            raise BuildError(f"devicectl failed: {(r.stderr or r.stdout).strip()[-300:]}")
        return json.loads(Path(f.name).read_text() or "{}").get("result", {})


def list_iphones() -> list[dict]:
    """iPhones this Mac is paired with.

    Returns:
        One dict per phone: udid, name, model, paired, developer_mode.
    """
    out = []
    for d in _devicectl_json(["list", "devices"]).get("devices", []):
        hw, dev, conn = d.get("hardwareProperties", {}), d.get("deviceProperties", {}), d.get("connectionProperties", {})
        if hw.get("platform") != "iOS" or not hw.get("udid"):
            continue
        out.append(
            {
                "udid": hw["udid"],
                "name": dev.get("name", "iPhone"),
                "model": hw.get("marketingName", ""),
                "paired": conn.get("pairingState") == "paired",
                "developer_mode": dev.get("developerModeStatus") == "enabled",
            }
        )
    return out


def installed_apps(udid: str) -> dict[str, str]:
    """Apps on the phone, for `phone_open_app("Instagram")`.

    Returns:
        Lowercased app name -> bundle id. Empty if the phone can't be asked right now.
    """
    try:
        apps = _devicectl_json(["device", "info", "apps", "--device", udid, "--include-all-apps"]).get("apps", [])
    except BuildError:
        return {}
    return {a["name"].lower(): a["bundleIdentifier"] for a in apps if a.get("name") and a.get("bundleIdentifier")}


def signing_teams() -> list[tuple[str, str]]:
    """Apple development signing identities in the keychain.

    Returns:
        (team id, certificate name) pairs, without duplicates.
    """
    names = re.findall(r'"(Apple Development: [^"]+)"', run(["security", "find-identity", "-v", "-p", "codesigning"]).stdout)
    teams: dict[str, str] = {}
    for name in dict.fromkeys(names):
        pem = run(["security", "find-certificate", "-c", name, "-p"]).stdout
        subject = subprocess.run(["openssl", "x509", "-noout", "-subject"], input=pem, capture_output=True, text=True).stdout
        m = re.search(r"OU\s*=\s*([A-Z0-9]{10})", subject)
        if m:
            teams.setdefault(m.group(1), name)
    return list(teams.items())


def load_playbooks() -> dict[str, str]:
    """Per-app notes from playbooks/<bundle id>/*.md, served by the phone_app_playbook tool."""
    out = {}
    if PLAYBOOKS_DIR.is_dir():
        for d in sorted(p for p in PLAYBOOKS_DIR.iterdir() if p.is_dir()):
            parts = [f"## {f.name}\n{f.read_text()}" for f in sorted(d.rglob("*.md"))]
            if parts:
                out[d.name] = "\n\n".join(parts)[:30000]
    return out


def write_phone_config(env: dict[str, str]) -> Path:
    """Write the config that gets baked into the Inkbox Remote app bundle.

    Returns:
        Path to .build/phonebridge.json (mode 600; it holds the API key and tokens).
    """
    cfg = {
        "api_key": env["INKBOX_API_KEY"],
        "tunnel": env["AGENT_HANDLE"],
        "control": env["CONTROL_TOKEN"],
        "view": env["VIEW_TOKEN"],
        "port": PHONE_PORT,
        "approval_minutes": 10,  # AI control turns off after this many idle minutes
        "apps": installed_apps(env["IPH_UDID"]),
        "playbooks": load_playbooks(),
    }
    out = BUILD_DIR / "phonebridge.json"
    write_private(out, json.dumps(cfg))
    return out


def build_and_install(env: dict[str, str], on_line=None) -> bool:
    """Compile, sign and install both apps, then open Inkbox Remote.

    Args:
        env: Settings from .env.
        on_line: Called with each "== step" line of the build script, for progress display.

    Returns:
        True when Inkbox Remote is open (or IPH_SKIP_INSTALL=1 left the phone alone); False when
        both apps are installed but the user has to trust the developer first (see TRUST_STEPS).
    """
    ensure_rust_target()
    proj = ensure_wda()
    write_phone_config(env)
    child_env = {
        **os.environ,
        "IPH_UDID": env["IPH_UDID"],
        "IPH_TEAM_ID": env["IPH_TEAM_ID"],
        "IPH_BUNDLE_ID": env["IPH_BUNDLE_ID"],
        "IPH_WDA_PROJECT": str(proj),
        "IPH_STATE_DIR": str(BUILD_DIR),
        "IPH_PYTHON": sys.executable,
    }
    log = BUILD_DIR / "build.log"
    tail: list[str] = []
    with log.open("w") as lf:
        p = subprocess.Popen(
            [str(IOS_DIR / "build-ios.sh")], env=child_env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
        )
        assert p.stdout is not None
        for line in p.stdout:
            lf.write(line)
            lf.flush()
            tail = (tail + [line.rstrip()])[-25:]
            if on_line and line.startswith("== "):
                on_line(line[3:].strip())
        if p.wait() != 0:
            raise BuildError("The build failed. Last lines:\n" + "\n".join(tail) + f"\n\nFull log: {log}")
    if os.environ.get("IPH_SKIP_INSTALL") == "1":
        return True
    if on_line:
        on_line("open Inkbox Remote")
    return launch_remote(env)


def launch_remote(env: dict[str, str]) -> bool:
    """Open Inkbox Remote on the phone.

    Each refused attempt makes iOS show its "Untrusted Developer" alert, so call this once per
    user action, never in a polling loop.

    Returns:
        True once it is open; False while iOS refuses it because the developer isn't trusted yet.

    Raises:
        BuildError: For any other launch failure (phone locked, disconnected, ...).
    """
    r = run(
        ["xcrun", "devicectl", "device", "process", "launch", "--device", env["IPH_UDID"],
         "--terminate-existing", f"{env['IPH_BUNDLE_ID']}.remote"],
        cwd="/tmp",
    )
    if r.returncode == 0:
        return True
    out = (r.stderr + r.stdout).strip()
    if "explicitly trusted by the user" in out:
        return False
    raise BuildError(f"Both apps are installed, but Inkbox Remote didn't open:\n{out[-800:]}")
