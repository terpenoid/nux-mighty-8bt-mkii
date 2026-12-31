"""Offline shell checks in disposable checkouts. Never run pip against a real index."""
from pathlib import Path
import os
import shutil
import subprocess
import sys

import pytest


def test_cli_without_qt(tmp_path):
    code = """
import sys
sys.modules['PySide6'] = None
from nux import cli, gui_entry
assert gui_entry.main(['--demo']) == 1
cli.main(['model', 'list', 'amp'])
"""
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run([sys.executable, "-B", "-c", code], cwd=tmp_path,
                            env={**os.environ, "HOME": str(tmp_path), "PYTHONPATH": str(root / "src")},
                            check=True, capture_output=True, text=True)
    assert "PySide6" in result.stderr and "./install.sh" in result.stderr
    assert "docs/development.md" in result.stderr and "pip install -e" not in result.stderr
    assert "Hiwire" in result.stdout
    assert not list(tmp_path.iterdir())


@pytest.fixture
def checkout(tmp_path):
    root = tmp_path / "Mighty тест"
    root.mkdir()
    (root / "tools").mkdir()
    for name in ("install.sh", "run.sh", "tools/installer.py"):
        shutil.copy(Path(__file__).resolve().parents[1] / name, root / name)
    return root


def invoke(root, name, *args):
    return subprocess.run([root / name, *args], cwd=root.parent, text=True,
                          capture_output=True, env={**os.environ, "PIP_NO_INDEX": "1"})


def executable(path, body):
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(0o755)


def test_diagnostics(checkout):
    assert invoke(checkout, "install.sh", "--help").returncode == 0
    assert invoke(checkout, "install.sh", "--python").returncode != 0
    assert invoke(checkout, "install.sh", "--unknown").returncode != 0
    assert invoke(checkout, "install.sh", "--python", "/missing/python").returncode != 0
    assert not (checkout / ".venv-app").exists()
    assert "./install.sh" in invoke(checkout, "run.sh", "--demo").stderr


@pytest.mark.parametrize("link", [True, False])
def test_preserves_foreign_target(checkout, link):
    app = checkout / ".venv-app"
    if link:
        app.symlink_to(checkout.parent, target_is_directory=True)
    else:
        app.mkdir()
    (app / "keep").write_text("original")
    result = invoke(checkout, "install.sh")
    assert result.returncode != 0 and "move it aside" in result.stderr
    assert app.is_symlink() == link and (app / "keep").read_text() == "original"


def test_launcher_arguments_and_status(checkout):
    app = checkout / ".venv-app"
    (app / "bin").mkdir(parents=True)
    (app / ".mighty-controller").write_text(str(checkout))
    executable(app / "bin/nux-gui", 'printf "%s\\n" "$@"\nexit 17\n')
    args = ["--demo", "--log", "тест * file", ""]
    result = invoke(checkout, "run.sh", *args)
    assert result.returncode == 17 and result.stdout.splitlines() == args


def test_failed_update_restores_original(checkout, monkeypatch):
    import signal
    monkeypatch.setattr(signal, "signal", lambda *args: None)
    app = checkout / ".venv-app"
    app.mkdir()
    (app / ".mighty-controller").write_text(str(checkout))
    (app / "pyvenv.cfg").write_text("original")
    installer = load_installer(checkout)

    def interrupt(*args, **kwargs):
        (app / "partial").write_text("not an installation")
        raise KeyboardInterrupt

    installer.run = interrupt
    with pytest.raises(SystemExit):
        installer.install([], False)
    assert (app / "pyvenv.cfg").read_text() == "original"
    assert not list(checkout.glob(".venv-app-save.*"))


def load_installer(root):
    import importlib.util
    spec = importlib.util.spec_from_file_location("installer", root / "tools/installer.py")
    installer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(installer)
    return installer


@pytest.fixture
def simulated(checkout):
    installer = load_installer(checkout)
    (checkout / "src/nux").mkdir(parents=True)
    for name in ("README.md", "pyproject.toml", "LICENSE"):
        (checkout / name).touch()

    def fake(*args, **kwargs):
        if "venv" in args:
            (installer.APP / "bin").mkdir()
            (installer.APP / "pyvenv.cfg").touch()
            (installer.APP / "bin/nux-gui").touch()
            (installer.APP / "bin/python").symlink_to(checkout / "external")
        return "test-version"

    installer.run = fake
    (checkout / "external").write_text("keep")
    return installer


def test_installer_stages_license(simulated, monkeypatch):
    license_text = (Path(__file__).resolve().parents[1] / "LICENSE").read_bytes()
    (simulated.ROOT / "LICENSE").write_bytes(license_text)
    staged = []
    run = simulated.run

    def inspect_source(*args, **kwargs):
        if "pip" in args and "install" in args:
            source = Path(args[-1].removesuffix("[gui]"))
            staged.append((source / "LICENSE").read_bytes())
        return run(*args, **kwargs)

    monkeypatch.setattr(simulated, "run", inspect_source)
    simulated.install([], False)
    assert staged == [license_text]


def test_retention_and_cleanup(simulated, monkeypatch, capsys):
    import io
    import sys
    i = simulated
    backups = []
    i.clean([], False)
    for index in range(5):
        i.install(backups, False)
        backups = list(i.ROOT.glob(".venv-app-save.*"))
        assert len(backups) == min(index, 1)
        assert all(i.removable(path) for path in backups)
    i.clean(backups, True)
    assert str(backups[0]) in capsys.readouterr().out
    monkeypatch.setattr(sys, "stdin", io.StringIO("no\nyes\n"))
    i.clean(backups, False)
    assert backups[0].exists()
    i.clean(backups, False)
    assert not backups[0].exists() and i.installed(i.APP)
    assert (i.ROOT / "external").read_text() == "keep"


@pytest.mark.parametrize("change", ["file", "link", "marker", "owner"])
def test_recheck_before_deletion(simulated, change):
    i = simulated
    i.install([], False)
    i.install([], False)
    folder, = i.ROOT.glob(".venv-app-save.*")
    assert i.removable(folder)
    if change == "file":
        (folder / "previous" / "notes").touch()
    elif change == "link":
        (folder / "previous" / "extra").symlink_to(i.ROOT)
    elif change == "marker":
        (folder / ".backup").unlink()
    else:
        (folder / ".backup").write_text("another checkout")
    with pytest.raises(OSError):
        i.prune([folder])
    assert folder.exists() and i.installed(i.APP)


def test_legacy_and_foreign_saves(checkout):
    legacy = checkout / ".venv-app-save.legacy"
    legacy.mkdir()
    (legacy / "previous").mkdir()
    link = checkout / ".venv-app-save.link"
    link.symlink_to(legacy)
    result = invoke(checkout, "install.sh", "--cleanup", "--dry-run")
    assert result.returncode == 0 and "Would remove" not in result.stdout
    assert link.is_symlink() and (legacy / "previous").exists()


def test_pending_blocks_changes(simulated):
    i = simulated
    folder = i.ROOT / ".venv-app-save.interrupted"
    folder.mkdir()
    (folder / ".pending").write_text(i.identity(folder) + "\n")
    (folder / "previous").mkdir()
    for args in ([], ["--cleanup"]):
        result = invoke(i.ROOT, "install.sh", *args)
        assert result.returncode and "Interrupted installation" in result.stderr
        assert (folder / "previous").exists()


def test_lock(checkout):
    import fcntl
    fd = os.open(checkout, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        for args in ([], ["--cleanup"]):
            result = invoke(checkout, "install.sh", *args)
            assert result.returncode and "another installation" in result.stderr
    finally:
        os.close(fd)
