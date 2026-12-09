"""Các bước DAG (`co2.orchestration`): không cần Airflow.

Phần đầu là test thuần (thay `run_ingest` bằng bản giả). Phần `integration` chạy trên Postgres
tạm + S3 thật: RAW tổng hợp → `process_step` → `monthly_step`, dùng `layout`/`raw_version` tạm.
"""

from __future__ import annotations

from datetime import date

import pytest

from co2 import domain, ingestion
from co2 import orchestration as orch
from co2.ingestion import NoWatermarkError, ingest_local_file
from co2.ingestion.pipeline import IngestSummary
from co2.processing import Params
from co2.storage import zarr_io

# --- parse_day -----------------------------------------------------------------------------


def test_parse_day():
    assert orch.parse_day(None, "start") is None
    assert orch.parse_day("", "start") is None
    assert orch.parse_day("2026-01-05", "start") == date(2026, 1, 5)
    assert orch.parse_day(date(2026, 1, 5), "start") == date(2026, 1, 5)


@pytest.mark.parametrize("bad", ["05/01/2026", "2026-13-01", "abc"])
def test_parse_day_invalid_is_fatal(bad):
    with pytest.raises(orch.FatalError, match="start"):
        orch.parse_day(bad, "start")


# --- ingest_step (run_ingest giả) ---------------------------------------------------------


def _summary(**kw) -> IngestSummary:
    s = IngestSummary(date(2026, 1, 1), date(2026, 1, 3), "incremental", found=3)
    for k, v in kw.items():
        setattr(s, k, v)
    return s


@pytest.fixture
def fake_ingest(monkeypatch):
    """Thay `run_ingest`; trả về danh sách tham số nhận được."""
    calls: list[dict] = []
    box: dict = {"result": _summary(skipped=3)}

    def fake(**kw):
        calls.append(kw)
        if isinstance(box["result"], Exception):
            raise box["result"]
        return box["result"]

    monkeypatch.setattr(ingestion, "run_ingest", fake)
    return calls, box


def test_ingest_no_new_files_is_success_with_zero_registered(fake_ingest):
    calls, _ = fake_ingest
    out = orch.ingest_step()
    assert out["registered"] == 0 and out["skipped"] == 3 and out["mode"] == "incremental"
    # mặc định: tăng dần (không start), lookback 7 ngày
    assert calls[0]["start"] is None and calls[0]["lookback_days"] == 7


def test_ingest_passes_params_and_returns_json_types(fake_ingest):
    calls, box = fake_ingest
    box["result"] = _summary(registered=2, skipped=1, rejected=[("a.nc4", "hỏng")])
    out = orch.ingest_step(
        start="2026-01-01", end="2026-01-03", lookback_days=3, retry_rejected=True
    )
    assert calls[0]["start"] == date(2026, 1, 1) and calls[0]["end"] == date(2026, 1, 3)
    assert calls[0]["lookback_days"] == 3 and calls[0]["retry_rejected"] is True
    assert out["registered"] == 2 and out["rejected"] == [["a.nc4", "hỏng"]]
    assert out["start"] == "2026-01-01"  # str, đi qua XCom được


def test_ingest_defaults_to_oco2_and_passes_source(fake_ingest):
    calls, box = fake_ingest
    assert orch.ingest_step()["source"] == "oco2" and calls[0]["source"] == "oco2"
    box["result"] = _summary(source="gosat2", registered=1)
    out = orch.ingest_step(source="gosat2", start="2026-09-01")
    assert calls[1]["source"] == "gosat2" and out["source"] == "gosat2"
    assert orch.ingest_step(source="")["source"] == "oco2"  # trống = mặc định


@pytest.mark.parametrize("bad", ["modis", "OCO2", 3])
def test_ingest_unknown_source_is_fatal_before_any_work(fake_ingest, bad):
    calls, _ = fake_ingest
    with pytest.raises(orch.FatalError, match="source"):
        orch.ingest_step(source=bad)
    assert calls == []


def test_ingest_auth_error_names_the_source(fake_ingest):
    _, box = fake_ingest
    box["result"] = _summary(auth_error="Authentication failed")
    with pytest.raises(orch.FatalError, match="nguồn gosat2"):
        orch.ingest_step(source="gosat2")


def test_ingest_rejected_files_do_not_fail_the_run(fake_ingest):
    _, box = fake_ingest
    box["result"] = _summary(rejected=[("a.nc4", "thiếu biến")])
    assert orch.ingest_step()["registered"] == 0  # không ném lỗi


def test_ingest_failed_files_raise_incomplete_for_retry(fake_ingest):
    _, box = fake_ingest
    box["result"] = _summary(registered=1, failed=[("b.nc4", "TransientDownloadError: timeout")])
    with pytest.raises(orch.IngestIncomplete, match="1/3 tệp lỗi"):
        orch.ingest_step()


def test_ingest_auth_error_is_fatal_not_retried(fake_ingest):
    _, box = fake_ingest
    box["result"] = _summary(auth_error="Token does not exist")
    with pytest.raises(orch.FatalError, match="xác thực"):
        orch.ingest_step()


def test_ingest_without_watermark_is_fatal(fake_ingest):
    _, box = fake_ingest
    box["result"] = NoWatermarkError("danh mục rỗng")
    with pytest.raises(orch.FatalError, match="danh mục rỗng"):
        orch.ingest_step()


def test_ingest_search_failure_propagates_so_airflow_retries(fake_ingest):
    _, box = fake_ingest
    box["result"] = ingestion.TransientDownloadError("tìm kiếm: hết retry")
    with pytest.raises(ingestion.TransientDownloadError):
        orch.ingest_step()


def test_ingest_start_after_end_is_fatal(fake_ingest):
    _, box = fake_ingest
    box["result"] = ValueError("start 2026-02-01 sau end 2026-01-01")
    with pytest.raises(orch.FatalError, match="sau end"):
        orch.ingest_step(start="2026-02-01", end="2026-01-01")


# --- process_step: kiểm tra đầu vào (không cần hạ tầng) -----------------------------------


def test_process_force_without_start_is_fatal():
    with pytest.raises(orch.FatalError, match="force"):
        orch.process_step(force=True)


def test_process_start_after_end_is_fatal():
    with pytest.raises(orch.FatalError, match="sau end"):
        orch.process_step(start="2026-02-01", end="2026-01-01")


# --- process_step + monthly_step trên hạ tầng thật ----------------------------------------

P = Params(res_deg=0.5)  # lưới 40 x 36 cho nhanh
D1, D2, D3 = date(2026, 1, 1), date(2026, 1, 2), date(2026, 2, 1)


def fname(day: date) -> str:
    return f"oco2_LtCO2_{day:%y%m%d}_B11300Ar_260529211516s.nc4"


@pytest.fixture
def env(migrated, raw_version, layout, tmp_path, make_lite_file):
    class Env:
        engine = migrated
        src = tmp_path / "src"
        tmp = tmp_path / "tmp"

        def add(self, day):
            p = make_lite_file(self.src / fname(day), day=day)
            ingest_local_file(p, version=raw_version, engine=migrated)

        def process(self, **kw):
            return orch.process_step(
                params=P,
                version=raw_version,
                layout=layout,
                engine=migrated,
                tmp_root=self.tmp,
                today=date(2026, 3, 1),
                **kw,
            )

        def monthly(self, ok_days):
            return orch.monthly_step(ok_days, params=P, version=raw_version, layout=layout)

    e = Env()
    e.tmp.mkdir()
    for d in (D1, D2, D3):
        e.add(d)
    return e


@pytest.mark.integration
def test_process_default_window_handles_everything_pending_then_nothing(env):
    out = env.process()  # không start/end: mọi tệp chưa xử lý
    assert out["n_files"] == 3 and out["ok"] == 3 and out["errors"] == []
    assert out["ok_days"] == ["2026-01-01", "2026-01-02", "2026-02-01"]  # str, sắp tăng

    again = env.process()  # idempotent: không còn gì để làm, vẫn thành công
    assert again["n_files"] == 3 and again["skipped"] == 3 and again["ok"] == 0
    assert again["ok_days"] == []


@pytest.mark.integration
def test_process_explicit_window_and_force(env):
    env.process()
    only_jan = env.process(start="2026-01-01", end="2026-01-31", force=True)
    assert only_jan["ok"] == 2 and only_jan["ok_days"] == ["2026-01-01", "2026-01-02"]


@pytest.mark.integration
def test_process_error_is_reported_not_raised_then_retried(env, monkeypatch):
    """Một tệp lỗi → vẫn trả kết quả (DAG quyết định); lần sau xử lý lại đúng tệp đó."""
    from co2.processing import pipeline

    real = pipeline.process_raw_file

    def flaky(task, params, tmp_root=None, fs=None):
        if task.day == D2:
            return {"status": "ERROR", "error": "hỏng giả lập", "elapsed_s": 0.0}
        return real(task, params, tmp_root, fs)

    monkeypatch.setattr(pipeline, "process_raw_file", flaky)
    out = env.process()
    assert out["ok"] == 2 and len(out["errors"]) == 1 and out["errors"][0][0] == fname(D2)
    assert out["ok_days"] == ["2026-01-01", "2026-02-01"]

    monkeypatch.setattr(pipeline, "process_raw_file", real)
    retry = env.process()
    assert retry["ok"] == 1 and retry["skipped"] == 2 and retry["ok_days"] == ["2026-01-02"]


@pytest.mark.integration
def test_monthly_aggregates_only_affected_months(env, layout):
    ok_days = env.process()["ok_days"]
    out = env.monthly(ok_days)
    assert out["months"] == ["2026-01", "2026-02"] and out["written"] == ["2026-01", "2026-02"]
    ds = zarr_io.open_grid(layout.grid_monthly_zarr(P.res_deg))
    try:
        assert int(ds["n_days"].sel(time="2026-01-01").max()) == 2  # 2 ngày trong tháng 1
        assert int(ds["n_days"].sel(time="2026-02-01").max()) == 1
    finally:
        ds.close()

    # chỉ ngày của tháng 2 → chỉ tháng 2 được gộp lại
    assert env.monthly(["2026-02-01"]) == {"months": ["2026-02"], "written": ["2026-02"]}


@pytest.mark.integration
def test_monthly_with_no_new_days_does_nothing(env):
    assert env.monthly([]) == {"months": [], "written": []}


# --- luật tham số dùng chung với API (co2.run_params) ------------------------------------------
@pytest.mark.parametrize("bad", [-1, 367, True, "abc"])
def test_ingest_lookback_out_of_range_is_fatal(fake_ingest, bad):
    calls, _ = fake_ingest
    with pytest.raises(orch.FatalError, match="lookback_days"):
        orch.ingest_step(lookback_days=bad)
    assert calls == []  # chưa gọi run_ingest: sai tham số thì không đụng NASA/S3


# --- nhiều nguồn (OCO-2 + GOSAT-2), không cần hạ tầng ---------------------------------------------
def test_process_step_all_sources_and_monthly_by_source(monkeypatch):
    from co2.processing import auxiliary as aux_mod
    from co2.processing import monthly as m_mod
    from co2.processing import pipeline as p_mod
    from co2.processing.monthly import MonthlySummary, MonthResult
    from co2.processing.pipeline import RunSummary

    ran, ran_aux = [], []

    def fake_run(start, end, **kw):
        src = kw["source"]
        ran.append((src, kw.get("version")))
        s = RunSummary(start, end, "h", n_files=1, ok=1)
        if src == "gosat2":
            s.ok_days = [date(2021, 1, 20)]
        return s

    def fake_aux(start, end, **kw):
        ran_aux.append(kw)
        s = aux_mod.AuxSummary(start, end, "a", n_files=2, ok=2)
        s.ok_days = [date(2021, 1, 20), date(2021, 1, 21)]
        return s

    m_ran = []

    def fake_monthly(start, end, **kw):
        m_ran.append((kw.get("source"), start))
        ms = MonthlySummary(start, end)
        ms.months.append(MonthResult(start.year, start.month, True, 1, 31, 10, 2))
        return ms

    monkeypatch.setattr(p_mod, "run", fake_run)
    monkeypatch.setattr(aux_mod, "run_aux", fake_aux)
    monkeypatch.setattr(m_mod, "run_monthly", fake_monthly)

    out = orch.process_step(start="2021-01-01", end="2021-01-31")
    # "all" = mọi nguồn sounding (oco2, gosat2, acos, oco3, theo thứ tự cố định) rồi ERA5
    assert ran == [(src, None) for src in domain.SOUNDING_SOURCES]
    assert len(ran_aux) == 1 and ran_aux[0]["force"] is False
    assert out["ok_days_by_source"] == {
        **{src: (["2021-01-20"] if src == "gosat2" else []) for src in domain.SOUNDING_SOURCES},
        "era5": ["2021-01-20", "2021-01-21"],
    }
    assert out["ok_days"] == ["2021-01-20", "2021-01-21"] and out["params_hash"] == "h"
    assert out["n_files"] == len(domain.SOUNDING_SOURCES) + 2

    # lưới tháng chỉ có cho nguồn sounding: ngày ERA5 không sinh lời gọi run_monthly
    mout = orch.monthly_step(out["ok_days_by_source"])
    assert m_ran == [("gosat2", date(2021, 1, 1))]
    assert mout["written"] == ["gosat2:2021-01"]
    assert mout["months"] == ["gosat2:2021-01"]


def test_process_step_era5_only_runs_aux_and_passes_infra_kwargs(monkeypatch):
    from co2.processing import auxiliary as aux_mod
    from co2.processing import pipeline as p_mod

    def boom(*a, **k):
        raise AssertionError("không được chạy lưới XCO2 khi chỉ chọn ERA5")

    got = {}

    def fake_aux(start, end, **kw):
        got.update(kw)
        return aux_mod.AuxSummary(start, end, "a", n_files=1, ok=1)

    monkeypatch.setattr(p_mod, "run", boom)
    monkeypatch.setattr(aux_mod, "run_aux", fake_aux)
    out = orch.process_step(
        start="2026-01-01", end="2026-01-02", source="era5", engine="E", write_soundings=False
    )
    assert out["ok_days_by_source"] == {"era5": []} and out["params_hash"] == "a"
    # tham số riêng của lưới XCO2 (write_soundings) không lọt sang run_aux; tham số hạ tầng thì có
    assert got["engine"] == "E" and "write_soundings" not in got and got["force"] is False


def test_process_step_unknown_source_is_fatal(monkeypatch):
    with pytest.raises(orch.FatalError, match="source"):
        orch.process_step(source="modis")


def test_process_step_single_source_and_version_keep_oco2_only(monkeypatch):
    from co2.processing import pipeline as p_mod
    from co2.processing.pipeline import RunSummary

    ran = []

    def fake_run(start, end, **kw):
        ran.append((kw["source"], kw.get("version")))
        return RunSummary(start, end, "h")

    monkeypatch.setattr(p_mod, "run", fake_run)
    orch.process_step(start="2021-01-01", end="2021-01-31", source="gosat2")
    orch.process_step(start="2021-01-01", end="2021-01-31", version="vX")  # hành vi cũ: chỉ OCO-2
    assert ran == [("gosat2", None), ("oco2", "vX")]
