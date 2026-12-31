"""Offline checks for the desktop launcher, identity and packaged artwork."""
import hashlib
import importlib.util
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET

from unittest.mock import Mock, call as invocation

import pytest

from nux import identity

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def tool(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("registration", ROOT / "tools/desktop_integration.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.delenv("KDE_FULL_SESSION", raising=False)
    monkeypatch.delenv("XDG_CURRENT_DESKTOP", raising=False)
    monkeypatch.delenv("DBUS_SESSION_BUS_ADDRESS", raising=False)
    module.ROOT = tmp_path / 'Mighty гітара 50% "$HOME" `test`'
    module.ROOT.mkdir()
    return module


def call(tool, monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["desktop.sh", *args])
    return tool.main()


def test_paths_and_missing_install(tool, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", "relative")
    entry, icon = tool.paths()
    assert entry == Path.home() / ".local/share/applications" / (identity.APP_ID + ".desktop")
    assert icon.name == identity.APP_ID + ".svg"
    assert call(tool, monkeypatch, "--status") == 0
    shutil.copy(ROOT / "run.sh", tool.ROOT)
    for extra, message in [([], r"Missing \.venv-app.*install\.sh"), (["--dev"], "editable")]:
        with pytest.raises(ValueError, match=message):
            call(tool, monkeypatch, "--install", *extra)
    assert not entry.parent.exists() and not icon.parent.exists()


@pytest.mark.parametrize("problem, message", [
    ("missing", r"Missing run\.sh"),
    ("permissions", r"chmod \+x run\.sh"),
    ("incomplete", r"Incomplete or stale \.venv-app"),
])
def test_user_launcher_diagnostics(tool, monkeypatch, problem, message):
    script = tool.ROOT / "run.sh"
    if problem != "missing":
        script.write_text("#!/bin/bash\n")
        script.chmod(0o644 if problem == "permissions" else 0o755)
    (tool.ROOT / ".venv-app").mkdir()
    before = {p: p.stat().st_mode for p in tool.ROOT.rglob("*")}
    with pytest.raises(ValueError, match=message):
        call(tool, monkeypatch, "--install")
    assert before == {p: p.stat().st_mode for p in tool.ROOT.rglob("*")}
    assert not any(path.exists() for path in tool.paths())


@pytest.mark.parametrize("dev", [True, False])
def test_registration(tool, dev, monkeypatch):
    monkeypatch.setattr(tool, "ready", lambda mode, **kwargs: True)
    entry, icon = tool.paths()
    args = ["--install"] + (["--dev"] if dev else [])
    call(tool, monkeypatch, *args, "--dry-run")
    assert not entry.exists() and not icon.exists()
    call(tool, monkeypatch, *args)
    original = (entry.stat().st_ino, icon.stat().st_ino)
    call(tool, monkeypatch, *args)
    assert original == (entry.stat().st_ino, icon.stat().st_ino)
    assert call(tool, monkeypatch, "--status") == 0
    assert icon.read_bytes() == identity.asset(identity.DESKTOP).read_bytes()
    text = entry.read_text()
    assert "Actions=Demo;" in text and "Name=Launch Demo Mode" in text
    assert "StartupWMClass=" + identity.APP_ID in text
    commands = [line[5:] for line in text.splitlines() if line.startswith("Exec=")]
    name = ".venv/bin/nux-gui" if dev else "run.sh"
    assert commands[1] == commands[0] + " --demo"
    assert '50%%' in commands[0] and '\\\\$HOME' in commands[0]
    assert shlex.split(commands[0].replace("%%", "%").replace("\\\\", "\\")
                       .replace("\\$", "$").replace("\\`", "`")) == ["/usr/bin/env", str(tool.ROOT / name)]
    if shutil.which("desktop-file-validate"):
        subprocess.run(["desktop-file-validate", entry], check=True)
    switch = ["--install"] + ([] if dev else ["--dev"])
    with pytest.raises(ValueError, match="--switch"):
        call(tool, monkeypatch, *switch)
    call(tool, monkeypatch, *switch, "--switch", "--palette", "mono-light")
    assert icon.read_bytes() == identity.asset("mono-light").read_bytes()
    assert len(list(entry.parent.glob("*.desktop"))) == 1
    monkeypatch.setattr(tool, "ready", lambda mode, **kwargs: False)
    with pytest.raises(ValueError, match="Stale"):
        call(tool, monkeypatch, "--status")
    call(tool, monkeypatch, "--remove", "--dry-run")
    assert entry.exists() and icon.exists()
    call(tool, monkeypatch, "--remove")
    assert not entry.exists() and not icon.exists()


@pytest.mark.parametrize("damage", ["entry", "icon", "checkout", "symlink", "parent"])
def test_foreign_files(tool, monkeypatch, damage):
    monkeypatch.setattr(tool, "ready", lambda mode, **kwargs: True)
    call(tool, monkeypatch, "--install")
    entry, icon = tool.paths()
    if damage == "entry":
        entry.write_text("[Desktop Entry]\nName=Other\n")
    elif damage == "icon":
        icon.write_text("custom")
    elif damage == "checkout":
        tool.ROOT = tool.ROOT.parent / "other"
    else:
        path = entry if damage == "symlink" else icon.parent
        original = path.with_name("original")
        path.rename(original)
        path.symlink_to(original)
    before = entry.read_bytes(), icon.read_bytes()
    for action in ("--remove", "--install"):
        with pytest.raises(ValueError):
            call(tool, monkeypatch, action)
    assert (entry.read_bytes(), icon.read_bytes()) == before


def test_svg_geometry():
    original = identity.asset("amber-dark").read_bytes()
    assert hashlib.sha256(original).hexdigest() == "3cdf6684f4256fb7935448b5f0fcf500a23863768808179add9b6827ea252d1d"
    colors = [("#F3F5F7", "#FFAE37"), ("#17212B", "#DE7100"),
              ("#F3F5F7", "#F3F5F7"), ("#17212B", "#17212B")]
    for palette, (body, accent) in zip(identity.PALETTES, colors):
        svg = identity.asset(palette).read_text()
        assert ET.fromstring(svg).get("viewBox") == "-32 -32 64 64"
        assert svg == original.decode().replace("#F3F5F7", body).replace("#FFAE37", accent)


def test_render_and_png_fallback(monkeypatch, tmp_path):
    from PySide6.QtWidgets import QApplication
    from PySide6.QtGui import QIcon
    from PySide6.QtCore import QSize
    app = QApplication.instance() or QApplication([])
    for palette in identity.PALETTES:
        icon = QIcon(str(identity.asset(palette)))
        for side in (16, 22, 24, 32, 48, 64, 128, 256, 512):
            image = icon.pixmap(QSize(side, side), 1.0).toImage()
            assert image.size() == QSize(side, side)
            assert image.pixelColor(0, 0).alpha() == 0
            assert image.pixelColor(side // 2, round(side * .55)).alpha() > 0
        assert icon.pixmap(QSize(32, 32), 2.0).size() == QSize(64, 64)
    asset = identity.asset
    monkeypatch.setattr(identity, "asset", lambda p, suffix="svg":
                        tmp_path / "missing.svg" if suffix == "svg" else asset(p, suffix))
    for dark in (True, False):
        assert not identity.window_icon(dark).pixmap(48, 48).isNull()


def test_demo_identity_and_settings(tmp_path):
    code = """
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QTimer, QSettings
from nux import desktop, identity
app = QApplication([])
settings = QSettings('NUX Controller', 'Mighty 8BT MKII')
settings.setValue('test/sentinel', 'preserved')
settings.sync()
seen = []
def poll():
    for w in app.topLevelWidgets():
        if isinstance(w, desktop.Window) and w.demo and w.confirmed:
            assert w.settings.fileName() == settings.fileName()
            assert w.settings.value('test/sentinel') == 'preserved'
            assert QApplication.instance() is app
            assert app.applicationName() == app.desktopFileName() == identity.APP_ID
            assert app.applicationDisplayName() == 'Mighty Controller'
            w.open_drum()
            w.open_manager()
            for widget in (w, w.drum, w.manager):
                assert not widget.windowIcon().pixmap(32, 32).isNull()
            seen.append(True)
            w.manager.close()
            w.drum.close()
            w.close()
            return
    QTimer.singleShot(50, poll)
QTimer.singleShot(50, poll)
QTimer.singleShot(10000, lambda: app.exit(3))
assert desktop.launch(True) == 0 and seen
"""
    subprocess.run([sys.executable, "-c", code], cwd=tmp_path, timeout=20, check=True,
                   env={**os.environ, "XDG_CONFIG_HOME": str(tmp_path), "QT_QPA_PLATFORM": "offscreen"})


def legacy(tool, monkeypatch, palette="amber-dark", mode="dev"):
    monkeypatch.setattr(tool, "ready", lambda mode, **kwargs: True)
    entry, icon = tool.paths()
    for path in (entry, icon):
        path.parent.mkdir(parents=True, exist_ok=True)
    entry.write_bytes(tool.legacy_entry(tool.ROOT, mode, palette))
    icon.write_bytes(identity.asset(palette).read_bytes())
    return entry, icon


@pytest.mark.parametrize("palette", identity.PALETTES)
@pytest.mark.parametrize("mode", ("dev", "user"))
def test_migration(tool, monkeypatch, palette, mode):
    entry, icon = legacy(tool, monkeypatch, palette, mode)
    old = entry.read_bytes(), icon.read_bytes()
    args = ["--install"] + (["--dev"] if mode == "dev" else [])
    call(tool, monkeypatch, *args, "--dry-run")
    assert old == (entry.read_bytes(), icon.read_bytes())
    call(tool, monkeypatch, *args)
    data = icon.read_bytes()
    assert data == identity.asset("C").read_bytes()
    assert hashlib.sha256(data).hexdigest() == "37943f4de825602a332e7acbad0e43a3c71b12c3a80ea5d1df8b9c4589e65d1f"
    assert f"Icon={icon}\n" in entry.read_text()
    assert tool.registered(entry.read_bytes()) == (tool.ROOT, mode, "C", hashlib.sha256(data).hexdigest(), False)
    assert call(tool, monkeypatch, "--status") == 0
    call(tool, monkeypatch, "--remove")
    assert not entry.exists() and not icon.exists()


@pytest.mark.parametrize("damage", ["entry", "svg", "foreign", "missing"])
def test_protect_legacy(tool, monkeypatch, damage):
    entry, icon = legacy(tool, monkeypatch)
    if damage == "entry":
        entry.write_bytes(entry.read_bytes() + b"# local edit\n")
    elif damage == "svg":
        icon.write_bytes(identity.asset("mono-light").read_bytes())
    elif damage == "foreign":
        entry.write_bytes(tool.legacy_entry(tool.ROOT.parent, "dev", "amber-dark"))
    else:
        icon.unlink()
    before = tool.read(entry), tool.read(icon)
    for args in (["--install", "--dev"], ["--remove"]):
        with pytest.raises(ValueError):
            call(tool, monkeypatch, *args)
        assert before == (tool.read(entry), tool.read(icon))


@pytest.mark.parametrize("failure", [OSError, KeyboardInterrupt])
def test_migration_rollback(tool, monkeypatch, failure, kde):
    entry, icon = legacy(tool, monkeypatch)
    original = entry.read_bytes(), icon.read_bytes()
    replace = tool.replace

    def fail(path, before, after):
        if path == entry:
            assert icon.read_bytes() == identity.asset("C").read_bytes()
            raise failure
        replace(path, before, after)

    monkeypatch.setattr(tool, "replace", fail)
    with pytest.raises(failure):
        call(tool, monkeypatch, "--install", "--dev")
    assert original == (entry.read_bytes(), icon.read_bytes())
    kde.assert_not_called()


def test_artwork_upgrade_and_digest_guard(tool, monkeypatch, tmp_path):
    entry, icon = legacy(tool, monkeypatch)
    call(tool, monkeypatch, "--install", "--dev")
    replacement = tmp_path / "future.svg"
    replacement.write_bytes(icon.read_bytes() + b"\n")
    monkeypatch.setattr(tool, "asset", lambda variant: replacement)
    call(tool, monkeypatch, "--install", "--dev")
    assert icon.read_bytes() == replacement.read_bytes()
    digest = hashlib.sha256(icon.read_bytes()).hexdigest()
    entry.write_text(entry.read_text().replace(digest, "0" * 64))
    with pytest.raises(ValueError):
        call(tool, monkeypatch, "--remove")


@pytest.mark.parametrize("dark", [True, False])
@pytest.mark.parametrize("raster", [True, False])
def test_adaptive_artwork(dark, raster, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QApplication
    from PySide6.QtGui import QIcon
    from PySide6.QtCore import QSize
    app = QApplication.instance() or QApplication([])
    asset = identity.asset
    if raster:
        monkeypatch.setattr(identity, "asset", lambda p, suffix="svg":
                            tmp_path / "none.svg" if suffix == "svg" else asset(p, suffix))
    icon = identity.window_icon(dark)
    assert icon.availableSizes()
    for scale in (1, 2):
        for side in (16, 22, 24, 32, 48, 64, 128, 256):
            px = side * scale
            pixmap = icon.pixmap(QSize(side, side), scale)
            assert pixmap.size() == QSize(px, px) and pixmap.devicePixelRatio() == scale
            image = pixmap.toImage()
            assert image.pixelColor(0, 0).alpha() == 0
            assert (image.pixelColor(px // 10, px // 2).alpha() > 128) == (side >= 32)
            palette = ("amber-dark" if dark else "amber-light") if side <= 24 else "C"
            reference = QIcon(str(asset(palette, "png" if raster else "svg"))).pixmap(QSize(px, px), 1.0).toImage()
            image.setDevicePixelRatio(1)
            assert image == reference


@pytest.fixture
def kde(tool, monkeypatch):
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "Other:KDE")
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/nonexistent-test-bus")
    run = Mock()
    monkeypatch.setattr(subprocess, "run", run)
    return run


@pytest.mark.parametrize("args", [[], ["--dev"]])
def test_icon_signals(tool, monkeypatch, kde, args):
    monkeypatch.setattr(tool, "ready", lambda mode, **kwargs: True)
    entry, icon = tool.paths()
    expected = [
        invocation(["dbus-send", "--session", "--type=signal", "/KIconLoader",
                    "org.kde.KIconLoader.iconChanged", f"int32:{group}"],
                   check=True, timeout=2, stderr=subprocess.DEVNULL)
        for group in (0, 3)
    ]

    def verify(*options, installed=True):
        def check_files(*a, **kw):
            assert entry.exists() == icon.exists() == installed
            if installed:
                assert tool.registered(entry.read_bytes())[3] == hashlib.sha256(icon.read_bytes()).hexdigest()
        kde.side_effect = check_files
        assert call(tool, monkeypatch, *options) == 0
        assert kde.call_args_list == expected
        kde.reset_mock()

    verify("--install", *args)
    call(tool, monkeypatch, "--install", *args)
    kde.assert_not_called()
    verify("--install", *args, "--palette", "mono-light")
    verify("--install", "--switch", *([] if args else ["--dev"]))
    icon.unlink()
    verify("--install", *([] if args else ["--dev"]))
    with monkeypatch.context() as patch:
        patch.setattr(tool, "update", Mock(side_effect=AssertionError))
        verify("--refresh-icons")
    verify("--remove", installed=False)
    call(tool, monkeypatch, "--remove")
    call(tool, monkeypatch, "--refresh-icons")
    kde.assert_not_called()


def test_no_external_calls(tool, monkeypatch, kde):
    env = tool.ROOT / ".venv/bin"
    env.mkdir(parents=True)
    for name in ("python", "nux-gui"):
        path = env / name
        path.write_text(f"#!{env}/python")
        path.chmod(0o700)
    entry, icon = tool.paths()
    for path in (entry, icon):
        path.parent.mkdir(parents=True, exist_ok=True)
    entry.write_bytes(tool.entry(tool.ROOT, "dev", "C"))
    icon.write_bytes(identity.asset("C").read_bytes())
    for args in (["--status"], ["--install", "--dev", "--dry-run"],
                 ["--remove", "--dry-run"], ["--refresh-icons", "--dry-run"]):
        assert call(tool, monkeypatch, *args) == 0
    with pytest.raises(SystemExit) as result:
        call(tool, monkeypatch, "--help")
    assert result.value.code == 0
    kde.assert_not_called()


@pytest.mark.parametrize("error", [FileNotFoundError("dbus-send"), subprocess.TimeoutExpired("dbus-send", 2),
                                   subprocess.CalledProcessError(1, "dbus-send")])
def test_notification_failure(tool, monkeypatch, kde, error, capsys):
    monkeypatch.setattr(tool, "ready", lambda mode, **kwargs: True)
    kde.side_effect = error
    assert call(tool, monkeypatch, "--install") == 0
    assert kde.called and "Warning" in capsys.readouterr().err
    entry, icon = tool.paths()
    assert entry.read_bytes() == tool.entry(tool.ROOT, "user", "C")
    assert icon.read_bytes() == identity.asset("C").read_bytes()
    assert call(tool, monkeypatch, "--remove") == 0
    assert not entry.exists() and not icon.exists()


@pytest.mark.parametrize("missing", ["KDE", "bus"])
def test_optional_session(tool, monkeypatch, kde, missing):
    if missing == "bus":
        monkeypatch.delenv("DBUS_SESSION_BUS_ADDRESS")
    else:
        monkeypatch.setenv("XDG_CURRENT_DESKTOP", "GNOME")
    monkeypatch.setattr(tool, "ready", lambda mode, **kwargs: True)
    assert call(tool, monkeypatch, "--install") == 0
    assert all(path.exists() for path in tool.paths())
    kde.assert_not_called()
