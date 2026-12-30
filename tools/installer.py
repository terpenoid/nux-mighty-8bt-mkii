"""Local Linux installation. install.sh holds the checkout lock on fd 9."""
import argparse
import ctypes
import hashlib
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import sysconfig
import tempfile

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / ".venv-app"
MARKER = ".mighty-controller"
SEAL = ".mighty-inventory"
BUILD = "For source builds on Ubuntu: sudo apt install build-essential pkg-config python3-dev libasound2-dev"


def matches(path, value):
    return not path.is_symlink() and path.is_file() and path.read_bytes().rstrip(b"\n") == value.encode()


def identity(path):
    return f"{ROOT}:{ROOT.stat().st_ino}:{path.name}:{path.lstat().st_ino}"


def installed(path):
    return (not path.is_symlink() and path.is_dir() and matches(path / MARKER, str(ROOT))
            and not (path / "pyvenv.cfg").is_symlink() and (path / "pyvenv.cfg").is_file())


def inventory(path):
    # Bind the completed venv to this checkout. A changed or added file vetoes deletion.
    digest = hashlib.sha256(f"{ROOT}:{ROOT.stat().st_ino}:{path.stat().st_ino}".encode())

    def visit(base):
        for item in sorted(base.iterdir()):
            if item == path / SEAL:
                continue
            st = item.lstat()
            if st.st_dev != ROOT.stat().st_dev:
                raise OSError("Unexpected filesystem in environment")
            digest.update(repr((item.relative_to(path), st.st_ino, st.st_mode, st.st_size,
                                st.st_mtime_ns, st.st_ctime_ns)).encode())
            if not item.is_symlink() and item.is_dir():
                visit(item)

    visit(path)
    return digest.hexdigest()


def removable(folder):
    old = folder / "previous"
    return (not folder.is_symlink() and folder.is_dir()
            and matches(folder / ".backup", identity(folder))
            and set(folder.iterdir()) == {folder / ".backup", old}
            and installed(old) and not (old / "bin").is_symlink()
            and not (old / "bin/nux-gui").is_symlink() and (old / "bin/nux-gui").is_file()
            and matches(old / SEAL, inventory(old)))


def empty_pending(folder):
    return (not folder.is_symlink() and folder.is_dir()
            and matches(folder / ".pending", identity(folder))
            and set(folder.iterdir()) == {folder / ".pending"})


def prune(backups):
    for folder in backups:
        if not (removable(folder) or empty_pending(folder)):
            raise OSError(f"Backup changed. Inspect {folder} manually.")
        shutil.rmtree(folder)


def clean(backups, dry_run):
    if not backups:
        print("No managed backups or leftovers to remove.")
        return
    for folder in backups:
        print("Would remove", folder)
    if dry_run:
        return
    print("Delete these items? Type yes to confirm: ", end="")
    if sys.stdin.readline().strip() != "yes":
        print("Cancelled. Nothing removed.")
        return
    prune(backups)
    print("Backup cleanup complete.")


def check(verbose):
    try:
        import venv
        import ensurepip
        pip = ensurepip.version()
    except (ImportError, OSError):
        sys.exit("Required venv or pip missing. On Ubuntu: sudo apt install python3-venv")
    try:
        ctypes.CDLL("libasound.so.2")
    except OSError:
        sys.exit("Install the required ALSA runtime (Ubuntu 24.04+: libasound2t64).")
    print(f"      Python {sys.version.split()[0]} detected. ALSA runtime available.")
    if verbose:
        print(sys.executable, "bundled pip", pip)
    if not (shutil.which("c++") and shutil.which("pkg-config")
            and Path(sysconfig.get_path("include"), "Python.h").is_file()
            and subprocess.call(["pkg-config", "--exists", "alsa"]) == 0):
        print("      Some build tools or headers are missing. A compatible wheel may still work.")
        print("     ", BUILD)
    if not shutil.which("arecord"):
        print("      Optional: install alsa-utils for USB audio tuning.")


def run(*args, verbose=False):
    # Stop the whole build group before rolling back. Do not retain pip logs.
    with subprocess.Popen(args, start_new_session=True, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True, errors="replace", pass_fds=(9,)) as proc:
        lines = []
        try:
            for line in proc.stdout:
                line = re.sub(r"\S+://\S+|(?i:password|token|secret|authorization)\s*[:=].*",
                              "[redacted]", line.rstrip())
                if verbose:
                    print(line)
                lines.append(line)
            proc.wait()
        except KeyboardInterrupt:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
            raise
    if not verbose:
        for line in lines:
            if proc.returncode or "warning" in line.lower():
                print(line)
    if proc.returncode:
        raise RuntimeError(f"{Path(args[0]).name} exited with status {proc.returncode}")
    return "\n".join(lines)


VERIFY = """
import json
from importlib.resources import files
from importlib.metadata import version
import mido, rtmidi, shiboken6
from nux import desktop
from nux.identity import DESKTOP, PALETTES, asset
for palette in (*PALETTES, DESKTOP):
    if not asset(palette).is_file() or (not palette.startswith("mono") and not asset(palette, "png").is_file()):
        raise SystemExit("Missing application icon: " + palette)
if rtmidi.API_LINUX_ALSA not in rtmidi.get_compiled_api():
    raise SystemExit("RtMidi needs ALSA support.")
for name in ("editor_catalog", "semantic_catalog", "demo_bank"):
    json.loads(files("nux").joinpath(name + ".json").read_text(encoding="utf-8"))
print(version("nux-controller"))
"""


def install(backups, verbose):
    hold = Path(tempfile.mkdtemp(prefix=".venv-app-save.", dir=ROOT))
    previous = hold / "previous"
    pending = hold / ".pending"
    token = identity(hold)
    pending.write_text(token + "\n")
    stage = "preparing the environment"
    print("[2/4] Preparing the application environment...")
    created = None
    old_present = APP.exists()
    try:
        if old_present:
            APP.rename(previous)
        APP.mkdir()
        created = APP.stat().st_ino
        (APP / ".mighty-owner").write_text(token + "\n")
        run(sys.executable, "-I", "-m", "venv", APP, verbose=verbose)
        py = APP / "bin/python"
        stage = "installing the application and dependencies"
        print("[3/4] Installing Mighty Controller and dependencies...")
        print("      Downloading Qt or building RtMidi can take several minutes.")
        with tempfile.TemporaryDirectory(dir=hold) as tmp:
            source = Path(tmp)
            for name in ("pyproject.toml", "README.md", "LICENSE"):
                shutil.copyfile(ROOT / name, source / name)
            shutil.copytree(ROOT / "src/nux", source / "src/nux", symlinks=True)
            run(py, "-I", "-m", "pip", "install", f"{source}[gui]", verbose=verbose)
        stage = "verifying the installation"
        print("[4/4] Verifying the installation...")
        run(py, "-I", "-m", "pip", "check", verbose=verbose)
        version = run(py, "-I", "-c", VERIFY).splitlines()[-1]
        for name in ("nux", "nux-gui"):
            run(APP / "bin" / name, "--help")
        (APP / MARKER).write_text(str(ROOT) + "\n")
        (APP / SEAL).write_text(inventory(APP) + "\n")
    except (Exception, KeyboardInterrupt) as exc:
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        print(f"Installation failed while {stage}: {str(exc) or 'interrupted'}", file=sys.stderr)
        print("Check Python venv support, connectivity, build requirements and Qt libraries.")
        partial = hold / "incomplete"
        if (created is not None and not APP.is_symlink() and APP.is_dir()
                and APP.lstat().st_ino == created and matches(APP / ".mighty-owner", token)
                and not os.path.lexists(partial)):
            APP.rename(partial)
        if installed(previous) and not os.path.lexists(APP):
            previous.rename(APP)
            print("Restored the previous installation.")
        elif old_present or os.path.lexists(APP):
            sys.exit(f"Recovery stopped. Inspect {hold}/previous. Move it back only to a free "
                     ".venv-app path after verification. See docs/development.md.")
        else:
            print("No earlier installation to restore.")
        if (matches(pending, token) and not partial.is_symlink() and partial.is_dir()
                and partial.lstat().st_ino == created and matches(partial / ".mighty-owner", token)):
            shutil.rmtree(partial)
        if empty_pending(hold):
            pending.unlink()
            hold.rmdir()
        elif hold.exists():
            print("Manual inspection required:", hold)
        sys.exit(1)
    if previous.exists():
        pending.rename(hold / ".backup")
        print("Previous installation saved in", hold.name)
    else:
        pending.unlink()
        hold.rmdir()
    print(f"\nMighty Controller {version} installed successfully.")
    print("Launch the editor: ./run.sh\nTry Demo mode:     ./run.sh --demo")
    if old_present:
        if not removable(hold):
            print("Legacy or modified backup. Retain it for manual review.")
        prune(backups)


def main():
    parser = argparse.ArgumentParser(prog="./install.sh", allow_abbrev=False, description="Install Mighty Controller locally.")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--cleanup", action="store_true", help="offer to delete verified backups")
    modes.add_argument("--check", action="store_true", help="check local prerequisites only")
    parser.add_argument("--dry-run", action="store_true", help="preview --cleanup without changes")
    parser.add_argument("--verbose", action="store_true", help="show pip output")
    parser.add_argument("--python", metavar="PATH", help="choose the Python interpreter")
    args = parser.parse_args()
    if args.python and "--python" not in sys.argv:
        parser.error("use --python PATH")
    if args.dry_run and not args.cleanup:
        parser.error("--dry-run requires --cleanup")
    backups = []
    for folder in sorted(ROOT.glob(".venv-app-save.*")):
        if folder.is_symlink() or not folder.is_dir():
            continue
        if empty_pending(folder):
            backups.append(folder)
            continue
        if matches(folder / ".pending", identity(folder)):
            sys.exit(f"Interrupted installation in {folder}. Inspect .venv-app and previous. "
                     "Follow docs/development.md before retrying.")
        if removable(folder):
            backups.append(folder)
        else:
            print("Leaving unverified files for manual review:", folder.name)
    if args.cleanup:
        return clean(backups, args.dry_run)
    if os.path.lexists(APP) and not installed(APP):
        sys.exit("Unrecognized or incomplete .venv-app. Inspect and move it aside first.")
    print("Mighty Controller — Installation")
    print("Checking system requirements..." if args.check else "[1/4] Checking system requirements...")
    check(args.verbose)
    if args.check:
        print("Basic checks complete. Wheel availability and Qt desktop support are not tested.")
        return
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    install(backups, args.verbose)


if __name__ == "__main__":
    try:
        main()
    except OSError as error:
        sys.exit(f"File operation failed: {error}. Inspect the checkout before retrying. See docs/development.md.")
