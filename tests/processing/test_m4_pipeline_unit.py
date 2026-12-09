"""`pipeline.run` truyền đúng nguồn/phiên bản xuống writer (không cần Postgres/S3: mọi biên bị giả)."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd

from co2.processing import pipeline
from co2.processing.discover import RawTask
from co2.processing.params import Params


def test_run_passes_task_version_and_source_to_writers(monkeypatch):
    task = RawTask(1, "f.h5", "raw/gosat2/f.h5", None, None, date(2023, 2, 1),
                   source="gosat2", version="v02.00")  # fmt: skip
    seen: dict = {}

    def fake_discover(start, end, **kw):
        seen["discover"] = kw
        return [task]

    def fake_init(params, **kw):
        seen["init"] = kw

    def fake_process(t, params, tmp_root=None, fs=None):
        return {
            "status": "OK", "raw_file_id": t.raw_file_id, "file_name": t.file_name,
            "n_total": 2, "n_aoi": 1, "n_qc": 1, "n_cells": 1,
            "grids": {"n_obs": np.ones((1, 1))}, "soundings": pd.DataFrame({"a": [1]}),
            "download_s": 0.0, "read_s": 0.0, "compute_s": 0.0, "elapsed_s": 0.1,
        }  # fmt: skip

    def fake_write_soundings(df, **kw):
        seen["soundings"] = kw
        return len(df)

    def fake_write_grid(params, day, grids, **kw):
        seen["grid"] = (day, kw)

    monkeypatch.setattr(pipeline, "discover", fake_discover)
    monkeypatch.setattr(pipeline, "filter_needing_processing", lambda ids, **kw: list(ids))
    monkeypatch.setattr(pipeline, "init_grid_store", fake_init)
    monkeypatch.setattr(pipeline, "process_raw_file", fake_process)
    monkeypatch.setattr(pipeline, "write_soundings_day", fake_write_soundings)
    monkeypatch.setattr(pipeline, "write_grid_day", fake_write_grid)
    monkeypatch.setattr(pipeline, "record_processing_run", lambda **kw: seen.setdefault("rec", kw))

    s = pipeline.run(date(2023, 2, 1), date(2023, 2, 1), Params(), source="gosat2")

    assert (s.ok, s.n_errors, s.ok_days) == (1, 0, [date(2023, 2, 1)])
    assert seen["discover"]["source"] == "gosat2"
    assert seen["discover"]["product"] is None and seen["discover"]["version"] is None
    assert seen["init"]["source"] == "gosat2" and seen["init"]["version"] is None
    assert seen["soundings"]["version"] == "v02.00"  # phiên bản của TỆP, không phải tham số run
    assert seen["soundings"]["source"] == "gosat2"
    assert seen["grid"][0] == date(2023, 2, 1) and seen["grid"][1]["source"] == "gosat2"
    assert seen["rec"]["status"] == "OK"
