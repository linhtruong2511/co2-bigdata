"""Connector GOSAT-2 (NIES SFTP) với SFTP giả: không cần mạng, không cần tài khoản."""

from __future__ import annotations

import contextlib
import socket
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest
from tests.ingestion.test_gosat2_validator import make_gosat2_file

from co2 import domain
from co2.ingestion.connectors import Gosat2SftpConnector, make_connector
from co2.ingestion.connectors.gosat2_sftp import DEFAULT_ROOT
from co2.ingestion.downloader import download_with_retry
from co2.ingestion.errors import AuthenticationError, DownloadError, TransientDownloadError

ROOT = DEFAULT_ROOT


def name(day: str, version="0230", tail="030028") -> str:
    return f"GOSAT2TFTS2{day}_02SWFPV{version}{tail}.h5"


class FakeSftp:
    """``tree``: {thư mục: {tên tệp: nội dung bytes}}. ``fail``: tên hàm → ngoại lệ ném khi gọi."""

    def __init__(self, tree, fail=None):
        self.tree, self.fail = tree, dict(fail or {})
        self.gets: list[str] = []

    def _maybe_fail(self, op):
        if op in self.fail:
            raise self.fail[op]

    def listdir(self, path):
        self._maybe_fail("listdir")
        if path == ROOT:
            return sorted({d.removeprefix(ROOT + "/").split("/")[0] for d in self.tree})
        raise FileNotFoundError(path)

    def listdir_attr(self, path):
        self._maybe_fail("listdir_attr")
        if path not in self.tree:
            raise FileNotFoundError(2, "No such file", path)
        return [SimpleNamespace(filename=n, st_size=len(b)) for n, b in self.tree[path].items()]

    def get(self, remote, local):
        self._maybe_fail("get")
        self.gets.append(remote)
        d, _, n = remote.rpartition("/")
        if d not in self.tree or n not in self.tree[d]:
            raise FileNotFoundError(2, "No such file", remote)
        Path(local).write_bytes(self.tree[d][n])


def connector(tree, *, fail=None, version=None):
    sftp = FakeSftp(tree, fail)

    @contextlib.contextmanager
    def session():
        yield sftp

    return Gosat2SftpConnector(version=version, session_factory=session), sftp


TREE = {
    f"{ROOT}/0230/2026": {
        name("20260102"): b"b" * 30,
        name("20260101"): b"a" * 20,
        name("20260103"): b"c" * 10,
        "README.txt": b"x",  # không phải .h5
        "GOSAT2TFTS2bad_02SWFPV0230.h5": b"x",  # tên sai mẫu
        name("20260104", version="0221"): b"v" * 5,  # phiên bản khác nằm nhầm thư mục
    },
    f"{ROOT}/0230/2025": {name("20251231"): b"z" * 7},
    f"{ROOT}/0221/2026": {name("20260101", version="0221"): b"q"},
}


def test_default_version_is_the_newest_published_one():
    assert Gosat2SftpConnector().version == domain.SOURCES["gosat2"].version == "0230"
    assert Gosat2SftpConnector(version="v0220").version == "0220"


def test_search_filters_sorts_and_carries_size():
    c, _ = connector(TREE)
    out = c.search(date(2026, 1, 1), date(2026, 1, 3))
    assert [(f.day, f.name, f.size_bytes) for f in out] == [
        (date(2026, 1, 1), name("20260101"), 20),
        (date(2026, 1, 2), name("20260102"), 30),
        (date(2026, 1, 3), name("20260103"), 10),
    ]
    assert out[0].ref == f"{ROOT}/0230/2026/{name('20260101')}"


def test_search_ignores_other_suffix_bad_name_and_other_version():
    c, _ = connector(TREE)
    names = {f.name for f in c.search(date(2026, 1, 1), date(2026, 12, 31))}
    assert names == {name("20260101"), name("20260102"), name("20260103")}


def test_search_spans_years_and_skips_missing_year_directory():
    c, _ = connector(TREE)
    out = c.search(date(2025, 12, 31), date(2026, 1, 1))
    assert [f.day for f in out] == [date(2025, 12, 31), date(2026, 1, 1)]
    assert c.search(date(2027, 1, 1), date(2027, 1, 5)) == []  # chưa có thư mục năm 2027


def test_version_selects_directory():
    c, _ = connector(TREE, version="0221")
    assert [f.name for f in c.search(date(2026, 1, 1), date(2026, 1, 1))] == [
        name("20260101", version="0221")
    ]


def test_list_versions():
    c, _ = connector(TREE)
    assert c.list_versions() == ["0221", "0230"]


def test_download_writes_file_and_leaves_no_part(tmp_path):
    c, sftp = connector(TREE)
    f = c.search(date(2026, 1, 1), date(2026, 1, 1))[0]
    p = c.download(f, tmp_path / "out")
    assert p.name == f.name and p.read_bytes() == b"a" * 20
    assert sftp.gets == [f.ref]
    assert [x.name for x in (tmp_path / "out").iterdir()] == [f.name]


def test_download_size_mismatch_is_transient_and_cleans_up(tmp_path):
    from co2.ingestion.base import RemoteFile

    c, _ = connector(TREE)
    f = RemoteFile(
        name("20260101"),
        date(2026, 1, 1),
        ref=f"{ROOT}/0230/2026/{name('20260101')}",
        size_bytes=99,
    )
    with pytest.raises(TransientDownloadError, match="nhận 20 byte"):
        c.download(f, tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_download_missing_remote_file_is_permanent(tmp_path):
    from co2.ingestion.base import RemoteFile

    c, _ = connector(TREE)
    f = RemoteFile(name("20260110"), date(2026, 1, 10), ref=f"{ROOT}/0230/2026/{name('20260110')}")
    with pytest.raises(DownloadError, match="không còn trên máy chủ"):
        c.download(f, tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_download_works_with_the_generic_retrying_downloader(tmp_path):
    c, sftp = connector(TREE)
    f = c.search(date(2026, 1, 2), date(2026, 1, 2))[0]
    assert download_with_retry(c, f, tmp_path).read_bytes() == b"b" * 30
    assert len(sftp.gets) == 1


@pytest.mark.parametrize(
    ("op", "exc", "expected"),
    [
        ("listdir_attr", OSError("Socket is closed"), TransientDownloadError),
        ("listdir_attr", EOFError(), TransientDownloadError),
        ("listdir_attr", TimeoutError("timed out"), TransientDownloadError),
        ("listdir_attr", PermissionError("denied"), DownloadError),
    ],
)
def test_search_error_classification(op, exc, expected):
    c, _ = connector(TREE, fail={op: exc})
    with pytest.raises(expected):
        c.search(date(2026, 1, 1), date(2026, 1, 2))


def test_paramiko_errors_during_session_are_transient():
    paramiko = pytest.importorskip("paramiko")
    c, _ = connector(
        TREE, fail={"listdir_attr": paramiko.SSHException("Server connection dropped")}
    )
    with pytest.raises(TransientDownloadError, match="SSH"):
        c.search(date(2026, 1, 1), date(2026, 1, 2))


def test_missing_credentials_is_auth_error_without_network(monkeypatch):
    monkeypatch.delenv("GOSAT2_USER", raising=False)
    monkeypatch.delenv("GOSAT2_PASSWORD", raising=False)

    def boom(*a, **k):
        raise AssertionError("không được mở kết nối khi thiếu thông tin đăng nhập")

    monkeypatch.setattr(socket, "create_connection", boom)
    with pytest.raises(AuthenticationError, match="GOSAT2_USER"):
        Gosat2SftpConnector().search(date(2026, 1, 1), date(2026, 1, 2))


def _patch_paramiko(monkeypatch, connect_exc=None, sock_exc=None):
    paramiko = pytest.importorskip("paramiko")
    monkeypatch.setenv("GOSAT2_USER", "u")
    monkeypatch.setenv("GOSAT2_PASSWORD", "p")

    def create_connection(addr, timeout=None):
        if sock_exc:
            raise sock_exc
        return object()

    class FakeTransport:
        closed = False

        def __init__(self, sock):
            pass

        def connect(self, **kw):
            if connect_exc:
                raise connect_exc

        def close(self):
            FakeTransport.closed = True

    monkeypatch.setattr(socket, "create_connection", create_connection)
    monkeypatch.setattr(paramiko, "Transport", FakeTransport)
    return paramiko, FakeTransport


def test_wrong_password_is_auth_error_and_transport_is_closed(monkeypatch):
    paramiko = pytest.importorskip("paramiko")
    _, transport = _patch_paramiko(monkeypatch, connect_exc=paramiko.AuthenticationException("bad"))
    with pytest.raises(AuthenticationError, match="đăng nhập SFTP"):
        Gosat2SftpConnector().search(date(2026, 1, 1), date(2026, 1, 2))
    assert transport.closed


@pytest.mark.parametrize("which", ["sock", "ssh"])
def test_network_failure_when_connecting_is_transient(monkeypatch, which):
    paramiko = pytest.importorskip("paramiko")
    kw = (
        {"sock_exc": TimeoutError("timed out")}
        if which == "sock"
        else {"connect_exc": paramiko.SSHException("banner")}
    )
    _patch_paramiko(monkeypatch, **kw)
    with pytest.raises(TransientDownloadError, match="không kết nối được"):
        Gosat2SftpConnector().search(date(2026, 1, 1), date(2026, 1, 2))


def test_validate_uses_gosat2_validator(tmp_path):
    c, _ = connector(TREE)
    good = make_gosat2_file(tmp_path / name("20210120", version="0220"), day=date(2021, 1, 20))
    v = c.validate(good)
    assert v.ok and v.info.n_aoi == 2
    bad = tmp_path / "bad.h5"
    bad.write_bytes(b"khong phai hdf5")
    assert not c.validate(bad).ok


def test_make_connector_builds_sftp_connector_and_passes_version():
    c = make_connector("gosat2", version="0220")
    assert isinstance(c, Gosat2SftpConnector) and c.version == "0220"
    assert make_connector("gosat2").version == "0230"


def test_make_connector_refuses_to_relabel_earthdata_version():
    with pytest.raises(ValueError, match="gắn với concept_id"):
        make_connector("oco3", version="9r")
    assert make_connector("oco3", version="v11r").source == "oco3"  # cùng phiên bản: được
