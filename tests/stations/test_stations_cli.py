"""CLI `python -m co2.stations`: phân tích tham số và mã thoát (hai bước được thay bằng giả)."""

from __future__ import annotations

import pytest

from co2.stations import __main__ as cli
from co2.stations.ingest import IngestFileResult, IngestSummary
from co2.stations.process import ProcessFileResult, ProcessSummary


@pytest.fixture
def fakes(monkeypatch):
    calls = {"ingest": [], "process": []}
    out = {
        "ingest": IngestSummary("v1", (), ()),
        "process": ProcessSummary("v1", (), 0, ()),
    }

    def ingest(src, **kw):
        calls["ingest"].append((src, kw))
        return out["ingest"]

    def process(**kw):
        calls["process"].append(kw)
        return out["process"]

    monkeypatch.setattr(cli, "ingest_stations", ingest)
    monkeypatch.setattr(cli, "process_stations", process)
    monkeypatch.setattr(cli, "_load_env", lambda files: None)
    return calls, out


def test_ingest_parses_args(fakes, tmp_path):
    calls, _ = fakes
    assert cli.main(["ingest", "--src", str(tmp_path)]) == 0
    ((src, kw),) = calls["ingest"]
    assert str(src) == str(tmp_path) and kw == {"batch": "v1"}
    assert cli.main(["ingest", "--src", str(tmp_path), "--batch", "v2"]) == 0
    assert calls["ingest"][1][1] == {"batch": "v2"}


def test_ingest_requires_src(fakes):
    with pytest.raises(SystemExit) as e:
        cli.main(["ingest"])
    assert e.value.code == 2


def test_process_force_flag(fakes):
    calls, _ = fakes
    assert cli.main(["process"]) == 0
    assert calls["process"][-1] == {"batch": "v1", "force": False}
    assert cli.main(["process", "--batch", "v3", "--force"]) == 0
    assert calls["process"][-1] == {"batch": "v3", "force": True}


def test_exit_code_propagates(fakes, tmp_path):
    _, out = fakes
    out["ingest"] = IngestSummary(
        "v1", (IngestFileResult("a.csv", "a.csv", "measurements", None, False, False, "lỗi"),), ()
    )
    out["process"] = ProcessSummary(
        "v1", (ProcessFileResult(1, "a.csv", "measurements", "ERROR", None, 0, "lỗi"),), 0, ()
    )
    assert cli.main(["ingest", "--src", str(tmp_path)]) == 1
    assert cli.main(["process"]) == 1


def test_missing_src_dir_returns_2(fakes, tmp_path):
    calls, _ = fakes
    assert cli.main(["ingest", "--src", str(tmp_path / "khong_co")]) == 2
    assert calls["ingest"] == []


def test_no_subcommand_exits_2(fakes):
    with pytest.raises(SystemExit) as e:
        cli.main([])
    assert e.value.code == 2
