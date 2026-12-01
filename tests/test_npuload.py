"""The NPU load counter: parsing, sampling, and the 'not on the NPU' verdict."""
import json
import time

from npuzoo import npuload, bench, rkllm_rt as rt
from npuzoo.runner import perf_line
from tests.test_runner import FakeLib

THREE = "NPU load:  Core0: 37%, Core1: 35%, Core2:  36%,\n"


def test_parse_driver_formats():
    assert npuload.parse_load(THREE) == [37, 35, 36]
    assert npuload.parse_load("NPU load:  Core1:  5%, Core0: 70%,") == [70, 5]      # sorted by core
    assert npuload.parse_load("NPU load:  23%\n") == [23]
    assert npuload.parse_load("") is None and npuload.parse_load("garbage") is None


def test_read_load_says_why_it_cannot(tmp_path):
    p = tmp_path / "load"
    p.write_text(THREE)
    assert npuload.read_load(str(p)) == ([37, 35, 36], None)
    cores, why = npuload.read_load(str(tmp_path / "missing"))
    assert cores is None and "does not exist" in why

    def denied(path):
        raise PermissionError(13, "Permission denied")
    cores, why = npuload.read_load(str(p), opener=denied)
    assert cores is None and "sudo" in why
    p.write_text("something else")
    assert "format" in npuload.read_load(str(p))[1]


def test_cpu_times_reads_proc_stat(tmp_path):
    p = tmp_path / "stat"
    p.write_text("cpu  100 0 50 800 50 0 0 0 0 0\ncpu0 1 2 3\n")
    assert npuload.cpu_times(str(p)) == (150, 1000)
    assert npuload.cpu_times(str(tmp_path / "none")) is None


def test_sampler_records_load(tmp_path, monkeypatch):
    p = tmp_path / "load"
    p.write_text(THREE)
    monkeypatch.setenv("NPUZOO_NPU_LOAD", str(p))
    with npuload.Sampler(interval=0.005) as s:
        time.sleep(0.05)
    assert s.summary["npu_mean"] == 36.0 and s.summary["npu_max"] == 37 and s.summary["samples"] >= 2
    assert s.summary["per_core"] == [37.0, 35.0, 36.0]


def test_sampler_without_counter(tmp_path, monkeypatch):
    monkeypatch.setenv("NPUZOO_NPU_LOAD", str(tmp_path / "missing"))
    with npuload.Sampler(interval=0.005) as s:
        pass
    assert "npu_mean" not in s.summary and "does not exist" in s.summary["error"]
    assert npuload.verdict(s.summary) is None and "not recorded" in npuload.describe(s.summary)


def test_verdict_only_when_plainly_idle():
    idle = {"samples": 12, "npu_mean": 0.5, "npu_max": 2, "cpu_busy": 85.0}
    v = npuload.verdict(idle)
    assert v and "did not run on the NPU" in v and "85%" in v
    assert npuload.verdict(dict(idle, npu_max=40)) is None          # the NPU did work
    assert npuload.verdict(dict(idle, samples=2)) is None           # too short to judge
    assert npuload.verdict({"samples": 9, "error": "root-only"}) is None


def test_merge_runs():
    m = npuload.merge([{"samples": 3, "npu_mean": 30.0, "npu_max": 50, "cpu_busy": 20.0},
                       {"samples": 4, "npu_mean": 40.0, "npu_max": 60, "cpu_busy": 30.0}, None])
    assert m == {"source": None, "samples": 7, "npu_mean": 35.0, "npu_max": 60, "cpu_busy": 25.0}
    assert npuload.merge([{"samples": 0, "error": "root-only"}])["error"] == "root-only"
    assert npuload.merge([]) is None


def test_bench_reports_npu_load(tmp_path, monkeypatch):
    p = tmp_path / "load"
    p.write_text(THREE)
    monkeypatch.setenv("NPUZOO_NPU_LOAD", str(p))
    s = rt.Session(FakeLib("1.3"), "1.3", "/m.rkllm")
    res = bench.run_workloads(s, repeats=2, sample_interval=0.001)
    for name in ("chat", "long-prompt"):
        assert res[name]["npu_load"]["npu_mean"] == 36.0
    json.dumps(res)


def test_perf_line_flags_a_cpu_only_run():
    perf = {"prefill_ms": 250.0, "prefill_tokens": 50, "generate_ms": 1000.0, "generate_tokens": 12,
            "memory_mb": 1890.5}
    assert "NPU 36% (max 37%)" in perf_line(perf, None, {"samples": 5, "npu_mean": 36.0, "npu_max": 37})
    line = perf_line(perf, None, {"samples": 8, "npu_mean": 0.0, "npu_max": 1, "cpu_busy": 97.0})
    assert "✗" in line and "did not run on the NPU" in line
