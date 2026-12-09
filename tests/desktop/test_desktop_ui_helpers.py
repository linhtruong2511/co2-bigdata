"""Kiểm tra helper thuần của GUI, CLI `python -m desktop`, và smoke test cửa sổ Tkinter."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from desktop import __main__ as desktop_cli
from desktop.core.backup_inspect import BucketMirror, DbSnapshot, DumpFile
from desktop.core.preflight import DEFAULT_PORTS
from desktop.core.user_setup import UserSetupError
from desktop.ui.helpers import (
    build_service_urls,
    default_backup_dir,
    discover_repo_root,
    effective_ports,
    format_bucket_label,
    format_snapshot_label,
    is_valid_repo_root,
    validate_user_form,
)


def test_discover_repo_root_from_explicit_or_nested_paths(repo, tmp_path):
    assert is_valid_repo_root(repo)
    assert discover_repo_root(repo) == repo.resolve()

    nested = repo / "desktop" / "dist"
    nested.mkdir(parents=True)
    assert (
        discover_repo_root(
            frozen=True,
            executable=nested / "CO2Launcher.exe",
            module_file=tmp_path / "elsewhere.py",
            cwd=tmp_path,
        )
        == repo.resolve()
    )
    assert (
        discover_repo_root(
            frozen=False,
            module_file=tmp_path / "elsewhere.py",
            cwd=tmp_path,
        )
        is None
    )


def test_effective_ports_and_service_urls_respect_overrides():
    env = {"WEB_PORT": "9081", "API_PORT": "9000", "AIRFLOW_PORT": "bad"}
    ports = effective_ports(env)
    assert ports["WEB_PORT"] == 9081
    assert ports["API_PORT"] == 9000
    assert ports["AIRFLOW_PORT"] == DEFAULT_PORTS["AIRFLOW_PORT"]

    urls = build_service_urls(env)
    assert urls.web == "http://127.0.0.1:9081"
    assert urls.api == "http://127.0.0.1:9000"
    assert urls.api_docs == "http://127.0.0.1:9000/api/v1/docs"
    assert urls.airflow == f"http://127.0.0.1:{DEFAULT_PORTS['AIRFLOW_PORT']}"


def test_format_snapshot_and_bucket_labels(tmp_path):
    snap = DbSnapshot(
        id="20261209T024223Z",
        path=tmp_path / "20261209T024223Z",
        manifest_ok=True,
        total_bytes=2 * 1024**2,
        databases=(DumpFile("co2", "co2.dump", 10, "a", True, True),),
        verified=True,
    )
    lbl = format_snapshot_label(snap)
    assert "20261209T024223Z" in lbl
    assert "co2" in lbl
    assert "2.0 MiB" in lbl
    assert "đã diễn tập OK" in lbl

    empty = BucketMirror("raw", 0, 0, 0, 0)
    assert "trống" in format_bucket_label(empty)

    partial = BucketMirror("processed", 10, 2048, 8, 1536)
    p_lbl = format_bucket_label(partial)
    assert "8 tệp" in p_lbl
    assert "thiếu 2 tệp" in p_lbl


def test_validate_user_form_checks_username_strength_and_match():
    assert validate_user_form(" Admin ", "mat-khau-hop-le", "mat-khau-hop-le") == (
        "admin",
        "mat-khau-hop-le",
    )
    with pytest.raises(UserSetupError, match="không khớp"):
        validate_user_form("admin", "mat-khau-hop-le", "mat-khau-khac-1")
    with pytest.raises(UserSetupError, match="10"):
        validate_user_form("admin", "ngan", "ngan")


def test_default_backup_dir_resolves_relative_and_absolute(repo):
    assert default_backup_dir(repo, {}) == (repo / "backups").resolve()
    assert (
        default_backup_dir(repo, {"BACKUP_HOST_DIR": "../custom_bkp"})
        == (repo / "custom_bkp").resolve()
    )
    abs_dir = Path("D:/backups/co2")
    assert default_backup_dir(repo, {"BACKUP_HOST_DIR": str(abs_dir)}) == abs_dir


def test_cli_parser_parses_repo_flag(tmp_path):
    args = desktop_cli.build_parser().parse_args(["--repo", str(tmp_path)])
    assert args.repo == tmp_path


def test_launcher_app_smoke_create_and_destroy(repo):
    code = (
        "import sys, tkinter as tk\n"
        "from desktop.ui.app import LauncherApp\n"
        "try:\n"
        f"    app = LauncherApp(initial_repo={str(repo)!r})\n"
        "except tk.TclError as exc:\n"
        "    print('SKIP:' + str(exc))\n"
        "    sys.exit(2)\n"
        "app.withdraw()\n"
        "app.update_idletasks()\n"
        "assert app.repo_status_var.get() == 'Hợp lệ'\n"
        "assert len(app.notebook.tabs()) == 6\n"
        "app.destroy()\n"
    )
    res = subprocess.run(
        [sys.executable, "-c", code],
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode == 2:
        pytest.skip(res.stdout.strip())
    assert res.returncode == 0, res.stderr or res.stdout
