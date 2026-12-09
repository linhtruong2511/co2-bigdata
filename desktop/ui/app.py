"""Cửa sổ chính Tkinter cho ứng dụng cài đặt và khởi chạy nhanh hệ thống CO2 trên Windows."""

from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
import webbrowser
from collections.abc import Callable
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk
from typing import Any

from desktop.core._util import format_bytes
from desktop.core.backup_inspect import KNOWN_BUCKETS, BackupScan, DbSnapshot, scan_backup_dir
from desktop.core.compose import ComposeError, ComposeRunner, ServiceStatus, wait_for_api_health
from desktop.core.env_config import (
    SECRET_KEYS,
    EnvConfigError,
    ensure_deploy_env,
    is_placeholder,
    plan_deploy_env,
    read_deploy_env,
    read_source_accounts,
    save_source_accounts,
)
from desktop.core.init_flow import (
    RESTORE_DB_ORDER,
    STEP_ERROR,
    STEP_OK,
    STEP_SKIP,
    STEP_START,
    FreshOptions,
    InitResult,
    RestoreOptions,
    StepEvent,
    init_fresh,
    restore_from_backup,
)
from desktop.core.local_ingest import (
    SOURCE_CHOICES,
    FolderCount,
    LocalIngestError,
    LocalIngestOptions,
    LocalIngestResult,
    count_local_files,
    parse_day,
    parse_limit,
    run_local_ingest,
    validate_options,
)
from desktop.core.preflight import (
    DEFAULT_MIN_FREE_BYTES,
    DEFAULT_PORTS,
    PORT_VARIABLES,
    CheckResult,
    DiskCheck,
    PortStatus,
    check_compose,
    check_disk_space,
    check_docker,
    check_ports,
)
from desktop.core.user_setup import UserSetupError, create_first_user, has_users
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

_MAX_LOG_LINES = 2500
_POLL_MS = 80


class LauncherApp(tk.Tk):
    """Ứng dụng Wizard / Điều khiển 5 bước cho hệ thống CO2 (Docker Compose)."""

    #: khóa tài khoản không phải secret: hiện lại khi nạp `.env` (mật khẩu/token thì luôn để trống)
    _PLAIN_ACCOUNT_KEYS = frozenset({"EARTHDATA_USERNAME", "GOSAT2_USER", "CDSAPI_URL"})

    def __init__(self, initial_repo: Path | str | None = None) -> None:
        super().__init__()
        self.title("CO2 Spatiotemporal Platform — Bộ cài đặt & Khởi chạy nhanh")
        self.geometry("980x760")
        self.minsize(860, 660)

        self._events: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._busy = False
        self._active_runner: ComposeRunner | None = None
        self._last_scan: BackupScan | None = None
        self._last_port_statuses: list[PortStatus] = []
        self._action_buttons: list[ttk.Button] = []

        found = discover_repo_root(initial_repo)
        self.repo_var = tk.StringVar(value=str(found) if found else "")
        self.repo_status_var = tk.StringVar(value="")
        self.status_var = tk.StringVar(value="Sẵn sàng")

        self._build_layout()
        self._refresh_repo_state()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(_POLL_MS, self._drain_events)
        if found is not None:
            self.after(150, self._run_preflight)

    # ---------------------------------------------------------------- dựng giao diện
    def _build_layout(self) -> None:
        style = ttk.Style(self)
        if sys.platform == "win32" and "vista" in style.theme_names():
            style.theme_use("vista")

        outer = ttk.Frame(self, padding=10)
        outer.pack(fill=tk.BOTH, expand=True)

        self._build_repo_bar(outer)

        self.notebook = ttk.Notebook(outer)
        self.notebook.pack(fill=tk.BOTH, expand=True, pady=(8, 6))

        self.tab_preflight = ttk.Frame(self.notebook, padding=10)
        self.tab_env = ttk.Frame(self.notebook, padding=10)
        self.tab_init = ttk.Frame(self.notebook, padding=10)
        self.tab_stack = ttk.Frame(self.notebook, padding=10)
        self.tab_user = ttk.Frame(self.notebook, padding=10)
        self.tab_local = ttk.Frame(self.notebook, padding=10)

        self.notebook.add(self.tab_preflight, text="1. Kiểm tra máy")
        self.notebook.add(self.tab_env, text="2. Cấu hình .env")
        self.notebook.add(self.tab_init, text="3. Khởi tạo dữ liệu")
        self.notebook.add(self.tab_stack, text="4. Dịch vụ Docker")
        self.notebook.add(self.tab_user, text="5. Tài khoản & Mở Web")
        self.notebook.add(self.tab_local, text="6. Nạp dữ liệu vệ tinh")

        self._build_preflight_tab(self.tab_preflight)
        self._build_env_tab(self.tab_env)
        self._build_init_tab(self.tab_init)
        self._build_stack_tab(self.tab_stack)
        self._build_user_tab(self.tab_user)
        self._build_local_tab(self.tab_local)

        self._build_log_drawer(outer)
        self._build_status_bar(outer)

    def _build_repo_bar(self, parent: ttk.Frame) -> None:
        bar = ttk.LabelFrame(parent, text="Thư mục dự án (chứa docker-compose.yml)", padding=8)
        bar.pack(fill=tk.X)
        ttk.Entry(bar, textvariable=self.repo_var).pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Button(bar, text="Chọn thư mục...", command=self._choose_repo).pack(
            side=tk.LEFT, padx=(6, 4)
        )
        ttk.Button(bar, text="Nạp lại", command=self._refresh_repo_state).pack(side=tk.LEFT)
        ttk.Label(bar, textvariable=self.repo_status_var).pack(side=tk.LEFT, padx=(10, 0))

    # --- Tab 1: Preflight
    def _build_preflight_tab(self, parent: ttk.Frame) -> None:
        top = ttk.Frame(parent)
        top.pack(fill=tk.X, pady=(0, 8))
        btn_check = ttk.Button(top, text="Kiểm tra lại", command=self._run_preflight)
        btn_check.pack(side=tk.LEFT)
        self._action_buttons.append(btn_check)

        if sys.platform == "win32":
            ttk.Button(top, text="Mở Docker Desktop", command=self._open_docker_desktop).pack(
                side=tk.LEFT, padx=(6, 0)
            )
        self.btn_apply_ports = ttk.Button(
            top,
            text="Áp dụng cổng trống gợi ý sang Bước 2",
            command=self._apply_suggested_ports,
            state=tk.DISABLED,
        )
        self.btn_apply_ports.pack(side=tk.LEFT, padx=(6, 0))
        ttk.Button(top, text="Tiếp tục Bước 2 ->", command=lambda: self.notebook.select(1)).pack(
            side=tk.RIGHT
        )

        summary = ttk.LabelFrame(parent, text="Môi trường Docker & Ổ đĩa", padding=8)
        summary.pack(fill=tk.X, pady=(0, 8))
        self.lbl_docker = tk.StringVar(value="Docker: chưa kiểm tra")
        self.lbl_compose = tk.StringVar(value="Docker Compose: chưa kiểm tra")
        self.lbl_disk = tk.StringVar(value="Ổ đĩa: chưa kiểm tra")
        ttk.Label(summary, textvariable=self.lbl_docker).pack(anchor=tk.W, pady=2)
        ttk.Label(summary, textvariable=self.lbl_compose).pack(anchor=tk.W, pady=2)
        ttk.Label(summary, textvariable=self.lbl_disk).pack(anchor=tk.W, pady=2)

        ports_box = ttk.LabelFrame(parent, text="Cổng TCP trên 127.0.0.1", padding=8)
        ports_box.pack(fill=tk.BOTH, expand=True)
        cols = ("name", "port", "state", "suggestion")
        self.tree_ports = ttk.Treeview(ports_box, columns=cols, show="headings", height=9)
        self.tree_ports.heading("name", text="Biến cổng")
        self.tree_ports.heading("port", text="Cổng")
        self.tree_ports.heading("state", text="Trạng thái")
        self.tree_ports.heading("suggestion", text="Gợi ý")
        self.tree_ports.column("name", width=210, anchor=tk.W)
        self.tree_ports.column("port", width=90, anchor=tk.CENTER)
        self.tree_ports.column("state", width=280, anchor=tk.W)
        self.tree_ports.column("suggestion", width=130, anchor=tk.CENTER)
        self.tree_ports.pack(fill=tk.BOTH, expand=True)

    # --- Tab 2: .env
    def _build_env_tab(self, parent: ttk.Frame) -> None:
        self.env_vars: dict[str, tk.StringVar] = {}
        self.env_status_var = tk.StringVar(value="Chưa kiểm tra .env")
        self.regen_secrets_var = tk.BooleanVar(value=False)

        ttk.Label(parent, textvariable=self.env_status_var).pack(anchor=tk.W, pady=(0, 6))

        grid_box = ttk.Frame(parent)
        grid_box.pack(fill=tk.X)

        ports_frame = ttk.LabelFrame(grid_box, text="Cổng dịch vụ (.env)", padding=8)
        ports_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 6))
        for idx, key in enumerate(PORT_VARIABLES):
            var = tk.StringVar(value=str(DEFAULT_PORTS[key]))
            self.env_vars[key] = var
            ttk.Label(ports_frame, text=key).grid(row=idx, column=0, sticky=tk.W, pady=2)
            ttk.Entry(ports_frame, textvariable=var, width=12).grid(
                row=idx, column=1, sticky=tk.W, padx=(8, 0), pady=2
            )

        right_col = ttk.Frame(grid_box)
        right_col.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        opts_frame = ttk.LabelFrame(right_col, text="Sao lưu & Tài nguyên", padding=8)
        opts_frame.pack(fill=tk.X, pady=(0, 6))

        self.env_vars["BACKUP_HOST_DIR"] = tk.StringVar()
        ttk.Label(opts_frame, text="BACKUP_HOST_DIR:").grid(row=0, column=0, sticky=tk.W, pady=2)
        ttk.Entry(opts_frame, textvariable=self.env_vars["BACKUP_HOST_DIR"], width=30).grid(
            row=0, column=1, sticky=tk.EW, padx=(6, 4), pady=2
        )
        ttk.Button(opts_frame, text="Chọn...", command=self._choose_host_backup_dir).grid(
            row=0, column=2, pady=2
        )

        for row, (key, default) in enumerate(
            (("BACKUP_KEEP", "7"), ("DASK_WORKER_MEMORY", "3GiB"), ("SEAWEEDFS_TAG", "latest")),
            start=1,
        ):
            var = tk.StringVar(value=default)
            self.env_vars[key] = var
            ttk.Label(opts_frame, text=f"{key}:").grid(row=row, column=0, sticky=tk.W, pady=2)
            ttk.Entry(opts_frame, textvariable=var, width=16).grid(
                row=row, column=1, sticky=tk.W, padx=(6, 0), pady=2
            )
        opts_frame.columnconfigure(1, weight=1)

        # Tài khoản các nguồn dữ liệu (tùy chọn): khóa -> (biến Tk, có che ký tự). Chỉ khóa không rỗng được ghi.
        self.account_vars: dict[str, tk.StringVar] = {}
        for title, keys in (
            (
                "Tài khoản NASA Earthdata (OCO-2, ACOS, OCO-3; tùy chọn)",
                (
                    ("EARTHDATA_USERNAME", False),
                    ("EARTHDATA_PASSWORD", True),
                    ("EARTHDATA_TOKEN", True),
                ),
            ),
            (
                "Tài khoản NIES GOSAT-2 (SFTP; tùy chọn)",
                (
                    ("GOSAT2_USER", False),
                    ("GOSAT2_PASSWORD", True),
                ),
            ),
            (
                "Copernicus CDS (ERA5; tùy chọn)",
                (
                    ("CDSAPI_KEY", True),
                    ("CDSAPI_URL", False),
                ),
            ),
        ):
            frame = ttk.LabelFrame(right_col, text=title, padding=8)
            frame.pack(fill=tk.X, pady=(0, 6))
            for row, (key, masked) in enumerate(keys):
                var = self.account_vars[key] = tk.StringVar()
                ttk.Label(frame, text=key).grid(row=row, column=0, sticky=tk.W, pady=2)
                ttk.Entry(frame, textvariable=var, show="*" if masked else "", width=28).grid(
                    row=row, column=1, sticky=tk.EW, padx=(6, 0), pady=2
                )
            frame.columnconfigure(1, weight=1)

        ttk.Checkbutton(
            parent,
            text="Sinh lại toàn bộ khóa bảo mật (chú ý: chỉ bật nếu khởi tạo trắng hoàn toàn)",
            variable=self.regen_secrets_var,
        ).pack(anchor=tk.W, pady=(8, 6))

        btns = ttk.Frame(parent)
        btns.pack(fill=tk.X)
        ttk.Button(btns, text="Xem trước thay đổi", command=self._preview_env).pack(side=tk.LEFT)
        ttk.Button(btns, text="Lưu cấu hình", command=self._save_env).pack(
            side=tk.LEFT, padx=(6, 0)
        )
        ttk.Button(btns, text="Tiếp tục Bước 3 ->", command=lambda: self.notebook.select(2)).pack(
            side=tk.RIGHT
        )

    # --- Tab 3: Init Data
    def _build_init_tab(self, parent: ttk.Frame) -> None:
        self.init_mode_var = tk.StringVar(value="backup")
        self.restore_dir_var = tk.StringVar()
        self.snapshot_var = tk.StringVar()
        self.overwrite_files_var = tk.BooleanVar(value=False)
        self.fresh_stations_var = tk.BooleanVar(value=True)
        self.fresh_build_var = tk.BooleanVar(value=False)
        self.fresh_workers_var = tk.IntVar(value=1)

        self.db_vars: dict[str, tk.BooleanVar] = {
            db: tk.BooleanVar(value=(db == "co2")) for db in RESTORE_DB_ORDER
        }
        self.db_checks: dict[str, ttk.Checkbutton] = {}
        self.bucket_vars: dict[str, tk.BooleanVar] = {
            b: tk.BooleanVar(value=(b == "processed")) for b in KNOWN_BUCKETS
        }
        self.bucket_checks: dict[str, ttk.Checkbutton] = {}

        mode_bar = ttk.Frame(parent)
        mode_bar.pack(fill=tk.X, pady=(0, 6))
        ttk.Radiobutton(
            mode_bar,
            text="Khôi phục từ thư mục Backup (co2.backup)",
            variable=self.init_mode_var,
            value="backup",
            command=self._sync_init_mode,
        ).pack(side=tk.LEFT)
        ttk.Radiobutton(
            mode_bar,
            text="Khởi tạo trắng (chạy Alembic + tùy chọn nạp stations/)",
            variable=self.init_mode_var,
            value="fresh",
            command=self._sync_init_mode,
        ).pack(side=tk.LEFT, padx=(16, 0))

        self.frame_restore = ttk.LabelFrame(
            parent, text="Chế độ Backup (không đính kèm dữ liệu trong bộ cài)", padding=8
        )
        self.frame_restore.pack(fill=tk.X, pady=(0, 6))

        dir_row = ttk.Frame(self.frame_restore)
        dir_row.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(dir_row, text="Thư mục backup:").pack(side=tk.LEFT)
        ttk.Entry(dir_row, textvariable=self.restore_dir_var).pack(
            side=tk.LEFT, fill=tk.X, expand=True, padx=6
        )
        ttk.Button(dir_row, text="Chọn...", command=self._choose_restore_dir).pack(side=tk.LEFT)
        ttk.Button(dir_row, text="Quét thư mục", command=self._scan_backup).pack(
            side=tk.LEFT, padx=(6, 0)
        )

        snap_row = ttk.Frame(self.frame_restore)
        snap_row.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(snap_row, text="Snapshot DB:").pack(side=tk.LEFT)
        self.combo_snapshot = ttk.Combobox(
            snap_row, textvariable=self.snapshot_var, state="readonly"
        )
        self.combo_snapshot.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(6, 0))
        self.combo_snapshot.bind("<<ComboboxSelected>>", lambda _e: self._refresh_db_checkboxes())

        lists = ttk.Frame(self.frame_restore)
        lists.pack(fill=tk.X)
        db_box = ttk.LabelFrame(lists, text="CSDL cần khôi phục", padding=6)
        db_box.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 6))
        for db in RESTORE_DB_ORDER:
            chk = ttk.Checkbutton(db_box, text=db, variable=self.db_vars[db])
            chk.pack(anchor=tk.W)
            self.db_checks[db] = chk

        bkt_box = ttk.LabelFrame(lists, text="Bucket S3 cần khôi phục", padding=6)
        bkt_box.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        for b in KNOWN_BUCKETS:
            chk = ttk.Checkbutton(bkt_box, text=b, variable=self.bucket_vars[b])
            chk.pack(anchor=tk.W)
            self.bucket_checks[b] = chk

        ttk.Checkbutton(
            self.frame_restore,
            text="Ghi đè object khác kích thước trên S3 (--overwrite)",
            variable=self.overwrite_files_var,
        ).pack(anchor=tk.W, pady=(6, 0))

        self.frame_fresh = ttk.LabelFrame(parent, text="Chế độ Khởi tạo trắng", padding=8)
        self.frame_fresh.pack(fill=tk.X, pady=(0, 6))
        self.chk_stations = ttk.Checkbutton(
            self.frame_fresh,
            text="Nạp sẵn dữ liệu trạm mặc định (stations/, 11 tệp CSV)",
            variable=self.fresh_stations_var,
        )
        self.chk_stations.pack(anchor=tk.W)
        fresh_opts = ttk.Frame(self.frame_fresh)
        fresh_opts.pack(fill=tk.X, pady=(4, 0))
        ttk.Checkbutton(
            fresh_opts, text="Build lại image (--build)", variable=self.fresh_build_var
        ).pack(side=tk.LEFT)
        ttk.Label(fresh_opts, text="Số Dask worker:").pack(side=tk.LEFT, padx=(16, 4))
        ttk.Spinbox(fresh_opts, from_=1, to=8, width=4, textvariable=self.fresh_workers_var).pack(
            side=tk.LEFT
        )

        act = ttk.Frame(parent)
        act.pack(fill=tk.X, pady=(4, 4))
        self.btn_run_init = ttk.Button(
            act, text="Thực hiện khởi tạo & Khởi chạy hệ thống", command=self._run_init
        )
        self.btn_run_init.pack(side=tk.LEFT)
        self._action_buttons.append(self.btn_run_init)
        ttk.Button(act, text="Tiếp tục Bước 5 ->", command=lambda: self.notebook.select(4)).pack(
            side=tk.RIGHT
        )

        step_box = ttk.LabelFrame(parent, text="Tiến trình các bước Init", padding=6)
        step_box.pack(fill=tk.BOTH, expand=True)
        self.tree_steps = ttk.Treeview(
            step_box, columns=("step", "state", "detail"), show="headings", height=5
        )
        self.tree_steps.heading("step", text="Bước")
        self.tree_steps.heading("state", text="Kết quả")
        self.tree_steps.heading("detail", text="Chi tiết")
        self.tree_steps.column("step", width=180, anchor=tk.W)
        self.tree_steps.column("state", width=90, anchor=tk.CENTER)
        self.tree_steps.column("detail", width=520, anchor=tk.W)
        self.tree_steps.pack(fill=tk.BOTH, expand=True)
        self._step_rows: dict[str, str] = {}

        self._sync_init_mode()

    # --- Tab 4: Stack Docker
    def _build_stack_tab(self, parent: ttk.Frame) -> None:
        self.stack_workers_var = tk.IntVar(value=1)
        bar = ttk.Frame(parent)
        bar.pack(fill=tk.X, pady=(0, 8))

        for label, cmd in (
            ("Làm mới", self._refresh_stack_ps),
            ("Khởi động (up -d)", lambda: self._run_stack_up(build=False)),
            ("Build & Khởi động", lambda: self._run_stack_up(build=True)),
            ("Dừng (stop)", self._run_stack_stop),
            ("Tắt stack (down)", self._run_stack_down),
        ):
            btn = ttk.Button(bar, text=label, command=cmd)
            btn.pack(side=tk.LEFT, padx=(0, 6))
            self._action_buttons.append(btn)

        ttk.Label(bar, text="Dask workers:").pack(side=tk.LEFT, padx=(10, 4))
        ttk.Spinbox(bar, from_=1, to=8, width=4, textvariable=self.stack_workers_var).pack(
            side=tk.LEFT
        )

        cols = ("service", "state", "health", "status")
        self.tree_stack = ttk.Treeview(parent, columns=cols, show="headings")
        self.tree_stack.heading("service", text="Dịch vụ")
        self.tree_stack.heading("state", text="Trạng thái")
        self.tree_stack.heading("health", text="Health")
        self.tree_stack.heading("status", text="Chi tiết")
        self.tree_stack.column("service", width=180, anchor=tk.W)
        self.tree_stack.column("state", width=100, anchor=tk.CENTER)
        self.tree_stack.column("health", width=100, anchor=tk.CENTER)
        self.tree_stack.column("status", width=420, anchor=tk.W)
        self.tree_stack.pack(fill=tk.BOTH, expand=True)

    # --- Tab 5: Users & Quick Open
    def _build_user_tab(self, parent: ttk.Frame) -> None:
        user_box = ttk.LabelFrame(parent, text="Tài khoản đăng nhập đầu tiên (Admin)", padding=10)
        user_box.pack(fill=tk.X, pady=(0, 10))

        self.user_check_var = tk.StringVar(value="Chưa kiểm tra trạng thái người dùng.")
        ttk.Label(user_box, textvariable=self.user_check_var).grid(
            row=0, column=0, columnspan=3, sticky=tk.W, pady=(0, 8)
        )

        self.new_username_var = tk.StringVar(value="admin")
        self.new_pass_var = tk.StringVar()
        self.new_pass2_var = tk.StringVar()

        for row, (label, var, masked) in enumerate(
            (
                ("Tên đăng nhập:", self.new_username_var, False),
                ("Mật khẩu (>= 10 ký tự):", self.new_pass_var, True),
                ("Nhập lại mật khẩu:", self.new_pass2_var, True),
            ),
            start=1,
        ):
            ttk.Label(user_box, text=label).grid(row=row, column=0, sticky=tk.W, pady=3)
            ttk.Entry(user_box, textvariable=var, show="*" if masked else "", width=28).grid(
                row=row, column=1, sticky=tk.W, padx=(8, 0), pady=3
            )

        btn_row = ttk.Frame(user_box)
        btn_row.grid(row=4, column=0, columnspan=3, sticky=tk.W, pady=(8, 0))
        b1 = ttk.Button(btn_row, text="Kiểm tra DB đã có user chưa", command=self._check_users)
        b2 = ttk.Button(btn_row, text="Tạo tài khoản", command=self._create_user)
        b1.pack(side=tk.LEFT)
        b2.pack(side=tk.LEFT, padx=(8, 0))
        self._action_buttons.extend([b1, b2])

        links_box = ttk.LabelFrame(parent, text="Mở nhanh giao diện hệ thống", padding=10)
        links_box.pack(fill=tk.X)
        self.urls_label_var = tk.StringVar()
        ttk.Label(links_box, textvariable=self.urls_label_var).pack(anchor=tk.W, pady=(0, 8))

        link_btns = ttk.Frame(links_box)
        link_btns.pack(fill=tk.X)
        for text, target in (
            ("Mở Web CO2", "web"),
            ("Mở API Docs", "api_docs"),
            ("Mở Airflow UI", "airflow"),
            ("Mở Dask Dashboard", "dask"),
        ):
            ttk.Button(
                link_btns, text=text, command=lambda k=target: self._open_service_url(k)
            ).pack(side=tk.LEFT, padx=(0, 8))

    # --- Tab 6: Nạp dữ liệu vệ tinh từ thư mục cục bộ
    def _build_local_tab(self, parent: ttk.Frame) -> None:
        self.local_dir_var = tk.StringVar()
        self.local_hint_var = tk.StringVar(value="Chưa chọn thư mục.")
        self.local_source_var = tk.StringVar(value=SOURCE_CHOICES[0][1])
        self.local_start_var = tk.StringVar()
        self.local_end_var = tk.StringVar()
        self.local_limit_var = tk.StringVar()
        self.local_version_var = tk.StringVar()
        self.local_retry_var = tk.BooleanVar(value=False)
        self.local_process_var = tk.BooleanVar(value=False)
        self.local_dask_var = tk.BooleanVar(value=True)
        self.local_result_var = tk.StringVar(
            value="Chưa chạy. Nên bấm “Quét thử” trước để xem danh sách tệp sẽ được nạp."
        )

        ttk.Label(
            parent,
            text=(
                "Nạp tệp OCO-2 (.nc4) / GOSAT-2 (.h5) có sẵn trên máy: tệp được kiểm tra, tải lên bucket raw "
                "và đăng ký vào CSDL. Cần bật hệ thống ở Bước 4. Nạp lại cùng thư mục là an toàn: "
                "tệp đã có bị bỏ qua, RAW không bị ghi đè."
            ),
            wraplength=900,
            justify=tk.LEFT,
        ).pack(fill=tk.X, pady=(0, 8))

        dir_box = ttk.LabelFrame(parent, text="Thư mục chứa tệp (quét cả thư mục con)", padding=8)
        dir_box.pack(fill=tk.X, pady=(0, 6))
        dir_row = ttk.Frame(dir_box)
        dir_row.pack(fill=tk.X)
        ttk.Entry(dir_row, textvariable=self.local_dir_var).pack(
            side=tk.LEFT, fill=tk.X, expand=True
        )
        ttk.Button(dir_row, text="Chọn...", command=self._choose_local_dir).pack(
            side=tk.LEFT, padx=(6, 0)
        )
        ttk.Button(dir_row, text="Đếm tệp", command=self._count_local_dir).pack(
            side=tk.LEFT, padx=(6, 0)
        )
        ttk.Label(dir_box, textvariable=self.local_hint_var, foreground="#555555").pack(
            anchor=tk.W, pady=(6, 0)
        )

        filt = ttk.LabelFrame(parent, text="Bộ lọc (để trống = không lọc)", padding=8)
        filt.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(filt, text="Nguồn:").grid(row=0, column=0, sticky=tk.W, pady=3)
        ttk.Combobox(
            filt,
            textvariable=self.local_source_var,
            values=[label for _, label in SOURCE_CHOICES],
            state="readonly",
            width=26,
        ).grid(row=0, column=1, sticky=tk.W, padx=(8, 24))
        ttk.Label(filt, text="Từ ngày (YYYY-MM-DD):").grid(row=0, column=2, sticky=tk.W)
        ttk.Entry(filt, textvariable=self.local_start_var, width=13).grid(
            row=0, column=3, sticky=tk.W, padx=(8, 24)
        )
        ttk.Label(filt, text="Đến ngày:").grid(row=0, column=4, sticky=tk.W)
        ttk.Entry(filt, textvariable=self.local_end_var, width=13).grid(
            row=0, column=5, sticky=tk.W, padx=(8, 0)
        )
        ttk.Label(filt, text="Tối đa N tệp mới:").grid(row=1, column=0, sticky=tk.W, pady=3)
        ttk.Entry(filt, textvariable=self.local_limit_var, width=10).grid(
            row=1, column=1, sticky=tk.W, padx=(8, 24)
        )
        ttk.Label(filt, text="Ghi đè phiên bản:").grid(row=1, column=2, sticky=tk.W)
        ttk.Entry(filt, textvariable=self.local_version_var, width=13).grid(
            row=1, column=3, sticky=tk.W, padx=(8, 0)
        )
        ttk.Label(filt, text="(chỉ khi chọn 1 nguồn, vd v11.2r)", foreground="#555555").grid(
            row=1, column=4, columnspan=2, sticky=tk.W, padx=(8, 0)
        )

        opt = ttk.LabelFrame(parent, text="Tùy chọn", padding=8)
        opt.pack(fill=tk.X, pady=(0, 6))
        ttk.Checkbutton(
            opt,
            text="Nạp lại cả tệp đã bị REJECTED trước đó",
            variable=self.local_retry_var,
        ).pack(anchor=tk.W)
        proc_row = ttk.Frame(opt)
        proc_row.pack(fill=tk.X, pady=(4, 0))
        ttk.Checkbutton(
            proc_row,
            text="Sau khi nạp, xử lý luôn thành lưới ngày + tháng (M4)",
            variable=self.local_process_var,
        ).pack(side=tk.LEFT)
        ttk.Checkbutton(
            proc_row,
            text="dùng dịch vụ Dask trong Docker (tắt = chạy tuần tự, chậm hơn)",
            variable=self.local_dask_var,
        ).pack(side=tk.LEFT, padx=(16, 0))

        act = ttk.Frame(parent)
        act.pack(fill=tk.X, pady=(4, 4))
        self.btn_local_dry = ttk.Button(
            act, text="Quét thử (không ghi gì)", command=lambda: self._run_local(dry_run=True)
        )
        self.btn_local_run = ttk.Button(
            act, text="Nạp vào hệ thống", command=lambda: self._run_local(dry_run=False)
        )
        self.btn_local_dry.pack(side=tk.LEFT)
        self.btn_local_run.pack(side=tk.LEFT, padx=(8, 0))
        self._action_buttons.extend([self.btn_local_dry, self.btn_local_run])

        res_box = ttk.LabelFrame(parent, text="Kết quả lần chạy gần nhất", padding=8)
        res_box.pack(fill=tk.BOTH, expand=True)
        ttk.Label(
            res_box, textvariable=self.local_result_var, wraplength=900, justify=tk.LEFT
        ).pack(anchor=tk.NW)

    # --- Log & Status
    def _build_log_drawer(self, parent: ttk.Frame) -> None:
        box = ttk.LabelFrame(parent, text="Nhật ký thực thi trực tiếp", padding=6)
        box.pack(fill=tk.BOTH, expand=False)
        top = ttk.Frame(box)
        top.pack(fill=tk.X, pady=(0, 4))
        self.btn_cancel = ttk.Button(
            top, text="Hủy tác vụ đang chạy", command=self._cancel_job, state=tk.DISABLED
        )
        self.btn_cancel.pack(side=tk.LEFT)
        ttk.Button(top, text="Xóa log", command=self._clear_log).pack(side=tk.RIGHT)

        self.log_text = scrolledtext.ScrolledText(
            box, height=10, wrap=tk.WORD, state=tk.DISABLED, font=("Consolas", 9)
        )
        self.log_text.pack(fill=tk.BOTH, expand=True)

    def _build_status_bar(self, parent: ttk.Frame) -> None:
        bar = ttk.Frame(parent)
        bar.pack(fill=tk.X, pady=(6, 0))
        ttk.Label(bar, textvariable=self.status_var).pack(side=tk.LEFT)
        self.progress = ttk.Progressbar(bar, mode="indeterminate", length=180)
        self.progress.pack(side=tk.RIGHT)

    # ---------------------------------------------------------------- helper UI
    def _log(self, line: str) -> None:
        self.log_text.configure(state=tk.NORMAL)
        self.log_text.insert(tk.END, line + "\n")
        total = int(self.log_text.index("end-1c").split(".")[0])
        if total > _MAX_LOG_LINES:
            self.log_text.delete("1.0", f"{total - _MAX_LOG_LINES}.0")
        self.log_text.see(tk.END)
        self.log_text.configure(state=tk.DISABLED)

    def _clear_log(self) -> None:
        self.log_text.configure(state=tk.NORMAL)
        self.log_text.delete("1.0", tk.END)
        self.log_text.configure(state=tk.DISABLED)

    def _require_repo(self) -> Path | None:
        raw = self.repo_var.get().strip()
        if not raw or not is_valid_repo_root(raw):
            messagebox.showerror(
                "Thiếu thư mục dự án",
                "Hãy chọn thư mục gốc của dự án (có chứa docker-compose.yml).",
            )
            return None
        return Path(raw).resolve()

    def _choose_repo(self) -> None:
        chosen = filedialog.askdirectory(title="Chọn thư mục gốc dự án CO2")
        if chosen:
            self.repo_var.set(chosen)
            self._refresh_repo_state()

    def _refresh_repo_state(self) -> None:
        raw = self.repo_var.get().strip()
        if not raw or not is_valid_repo_root(raw):
            self.repo_status_var.set("Chưa hợp lệ")
            self.urls_label_var.set("Chưa có cấu hình thư mục dự án.")
            return
        root = Path(raw).resolve()
        self.repo_status_var.set("Hợp lệ")
        self._load_env_into_form(root)
        self._update_stations_availability(root)
        self._update_urls_summary(root)

    def _load_env_into_form(self, root: Path) -> None:
        env = read_deploy_env(root)
        ports = effective_ports(env)
        for key, port in ports.items():
            self.env_vars[key].set(str(port))

        default_bkp = str(default_backup_dir(root, env))
        self.env_vars["BACKUP_HOST_DIR"].set(env.get("BACKUP_HOST_DIR") or default_bkp)
        self.env_vars["BACKUP_KEEP"].set(env.get("BACKUP_KEEP") or "7")
        self.env_vars["DASK_WORKER_MEMORY"].set(env.get("DASK_WORKER_MEMORY") or "3GiB")
        self.env_vars["SEAWEEDFS_TAG"].set(env.get("SEAWEEDFS_TAG") or "latest")
        if not self.restore_dir_var.get().strip():
            self.restore_dir_var.set(default_bkp)

        if not env:
            self.env_status_var.set(
                "Chưa có .env: khi lưu sẽ tự tạo từ .env.example và sinh các khóa bảo mật."
            )
        else:
            missing = [k for k in SECRET_KEYS if is_placeholder(env.get(k))]
            if missing:
                self.env_status_var.set(
                    f".env thiếu hoặc còn giá trị mẫu cho: {', '.join(missing)}"
                )
            else:
                self.env_status_var.set(
                    ".env đã có đủ khóa bảo mật (giữ nguyên trừ khi chọn sinh lại)."
                )

        accounts = read_source_accounts(root)
        for key, var in self.account_vars.items():
            # Chỉ hiện lại giá trị không phải secret (tên đăng nhập, URL); mật khẩu/token luôn để trống
            var.set(accounts.get(key, "") if key in self._PLAIN_ACCOUNT_KEYS else "")

    def _update_stations_availability(self, root: Path) -> None:
        stations_dir = root / "stations"
        has_csv = stations_dir.is_dir() and any(stations_dir.glob("*.csv"))
        if has_csv:
            self.chk_stations.configure(state=tk.NORMAL)
        else:
            self.fresh_stations_var.set(False)
            self.chk_stations.configure(state=tk.DISABLED)

    def _update_urls_summary(self, root: Path) -> None:
        urls = build_service_urls(read_deploy_env(root))
        self.urls_label_var.set(
            f"Web: {urls.web}  |  API: {urls.api_docs}  |  Airflow: {urls.airflow}  |  Dask: {urls.dask}"
        )

    def _set_busy(self, busy: bool, status: str = "") -> None:
        self._busy = busy
        state = tk.DISABLED if busy else tk.NORMAL
        for btn in self._action_buttons:
            btn.configure(state=state)
        self.btn_cancel.configure(state=tk.NORMAL if busy else tk.DISABLED)
        if busy:
            self.progress.start(12)
        else:
            self.progress.stop()
        if status:
            self.status_var.set(status)

    def _run_background(
        self,
        title: str,
        fn: Callable[[ComposeRunner], Any],
        on_done: Callable[[Any], None],
        *,
        needs_runner: bool = True,
    ) -> None:
        if self._busy:
            messagebox.showinfo("Đang bận", "Đang có tác vụ chạy, vui lòng chờ hoặc bấm Hủy.")
            return
        runner: ComposeRunner | None = None
        if needs_runner:
            root = self._require_repo()
            if root is None:
                return
            try:
                runner = ComposeRunner(root)
            except ComposeError as exc:
                messagebox.showerror("Lỗi Compose", str(exc))
                return
        self._active_runner = runner
        self._set_busy(True, f"Đang chạy: {title}...")
        self._log(f"=== {title} ===")

        def worker() -> None:
            try:
                res = fn(runner)  # type: ignore[arg-type]
                self._events.put(("done", (on_done, res)))
            except Exception as exc:  # noqa: BLE001 - hiện lỗi ra GUI, không làm sập luồng nền
                self._events.put(("error", (title, str(exc))))

        threading.Thread(target=worker, daemon=True).start()

    def _drain_events(self) -> None:
        while True:
            try:
                kind, payload = self._events.get_nowait()
            except queue.Empty:
                break
            if kind == "log":
                self._log(payload)
            elif kind == "step":
                self._update_step_row(payload)
            elif kind == "done":
                callback, result = payload
                self._active_runner = None
                self._set_busy(False, "Sẵn sàng")
                callback(result)
            elif kind == "error":
                title, msg = payload
                self._active_runner = None
                self._set_busy(False, f"Lỗi: {title}")
                self._log(f"[LỖI] {title}: {msg}")
                messagebox.showerror(title, msg)
        self.after(_POLL_MS, self._drain_events)

    def _emit_line(self, line: str) -> None:
        self._events.put(("log", line))

    def _emit_step(self, event: StepEvent) -> None:
        self._events.put(("step", event))

    def _cancel_job(self) -> None:
        if self._active_runner is not None:
            self._log("[HỦY] Đang gửi yêu cầu dừng tiến trình...")
            self._active_runner.cancel()
            self.status_var.set("Đang hủy...")

    def _on_close(self) -> None:
        if self._busy:
            if not messagebox.askyesno(
                "Đang có tác vụ chạy",
                "Đang có lệnh Docker chạy. Bạn có muốn hủy tác vụ và thoát không?",
            ):
                return
            self._cancel_job()
        self.destroy()

    # ---------------------------------------------------------------- Tab 1: Preflight
    def _run_preflight(self) -> None:
        root_str = self.repo_var.get().strip()
        disk_target = Path(root_str) if root_str and Path(root_str).exists() else Path.home()
        ports = effective_ports({k: self.env_vars[k].get() for k in PORT_VARIABLES})
        required = DEFAULT_MIN_FREE_BYTES

        def task(_runner: Any) -> tuple[CheckResult, CheckResult, DiskCheck, list[PortStatus]]:
            return (
                check_docker(),
                check_compose(),
                check_disk_space(disk_target, required),
                check_ports(ports),
            )

        def done(res: tuple[CheckResult, CheckResult, DiskCheck, list[PortStatus]]) -> None:
            docker_res, compose_res, disk_res, port_list = res
            self.lbl_docker.set(
                f"Docker: [{'ĐẠT' if docker_res.ok else 'LỖI'}] {docker_res.detail}"
            )
            self.lbl_compose.set(
                f"Docker Compose: [{'ĐẠT' if compose_res.ok else 'LỖI'}] {compose_res.detail}"
            )
            self.lbl_disk.set(f"Ổ đĩa: [{'ĐẠT' if disk_res.ok else 'CẢNH BÁO'}] {disk_res.detail}")

            self._last_port_statuses = port_list
            for item in self.tree_ports.get_children():
                self.tree_ports.delete(item)
            has_suggestion = False
            for ps in port_list:
                state_txt = "Rảnh" if ps.free else f"Bận ({ps.reason})"
                sug_txt = str(ps.suggestion) if ps.suggestion is not None else "-"
                if ps.suggestion is not None:
                    has_suggestion = True
                self.tree_ports.insert("", tk.END, values=(ps.name, ps.port, state_txt, sug_txt))
            self.btn_apply_ports.configure(state=tk.NORMAL if has_suggestion else tk.DISABLED)
            self._log(
                f"[Preflight] Docker={'OK' if docker_res.ok else 'ERR'}, "
                f"Compose={'OK' if compose_res.ok else 'ERR'}, "
                f"Cổng bận={sum(1 for p in port_list if not p.free)}"
            )

        self._run_background("Kiểm tra môi trường", task, done, needs_runner=False)

    def _apply_suggested_ports(self) -> None:
        applied = 0
        for ps in self._last_port_statuses:
            if not ps.free and ps.suggestion is not None and ps.name in self.env_vars:
                self.env_vars[ps.name].set(str(ps.suggestion))
                applied += 1
        if applied:
            self._log(f"[Cổng] Đã điền {applied} cổng gợi ý sang Tab 2 (hãy bấm Lưu cấu hình).")
            self.notebook.select(1)

    @staticmethod
    def _open_docker_desktop() -> None:
        candidates = [
            Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
            / "Docker"
            / "Docker"
            / "Docker Desktop.exe",
            Path(os.environ.get("LocalAppData", "")) / "Docker" / "Docker Desktop.exe",
        ]
        exe = next((p for p in candidates if p.is_file()), None)
        if exe is None:
            messagebox.showinfo(
                "Không tìm thấy Docker Desktop",
                "Không thấy Docker Desktop.exe ở vị trí mặc định. Hãy mở thủ công từ Start Menu.",
            )
            return
        subprocess.Popen([str(exe)])

    # ---------------------------------------------------------------- Tab 2: .env
    def _choose_host_backup_dir(self) -> None:
        chosen = filedialog.askdirectory(title="Chọn thư mục lưu backup (BACKUP_HOST_DIR)")
        if chosen:
            self.env_vars["BACKUP_HOST_DIR"].set(chosen)

    def _collect_env_settings(self) -> dict[str, str]:
        return {k: v.get().strip() for k, v in self.env_vars.items() if v.get().strip()}

    def _preview_env(self) -> None:
        root = self._require_repo()
        if root is None:
            return
        try:
            plan = plan_deploy_env(
                root,
                self._collect_env_settings(),
                regenerate_secrets=self.regen_secrets_var.get(),
            )
        except EnvConfigError as exc:
            messagebox.showerror("Cấu hình không hợp lệ", str(exc))
            return
        lines = [
            f"Tệp đích: {plan.path}",
            f"Sinh mới secret: {', '.join(plan.generated) or '(không)'}",
            f"Giữ nguyên secret: {', '.join(plan.kept) or '(không)'}",
            f"Cài đặt cập nhật: {', '.join(plan.updated) or '(không)'}",
            f"Có thay đổi: {'Có' if plan.changed else 'Không'}",
        ]
        if plan.warnings:
            lines.append("Cảnh báo:\n- " + "\n- ".join(plan.warnings))
        messagebox.showinfo("Xem trước .env", "\n".join(lines))

    def _save_env(self) -> None:
        root = self._require_repo()
        if root is None:
            return
        if (
            self.regen_secrets_var.get()
            and (root / ".env").is_file()
            and not messagebox.askyesno(
                "Xác nhận sinh lại khóa bảo mật",
                "Sinh lại secret có thể làm mất truy cập dữ liệu Postgres/SeaweedFS/Airflow cũ. Tiếp tục?",
            )
        ):
            return
        try:
            plan = ensure_deploy_env(
                root,
                self._collect_env_settings(),
                regenerate_secrets=self.regen_secrets_var.get(),
            )
            saved_ed = save_source_accounts(
                root, {key: var.get() for key, var in self.account_vars.items()}
            )
        except EnvConfigError as exc:
            messagebox.showerror("Lưu cấu hình thất bại", str(exc))
            return
        self.regen_secrets_var.set(False)
        for key, var in self.account_vars.items():
            if key not in self._PLAIN_ACCOUNT_KEYS:
                var.set("")
        self._load_env_into_form(root)
        self._update_urls_summary(root)
        self._log(
            f"[.env] Đã lưu .env (sinh mới: {', '.join(plan.generated) or '0'}, "
            f"cập nhật: {', '.join(plan.updated) or '0'})"
        )
        if saved_ed:
            self._log(f"[.env] Đã ghi tài khoản nguồn dữ liệu vào .env: {', '.join(saved_ed)}")
        if plan.warnings:
            messagebox.showwarning("Cảnh báo cấu hình", "\n".join(plan.warnings))

    # ---------------------------------------------------------------- Tab 3: Init Data
    def _sync_init_mode(self) -> None:
        is_backup = self.init_mode_var.get() == "backup"
        for child in self.frame_restore.winfo_children():
            self._set_tree_state(child, tk.NORMAL if is_backup else tk.DISABLED)
        for child in self.frame_fresh.winfo_children():
            self._set_tree_state(child, tk.DISABLED if is_backup else tk.NORMAL)
        if is_backup:
            self._refresh_db_checkboxes()
            self._refresh_bucket_checkboxes()
        elif self.repo_var.get().strip():
            self._update_stations_availability(Path(self.repo_var.get().strip()))

    @classmethod
    def _set_tree_state(cls, widget: tk.Widget, state: str) -> None:
        if isinstance(widget, (ttk.Entry, ttk.Button, ttk.Checkbutton, ttk.Spinbox)):
            widget.configure(state=state)
        elif isinstance(widget, ttk.Combobox):
            widget.configure(state="readonly" if state == tk.NORMAL else tk.DISABLED)
        for child in widget.winfo_children():
            cls._set_tree_state(child, state)

    def _choose_restore_dir(self) -> None:
        chosen = filedialog.askdirectory(title="Chọn thư mục backup (chứa db/ và/hoặc files/)")
        if chosen:
            self.restore_dir_var.set(chosen)
            self._scan_backup()

    def _scan_backup(self) -> None:
        raw = self.restore_dir_var.get().strip()
        if not raw:
            messagebox.showinfo("Thiếu đường dẫn", "Hãy nhập hoặc chọn thư mục backup.")
            return
        scan = scan_backup_dir(raw)
        self._last_scan = scan
        labels = [format_snapshot_label(s) for s in scan.snapshots]
        self.combo_snapshot["values"] = labels
        if labels:
            self.combo_snapshot.current(0)
        else:
            self.snapshot_var.set("")
        self._refresh_db_checkboxes()
        self._refresh_bucket_checkboxes()

        self._log(
            f"[Backup] Quét {scan.root}: {len(scan.snapshots)} snapshot DB, "
            f"bucket có dữ liệu={', '.join(scan.selectable_buckets) or '(không)'}"
        )
        for w in scan.warnings:
            self._log(f"[Backup][Cảnh báo] {w}")
        if not scan.is_backup:
            messagebox.showwarning(
                "Thư mục backup chưa hợp lệ",
                "\n".join(scan.warnings) or "Không thấy snapshot DB hay gương S3.",
            )

    def _selected_snapshot(self) -> DbSnapshot | None:
        if not self._last_scan or not self._last_scan.snapshots:
            return None
        idx = self.combo_snapshot.current()
        if 0 <= idx < len(self._last_scan.snapshots):
            return self._last_scan.snapshots[idx]
        return self._last_scan.snapshots[0]

    def _refresh_db_checkboxes(self) -> None:
        if self.init_mode_var.get() != "backup":
            return
        snap = self._selected_snapshot()
        restorable = set(snap.restorable_databases) if snap else set()
        for db, chk in self.db_checks.items():
            if db in restorable:
                chk.configure(state=tk.NORMAL)
            else:
                self.db_vars[db].set(False)
                chk.configure(state=tk.DISABLED)

    def _refresh_bucket_checkboxes(self) -> None:
        if self.init_mode_var.get() != "backup":
            return
        for b, chk in self.bucket_checks.items():
            bm = self._last_scan.bucket(b) if self._last_scan else None
            if bm is None:
                chk.configure(text=b, state=tk.DISABLED)
                self.bucket_vars[b].set(False)
                continue
            chk.configure(text=format_bucket_label(bm))
            if bm.has_data:
                chk.configure(state=tk.NORMAL)
            else:
                self.bucket_vars[b].set(False)
                chk.configure(state=tk.DISABLED)

    def _clear_step_rows(self) -> None:
        for item in self.tree_steps.get_children():
            self.tree_steps.delete(item)
        self._step_rows.clear()

    def _update_step_row(self, event: StepEvent) -> None:
        label = {
            STEP_START: "Đang chạy",
            STEP_OK: "Xong",
            STEP_SKIP: "Bỏ qua",
            STEP_ERROR: "Lỗi",
        }.get(event.status, event.status)
        if event.step in self._step_rows:
            self.tree_steps.item(
                self._step_rows[event.step], values=(event.step, label, event.detail)
            )
        else:
            iid = self.tree_steps.insert("", tk.END, values=(event.step, label, event.detail))
            self._step_rows[event.step] = iid

    def _run_init(self) -> None:
        root = self._require_repo()
        if root is None:
            return
        if not (root / ".env").is_file():
            if messagebox.askyesno(
                "Chưa có .env",
                "Chưa thấy .env. Tự tạo từ cấu hình ở Bước 2 ngay bây giờ?",
            ):
                self._save_env()
            if not (root / ".env").is_file():
                return

        urls = build_service_urls(read_deploy_env(root))
        self._clear_step_rows()

        if self.init_mode_var.get() == "backup":
            raw_dir = self.restore_dir_var.get().strip()
            if not raw_dir:
                messagebox.showerror("Thiếu thư mục backup", "Hãy chọn thư mục backup trước.")
                return
            scan = (
                self._last_scan
                if self._last_scan and self._last_scan.root == Path(raw_dir)
                else scan_backup_dir(raw_dir)
            )
            self._last_scan = scan
            snap = self._selected_snapshot()
            dbs = tuple(db for db in RESTORE_DB_ORDER if self.db_vars[db].get())
            buckets = tuple(b for b in KNOWN_BUCKETS if self.bucket_vars[b].get())
            if not dbs and not buckets:
                messagebox.showerror("Chưa chọn dữ liệu", "Hãy chọn ít nhất 1 CSDL hoặc 1 bucket.")
                return
            if "raw" in buckets:
                bm = scan.bucket("raw")
                size_note = format_bytes(bm.disk_bytes) if bm else "lớn"
                if not messagebox.askyesno(
                    "Xác nhận nạp bucket raw",
                    f"Bucket 'raw' có dung lượng {size_note} và có thể mất nhiều thời gian để chép vào SeaweedFS. Tiếp tục?",
                ):
                    return
            opts = RestoreOptions(
                backup_dir=Path(raw_dir),
                snapshot_id=snap.id if (snap and dbs) else None,
                databases=dbs,
                buckets=buckets,
                overwrite_files=self.overwrite_files_var.get(),
                api_base_url=urls.api,
            )

            def task(runner: ComposeRunner) -> InitResult:
                return restore_from_backup(
                    runner,
                    opts,
                    on_step=self._emit_step,
                    on_line=self._emit_line,
                    scan=scan,
                )

        else:
            opts_fresh = FreshOptions(
                include_stations=self.fresh_stations_var.get(),
                build=self.fresh_build_var.get(),
                dask_workers=max(1, int(self.fresh_workers_var.get())),
                api_base_url=urls.api,
            )

            def task(runner: ComposeRunner) -> InitResult:
                return init_fresh(
                    runner,
                    opts_fresh,
                    on_step=self._emit_step,
                    on_line=self._emit_line,
                )

        def done(res: InitResult) -> None:
            self._refresh_stack_after_action()
            if res.warnings:
                messagebox.showwarning("Lưu ý sau khởi tạo", "\n".join(res.warnings))
            if res.ok:
                messagebox.showinfo(
                    "Khởi tạo thành công",
                    "Hệ thống đã sẵn sàng! Chuyển sang Bước 5 để kiểm tra tài khoản và mở Web.",
                )
                self.notebook.select(4)
            elif res.cancelled:
                messagebox.showinfo("Đã hủy", "Tác vụ khởi tạo đã được hủy.")
            else:
                messagebox.showerror("Khởi tạo thất bại", res.error or "Lỗi không xác định")

        self._run_background("Khởi tạo hệ thống", task, done)

    # ---------------------------------------------------------------- Tab 4: Stack
    def _populate_stack_tree(self, items: list[ServiceStatus]) -> None:
        for row in self.tree_stack.get_children():
            self.tree_stack.delete(row)
        for s in items:
            self.tree_stack.insert(
                "", tk.END, values=(s.service, s.state, s.health or "-", s.status)
            )

    def _refresh_stack_after_action(self) -> None:
        root = self.repo_var.get().strip()
        if not root or not is_valid_repo_root(root):
            return
        try:
            items = ComposeRunner(root).ps()
            self._populate_stack_tree(items)
        except ComposeError as exc:
            self._log(f"[ps] {exc}")

    def _refresh_stack_ps(self) -> None:
        def task(runner: ComposeRunner) -> list[ServiceStatus]:
            return runner.ps()

        self._run_background("Kiểm tra trạng thái container", task, self._populate_stack_tree)

    def _run_stack_up(self, *, build: bool) -> None:
        root = self._require_repo()
        if root is None:
            return
        urls = build_service_urls(read_deploy_env(root))
        workers = max(1, int(self.stack_workers_var.get()))

        def task(runner: ComposeRunner) -> tuple[bool, str]:
            res = runner.up(build=build, dask_workers=workers, on_line=self._emit_line)
            if res.cancelled:
                return False, "Đã hủy"
            if not res.ok:
                return False, res.error_tail() or f"Mã thoát {res.returncode}"
            hs = wait_for_api_health(
                urls.api, timeout_s=120.0, should_cancel=lambda: runner.cancelled
            )
            return hs.ok, hs.detail

        def done(out: tuple[bool, str]) -> None:
            ok, detail = out
            self._refresh_stack_after_action()
            if ok:
                messagebox.showinfo("Stack đã sẵn sàng", f"API health OK ({detail})")
            else:
                messagebox.showwarning("Chú ý", detail)

        self._run_background("Khởi động stack Docker", task, done)

    def _run_stack_stop(self) -> None:
        def task(runner: ComposeRunner) -> bool:
            res = runner.stop(on_line=self._emit_line)
            return res.ok

        def done(ok: bool) -> None:
            self._refresh_stack_after_action()
            if not ok:
                messagebox.showerror("Lỗi", "Dừng dịch vụ thất bại (xem log).")

        self._run_background("Dừng dịch vụ", task, done)

    def _run_stack_down(self) -> None:
        if not messagebox.askyesno(
            "Xác nhận tắt stack",
            "Chạy `docker compose down` để gỡ container/mạng (dữ liệu trong volume vẫn được giữ)?",
        ):
            return

        def task(runner: ComposeRunner) -> bool:
            res = runner.down(remove_volumes=False, on_line=self._emit_line)
            return res.ok

        def done(ok: bool) -> None:
            self._refresh_stack_after_action()
            if not ok:
                messagebox.showerror("Lỗi", "Tắt stack thất bại (xem log).")

        self._run_background("Tắt stack (down)", task, done)

    # ---------------------------------------------------------------- Tab 5: User & URLs
    def _check_users(self) -> None:
        def task(runner: ComposeRunner) -> bool:
            return has_users(runner)

        def done(found: bool) -> None:
            if found:
                self.user_check_var.set("Đã có ít nhất 1 tài khoản hoạt động trong CSDL.")
            else:
                self.user_check_var.set(
                    "Chưa có tài khoản nào — hãy tạo tài khoản Admin đầu tiên bên dưới."
                )

        self._run_background("Kiểm tra người dùng", task, done)

    def _create_user(self) -> None:
        try:
            username, password = validate_user_form(
                self.new_username_var.get(),
                self.new_pass_var.get(),
                self.new_pass2_var.get(),
            )
        except UserSetupError as exc:
            messagebox.showerror("Dữ liệu không hợp lệ", str(exc))
            return

        def task(runner: ComposeRunner) -> str:
            res = create_first_user(runner, username, password)
            return res.message

        def done(msg: str) -> None:
            self.new_pass_var.set("")
            self.new_pass2_var.set("")
            self.user_check_var.set(msg)
            self._log(f"[User] {msg}")
            messagebox.showinfo("Thành công", msg)

        self._run_background("Tạo tài khoản Admin", task, done)

    # ---------------------------------------------------------------- Tab 6: Nạp dữ liệu vệ tinh cục bộ
    def _choose_local_dir(self) -> None:
        chosen = filedialog.askdirectory(title="Chọn thư mục chứa tệp OCO-2 (.nc4) / GOSAT-2 (.h5)")
        if not chosen:
            return
        self.local_dir_var.set(chosen)
        if not self._busy:
            self._count_local_dir()

    def _count_local_dir(self) -> None:
        raw = self.local_dir_var.get().strip()
        if not raw:
            self.local_hint_var.set("Chưa chọn thư mục.")
            return

        def task(_runner: Any) -> FolderCount:
            return count_local_files(raw)

        def done(count: FolderCount) -> None:
            self.local_hint_var.set(
                f"Tìm thấy {count.describe()}."
                if count.total
                else "Không thấy tệp .nc4 hay .h5 nào trong thư mục này."
            )

        self._run_background("Đếm tệp trong thư mục", task, done, needs_runner=False)

    def _local_source_key(self) -> str:
        label = self.local_source_var.get()
        return next((key for key, text in SOURCE_CHOICES if text == label), "all")

    def _collect_local_options(self, *, dry_run: bool) -> LocalIngestOptions | None:
        raw_dir = self.local_dir_var.get().strip()
        if not raw_dir:
            messagebox.showerror("Thiếu thư mục", "Hãy chọn thư mục chứa tệp vệ tinh.")
            return None
        try:
            opts = LocalIngestOptions(
                src_dir=Path(raw_dir),
                source=self._local_source_key(),
                start=parse_day(self.local_start_var.get(), "Từ ngày"),
                end=parse_day(self.local_end_var.get(), "Đến ngày"),
                limit=parse_limit(self.local_limit_var.get()),
                version=self.local_version_var.get().strip() or None,
                retry_rejected=self.local_retry_var.get(),
                dry_run=dry_run,
                process=self.local_process_var.get(),
                use_dask=self.local_dask_var.get(),
            )
            validate_options(opts)
        except LocalIngestError as exc:
            messagebox.showerror("Tùy chọn không hợp lệ", str(exc))
            return None
        return opts

    def _run_local(self, *, dry_run: bool) -> None:
        if self._busy:
            messagebox.showinfo("Đang bận", "Đang có tác vụ chạy, vui lòng chờ hoặc bấm Hủy.")
            return
        opts = self._collect_local_options(dry_run=dry_run)
        if opts is None:
            return
        if not dry_run:
            extra = (
                "\nSau khi nạp sẽ xử lý thành lưới ngày + tháng (có thể rất lâu)."
                if opts.process
                else ""
            )
            if not messagebox.askyesno(
                "Xác nhận nạp dữ liệu",
                "Các tệp mới trong thư mục sẽ được tải lên S3 (bucket raw) và đăng ký vào CSDL. "
                "RAW bất biến: tệp đã nạp không bị ghi đè; một tệp lỗi không chặn tệp khác."
                f"{extra}\n\nNên bấm “Quét thử” trước. Tiếp tục?",
            ):
                return
        title = "Quét thử dữ liệu cục bộ" if dry_run else "Nạp dữ liệu cục bộ"
        self.local_result_var.set(f"Đang chạy: {title}...")

        def on_step(event: StepEvent) -> None:
            detail = f" — {event.detail}" if event.detail else ""
            self._emit_line(f"[{event.step}] {event.status}{detail}")

        def task(runner: ComposeRunner) -> LocalIngestResult:
            return run_local_ingest(runner, opts, on_step=on_step, on_line=self._emit_line)

        def done(res: LocalIngestResult) -> None:
            self._show_local_result(res, dry_run=dry_run)

        self._run_background(title, task, done)

    def _show_local_result(self, res: LocalIngestResult, *, dry_run: bool) -> None:
        tail = f"\n\n{res.output_tail}" if res.output_tail else ""
        if res.cancelled:
            message = "Đã hủy. Tệp đã nạp trước khi hủy vẫn được giữ; nạp lại để tiếp tục."
            self.local_result_var.set(message)
            self._log(f"[Nạp cục bộ] {message}")
        elif res.ok:
            message = (
                "Quét thử xong: xem danh sách tệp sẽ nạp trong nhật ký. Chưa ghi gì vào hệ thống."
                if dry_run
                else "Nạp xong. Xem số liệu chi tiết trong nhật ký."
            )
            self.local_result_var.set(message + tail)
            messagebox.showinfo("Hoàn tất", message + tail)
        elif res.has_problems:
            message = f"{res.error}. Các tệp còn lại vẫn được xử lý."
            self.local_result_var.set(message + tail)
            messagebox.showwarning("Xong nhưng có vấn đề", message + tail)
        else:
            message = res.error or "Thất bại"
            self.local_result_var.set(f"LỖI: {message}")
            self._log(f"[Nạp cục bộ] LỖI: {message}")
            messagebox.showerror("Nạp dữ liệu thất bại", message)

    def _open_service_url(self, key: str) -> None:
        root = self._require_repo()
        if root is None:
            return
        urls = build_service_urls(read_deploy_env(root))
        url = getattr(urls, key)
        webbrowser.open(url)


def run_gui(initial_repo: Path | str | None = None) -> int:
    app = LauncherApp(initial_repo=initial_repo)
    app.mainloop()
    return 0
