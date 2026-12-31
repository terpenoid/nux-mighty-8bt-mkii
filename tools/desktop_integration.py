"""Register one user-owned XDG launcher. Never execute its Exec field."""
import argparse
from hashlib import sha256
import os
import signal
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from nux.identity import APP_ID, DESKTOP, NAME, PALETTES, asset
sys.path.pop(0)


def paths():
    data = Path(os.environ.get("XDG_DATA_HOME", ""))
    if not data.is_absolute():
        data = Path.home() / ".local/share"
    return (data / "applications" / f"{APP_ID}.desktop",
            data / "icons/hicolor/scalable/apps" / f"{APP_ID}.svg")


def launcher(root, mode):
    return root / (".venv/bin/nux-gui" if mode == "dev" else "run.sh")


def command(path):
    # Exec token escaping happens after desktop string unescaping.
    if any(ord(c) < 32 or c == "=" for c in str(path)):
        raise ValueError("Move the checkout to a path without control characters or '='.")
    quoted = "".join(("\\" if c in '\\"$`' else "") + c for c in str(path))
    # GIO checks argv[0] for existence before expanding literal percent signs.
    prefix = "/usr/bin/env " if "%" in quoted else ""
    return prefix + '"' + quoted.replace("\\", "\\\\").replace("%", "%%") + '"'


# Keep the original template byte-exact. Only recognized releases can own an icon.
LEGACY = {
    "amber-dark": "3cdf6684f4256fb7935448b5f0fcf500a23863768808179add9b6827ea252d1d",
    "amber-light": "7f5cdcaa5687b0835886df21c571cd06b7dcfb4ad6d2dd62ae23029b17b55294",
    "mono-dark": "63046476ff36cd71160826695422ce80a95c19cb574a05f9705bd1f42abab3b8",
    "mono-light": "47cc253c865e9044b0e75f020c9bcd111f28805a3e5d72249928afe5d6e36ef1",
}
# Retain approved digests here when replacing packaged artwork in later releases.
PREVIOUS = {DESKTOP: {"37943f4de825602a332e7acbad0e43a3c71b12c3a80ea5d1df8b9c4589e65d1f"}}


def legacy_entry(root, mode, palette):
    exe = command(launcher(root, mode))
    return f"""[Desktop Entry]
Type=Application
Name={NAME}
Comment=Edit guitar tones and control the Mighty 8BT MKII
Exec={exe}
Icon={APP_ID}
Terminal=false
Categories=AudioVideo;Audio;Music;
StartupWMClass={APP_ID}
Actions=Demo;
X-MightyController-Root={os.fsencode(root).hex()}
X-MightyController-Mode={mode}
X-MightyController-Icon={palette}

[Desktop Action Demo]
Name=Launch Demo Mode
Exec={exe} --demo
""".encode()


def entry(root, mode, palette, digest=None):
    icon = str(paths()[1])
    if any(ord(c) < 32 for c in icon):
        raise ValueError("Control characters in the icon path are unsupported.")
    icon = icon.replace("\\", "\\\\")
    digest = digest or sha256(asset(palette).read_bytes()).hexdigest()
    return legacy_entry(root, mode, palette).replace(
        f"Icon={APP_ID}\n".encode(), f"Icon={icon}\n".encode(), 1
    ).replace(b"\n[Desktop Action Demo]", (
        f"X-MightyController-Format=2\nX-MightyController-SHA256={digest}\n\n[Desktop Action Demo]"
    ).encode())


def read(path):
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError(f"Refusing symlink in {path}")
    if not path.exists():
        return None
    if not path.is_file() or path.stat().st_uid != os.getuid() or path.stat().st_size > 65536:
        raise ValueError(f"Foreign file: {path}")
    return path.read_bytes()


def registered(raw):
    fields = dict(line.split("=", 1) for line in raw.decode().splitlines()
                  if line.startswith("X-MightyController-") and "=" in line)
    root = Path(os.fsdecode(bytes.fromhex(fields.get("X-MightyController-Root", ""))))
    mode = fields.get("X-MightyController-Mode")
    palette = fields.get("X-MightyController-Icon")
    version = fields.get("X-MightyController-Format")
    if root.is_absolute() and mode in ("user", "dev"):
        if version is None and palette in LEGACY and raw == legacy_entry(root, mode, palette):
            return root, mode, palette, LEGACY[palette], True
        if version == "2" and palette in (*PALETTES, DESKTOP):
            digest = fields.get("X-MightyController-SHA256")
            known = {sha256(asset(palette).read_bytes()).hexdigest(), *PREVIOUS.get(palette, ())}
            if digest in known and raw == entry(root, mode, palette, digest):
                return root, mode, palette, digest, False
    raise ValueError("Foreign or modified desktop entry. Inspect it manually.")


def ready(mode, *, probe=True):
    env = ROOT / (".venv" if mode == "dev" else ".venv-app")
    gui = env / "bin/nux-gui"
    python = env / "bin/python"
    if mode == "user":
        script = launcher(ROOT, mode)
        if not script.is_file():
            raise ValueError("Missing run.sh. Restore it from the project source.")
        if not os.access(script, os.X_OK):
            raise ValueError("run.sh is not executable. Run chmod +x run.sh in the project directory "
                             "and check that the filesystem allows execution.")
        if not os.path.lexists(env):
            raise ValueError("Missing .venv-app. Run ./install.sh first.")
        if read(env / ".mighty-controller") != os.fsencode(ROOT) + b"\n":
            return False
    if env.is_symlink() or (env / "bin").is_symlink() or gui.is_symlink():
        return False
    for path in (python, gui, launcher(ROOT, mode)):
        if not path.is_file() or not os.access(path, os.X_OK):
            return False
    # A moved venv may still have an executable launcher with a stale shebang.
    if os.fsencode(env / "bin/") not in gui.read_bytes()[:4096]:
        return False
    if not probe:
        return True
    script = """
from pathlib import Path
import sys, nux, nux.identity, PySide6.QtWidgets
env, source = map(Path, sys.argv[1:])
package = Path(nux.__file__).resolve()
sys.exit(not (Path(sys.prefix) == env and
              (package == source if env.name == '.venv' else package.is_relative_to(env))))
"""
    return subprocess.run([python, "-I", "-B", "-c", script, env, ROOT / "src/nux/__init__.py"],
                          stderr=subprocess.DEVNULL, timeout=15).returncode == 0


def replace(path, before, after):
    if before == after:
        return
    if read(path) != before:
        raise ValueError(f"File changed during registration: {path}")
    if after is None:
        path.unlink()
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        stream.write(after)
    try:
        if before is None:
            os.link(tmp, path)
        else:
            tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def update(desktop, raw, new_entry, icon, svg, new_icon):
    # Defer ordinary termination across the two atomic file replacements.
    blocked = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGINT, signal.SIGTERM})
    try:
        replace(icon, svg, new_icon)
        try:
            replace(desktop, raw, new_entry)
        except (OSError, ValueError, KeyboardInterrupt):
            replace(icon, new_icon, svg)
            raise
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, blocked)


def notify_kde_icons():
    desktops = os.environ.get("XDG_CURRENT_DESKTOP", "").upper().split(":")
    if "KDE" not in desktops and os.environ.get("KDE_FULL_SESSION", "").lower() not in ("true", "1"):
        print("Skipping icon notification outside KDE.")
        return
    if not os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
        print("Warning: no session bus address for KDE icon notification.", file=sys.stderr)
        return

    # KIconLoader::emitChange broadcasts one group per signal, without a reply.
    for group in (0, 3):  # Desktop, Small
        try:
            subprocess.run(["dbus-send", "--session", "--type=signal", "/KIconLoader",
                            "org.kde.KIconLoader.iconChanged", f"int32:{group}"],
                           check=True, timeout=2, stderr=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError) as exc:
            print(f"Warning: could not send KDE icon notification ({exc}).", file=sys.stderr)
            return
    print("Sent KDE icon refresh signals.")


def main():
    parser = argparse.ArgumentParser(prog="./desktop.sh", description=__doc__)
    actions = parser.add_mutually_exclusive_group(required=True)
    for action in ("status", "install", "remove"):
        actions.add_argument("--" + action, action="store_true")
    actions.add_argument("--refresh-icons", action="store_true",
                         help="request a KDE icon refresh for this registration without changing files")
    parser.add_argument("--dev", action="store_true", help="use this checkout's editable .venv")
    parser.add_argument("--switch", action="store_true", help="allow changing the installed mode")
    parser.add_argument("--palette", choices=(DESKTOP, *PALETTES), help="F1b-C by default, or a transparent variant")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if not args.install and (args.dev or args.switch or args.palette):
        parser.error("--dev, --switch and --palette require --install")
    desktop, icon = paths()
    print(f"Application ID: {APP_ID}\nDesktop entry: {desktop}\nIcon: {icon}")
    raw, svg = read(desktop), read(icon)
    mode = "dev" if args.dev else "user"
    palette = args.palette or DESKTOP
    if raw is not None:
        owner, prior, variant, digest, legacy = registered(raw)
        target = launcher(owner, prior)
        print(f"Installed: {prior} ({variant})\nLauncher: {target}")
        print("Executable:", target.is_file() and os.access(target, os.X_OK))
        if owner != ROOT:
            raise ValueError("Different checkout. Remove the registration from its original checkout.")
        print("Checkout matches.")
        if legacy:
            print("Legacy theme-name registration. Reinstall to migrate to F1b-C.")
        if svg is not None and sha256(svg).hexdigest() != digest:
            raise ValueError("Modified or foreign icon. Inspect it manually.")
        if svg is None:
            if legacy:
                raise ValueError("Missing legacy icon. Verify the registration manually.")
            print("Icon missing. Reinstall to repair.")
        if args.refresh_icons:
            if svg is None:
                raise ValueError("Reinstall the missing icon before refreshing.")
            if not args.dry_run:
                notify_kde_icons()
            return 0
        if args.status:
            if not ready(prior, probe=False):
                raise ValueError("Stale launcher. Check the mount, environment and installation.")
            return int(svg is None)
        if args.install and mode != prior and not args.switch:
            raise ValueError(f"Switch from {prior} to {mode} requires --switch.")
        if not legacy:
            palette = args.palette or variant
    else:
        print("Not installed.")
        if svg is not None:
            raise ValueError("Unowned icon. Inspect it manually.")
        if not args.install:
            return 0
    if args.remove:
        print("Remove the listed registration only.")
        new_entry = new_icon = None
    else:
        print(f"Register {mode} ({palette}): {launcher(ROOT, mode)}")
        if not ready(mode, probe=not args.dry_run):
            raise ValueError("Check the editable .venv for this checkout." if args.dev
                             else "Incomplete or stale .venv-app. See Updates and recovery in docs/development.md.")
        new_entry = entry(ROOT, mode, palette)
        new_icon = asset(palette).read_bytes()
    if args.dry_run:
        print("Dry run. No changes.")
        return 0
    if raw == new_entry and svg == new_icon:
        print("Registration unchanged.")
        return 0
    update(desktop, raw, new_entry, icon, svg, new_icon)
    notify_kde_icons()
    print("Registration removed." if args.remove else "Registration complete.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        sys.exit(f"Desktop integration: {exc}")
