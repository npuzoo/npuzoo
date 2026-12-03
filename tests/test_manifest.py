"""Release manifest, chip detection and pull's choice of file."""
import hashlib
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))

from npuzoo import manifest as mf
from npuzoo import registry
from npuzoo.doctor import detect_chip, compatible_list
import build_manifest as bm


# ---------------------------------------------------------------- chip detection

@pytest.mark.parametrize("compat,board,chip", [
    ("radxa,rock-5b-plus\x00rockchip,rk3588\x00", "Radxa ROCK 5B+", "rk3588"),
    ("radxa,rock-5a\x00rockchip,rk3588s\x00", "Radxa ROCK 5A", "rk3588s"),          # not rk3588
    ("rockchip,rk3588s-orangepi-5\x00rockchip,rk3588s\x00", "Orange Pi 5", "rk3588s"),
    ("radxa,rock-4d\x00rockchip,rk3576\x00", "Radxa ROCK 4D", "rk3576"),
    ("radxa,rock3a\x00rockchip,rk3568\x00", "Radxa ROCK3 Model A", "rk3568"),
    ("friendlyelec,nanopc-t6\x00rockchip,rk3588\x00", None, "rk3588"),
    ("", "Some board with RK3588S inside", "rk3588s"),                                 # model string only
    (None, None, None),
    ("raspberrypi,5-model-b\x00brcm,bcm2712\x00", "Raspberry Pi 5 Model B", None),
])
def test_detect_chip(compat, board, chip):
    assert detect_chip(compat, board) == chip


def test_compatible_list_splits_on_nul():
    assert compatible_list("radxa,rock-5b-plus\x00rockchip,rk3588\x00") == ["radxa,rock-5b-plus", "rockchip,rk3588"]


# ---------------------------------------------------------------- choosing a build

def _b(chip, dtype, toolkit, name=None, **kw):
    d = {"chip": chip, "dtype": dtype, "toolkit": toolkit, "file": name or "%s-%s-%s.rkllm" % (chip, dtype, toolkit),
         "bytes": 10, "sha256": "0" * 64, "origin": "community", "author": "someone", "verified": False,
         "sources": {"huggingface": {"repo": "someone/m", "path": name or "%s-%s-%s.rkllm" % (chip, dtype, toolkit)}}}
    d.update(kw)
    return d


MODEL = {"name": "qwen3-1.7b", "upstream": "Qwen/Qwen3-1.7B", "rkllm_since": "1.2.1", "runs_with_npuzoo_run": True,
         "builds": [_b("rk3588", "w8a8", "1.2.1"), _b("rk3588", "w8a8", "1.2.3"),
                    _b("rk3576", "w8a8", "1.2.3"), _b("rk3576", "w4a16_g128", "1.2.3")]}


def test_same_pull_picks_different_files_on_rk3588_and_rk3576():
    a, _ = mf.select(MODEL, "rk3588", "1.2.3")
    b, _ = mf.select(MODEL, "rk3576", "1.2.3")
    assert a["file"] == "rk3588-w8a8-1.2.3.rkllm"
    assert b["file"] == "rk3576-w8a8-1.2.3.rkllm"
    assert a["file"] != b["file"]


def test_rk3588s_uses_rk3588_builds():
    b, _ = mf.select(MODEL, "rk3588s", "1.2.3")
    assert b["chip"] == "rk3588"


def test_never_picks_a_newer_toolkit_than_the_runtime():
    b, notes = mf.select(MODEL, "rk3588", "1.2.1")
    assert b["toolkit"] == "1.2.1" and notes == []
    b, notes = mf.select(MODEL, "rk3588", "1.2.2")          # same 1.2 line, newest that fits
    assert b["toolkit"] == "1.2.1"


def test_older_line_is_chosen_with_a_warning():
    b, notes = mf.select(MODEL, "rk3588", "1.3.1")
    assert b["toolkit"] == "1.2.3"
    assert any("too old" in n for n in notes)


def test_runtime_too_old_for_the_family():
    b, why = mf.select(MODEL, "rk3588", "1.1.4")
    assert b is None and "1.2.1" in why[0]


def test_runtime_older_than_every_build():
    m = dict(MODEL, rkllm_since=None, builds=[_b("rk3588", "w8a8", "1.2.3")])
    b, why = mf.select(m, "rk3588", "1.2.1")
    assert b is None and "upgrade librkllmrt" in why[0]


def test_no_build_for_this_chip_names_the_chips_that_have_one():
    b, why = mf.select(MODEL, "rk3562", "1.2.3")
    assert b is None and "RK3576" in why[0] and "RK3588" in why[0]


def test_candidate_without_builds():
    b, why = mf.select(dict(MODEL, builds=[]), "rk3588", "1.2.3")
    assert b is None and "nothing is published" in why[0]


def test_unknown_chip_asks_for_board():
    b, why = mf.select(MODEL, None, None)
    assert b is None and "--board" in why[0]


def test_unknown_runtime_takes_newest_and_says_what_it_needs():
    b, notes = mf.select(MODEL, "rk3588", None)
    assert b["toolkit"] == "1.2.3" and "1.2.3" in notes[0]


def test_verified_beats_community():
    m = dict(MODEL, builds=[_b("rk3588", "w8a8", "1.2.3", name="community.rkllm"),
                            _b("rk3588", "w8a8", "1.2.1", name="ours.rkllm", origin="npuzoo", verified=True)])
    b, _ = mf.select(m, "rk3588", "1.2.3")
    assert b["file"] == "ours.rkllm"


def test_w8a8_preferred_over_w4a16_on_rk3576():
    b, _ = mf.select(MODEL, "rk3576", "1.2.3")
    assert b["dtype"] == "w8a8"


def test_find_model_by_name_upstream_or_short_name():
    man = {"models": [MODEL]}
    assert mf.find_model(man, "qwen3-1.7b") is MODEL
    assert mf.find_model(man, "Qwen/Qwen3-1.7B") is MODEL
    assert mf.find_model(man, "Qwen3-1.7B") is MODEL
    assert mf.find_model(man, "llama") is None


def test_source_order(monkeypatch):
    monkeypatch.delenv("NPUZOO_SOURCE", raising=False)
    b = _b("rk3588", "w8a8", "1.2.3")
    b["sources"]["modelscope"] = {"repo": "npuzoo/m", "path": "x.rkllm"}
    assert [s for s, _ in mf.source_urls(b)] == ["huggingface", "modelscope"]
    assert [s for s, _ in mf.source_urls(b, "modelscope")] == ["modelscope", "huggingface"]


# ---------------------------------------------------------------- pull end to end, over file:// URLs

def _fake_site(tmp_path, monkeypatch):
    """Two 'published' files on a local Hugging Face; a manifest pointing at them."""
    site = tmp_path / "hf"
    files = {}
    for chip in ("rk3588", "rk3576"):
        data = ("model for %s" % chip).encode() * 100
        path = site / "someone" / "m" / "resolve" / "main" / ("q-%s.rkllm" % chip)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        files[chip] = (len(data), hashlib.sha256(data).hexdigest())
    monkeypatch.setenv("HF_ENDPOINT", "file://" + str(site))
    man = {"schema": 2, "models": [{
        "name": "q", "upstream": "x/Q", "task": "chat", "rkllm_since": "1.2.1", "runs_with_npuzoo_run": True,
        "license": "apache-2.0",
        "builds": [_b(c, "w8a8", "1.2.3", name="q-%s.rkllm" % c, bytes=files[c][0], sha256=files[c][1])
                   for c in files]}]}
    p = tmp_path / "manifest.json"
    p.write_text(json.dumps(man))
    # a fake file is not a real model; inspect would rightly fail it
    monkeypatch.setattr("npuzoo.inspect.inspect_file", lambda *a, **k: [])
    return str(p)


def test_pull_downloads_the_file_for_each_chip(tmp_path, monkeypatch, capsys):
    src = _fake_site(tmp_path, monkeypatch)
    for chip in ("rk3588", "rk3576"):
        dest = tmp_path / ("out-" + chip)
        assert registry.cmd_pull("q", src, board=chip, runtime="1.2.3", dest=str(dest)) == 0
        assert os.listdir(dest) == ["q-%s.rkllm" % chip]
    out = capsys.readouterr().out
    assert "has not tested it" in out and "License: apache-2.0" in out


def test_pull_dry_run_downloads_nothing(tmp_path, monkeypatch, capsys):
    src = _fake_site(tmp_path, monkeypatch)
    dest = tmp_path / "out"
    assert registry.cmd_pull("q", src, board="rk3588", runtime="1.2.3", dest=str(dest), dry_run=True) == 0
    assert not dest.exists()
    assert "q-rk3588.rkllm" in capsys.readouterr().out


def test_pull_refuses_with_a_reason(tmp_path, monkeypatch, capsys):
    src = _fake_site(tmp_path, monkeypatch)
    assert registry.cmd_pull("q", src, board="rk3562", runtime="1.2.3", dest=str(tmp_path / "o")) == 1
    out = capsys.readouterr().out
    assert "No RK3562 build" in out and "npuzoo find Q" in out


def test_pull_checksum_mismatch_fails(tmp_path, monkeypatch, capsys):
    src = _fake_site(tmp_path, monkeypatch)
    man = json.load(open(src))
    man["models"][0]["builds"][0]["sha256"] = "f" * 64
    json.dump(man, open(src, "w"))
    assert registry.cmd_pull("q", src, board="rk3588", runtime="1.2.3", dest=str(tmp_path / "o")) == 1
    assert "SHA-256 does not match" in capsys.readouterr().out


def test_pull_needs_force_for_encoder_models(tmp_path, monkeypatch, capsys):
    src = _fake_site(tmp_path, monkeypatch)
    man = json.load(open(src))
    man["models"][0]["runs_with_npuzoo_run"] = False
    man["models"][0]["task"] = "vision"
    json.dump(man, open(src, "w"))
    assert registry.cmd_pull("q", src, board="rk3588", runtime="1.2.3", dest=str(tmp_path / "o")) == 1
    assert "--force" in capsys.readouterr().out
    assert registry.cmd_pull("q", src, board="rk3588", runtime="1.2.3", dest=str(tmp_path / "o"), force=True) == 0


def test_legacy_schema_1_index_still_works(monkeypatch, capsys):
    monkeypatch.setattr(registry, "collect", lambda: {"chip": "rk3588"})
    assert registry.cmd_pull("nope", registry.DEMO_INDEX) == 1
    assert "not found" in capsys.readouterr().out
    monkeypatch.setattr(registry, "collect", lambda: {"chip": "rk3576"})
    assert registry.cmd_pull("qwen3-1.7b", registry.DEMO_INDEX) == 1          # targets rk3588


def test_list_marks_what_fits(tmp_path, monkeypatch, capsys):
    src = _fake_site(tmp_path, monkeypatch)
    assert registry.cmd_list(src, board="rk3576", runtime="1.2.3") == 0
    assert "toolkit 1.2.3" in capsys.readouterr().out


# ---------------------------------------------------------------- the shipped manifest

def _shipped():
    with open(os.path.join(ROOT, "index", "manifest.json"), encoding="utf-8") as f:
        return json.load(f)


def test_packaged_copy_matches_the_index():
    a = open(os.path.join(ROOT, "index", "manifest.json"), encoding="utf-8").read()
    b = open(mf.PACKAGED, encoding="utf-8").read()
    assert a == b, "run: python tools/build_manifest.py"


def test_shipped_manifest_is_well_formed():
    man = _shipped()
    assert man["schema"] == 2
    names = [m["name"] for m in man["models"]]
    assert len(names) == len(set(names)) == 20
    records = bm.load_verified()
    for m in man["models"]:
        for b in m["builds"]:
            assert b["origin"] in ("npuzoo", "community")
            assert b["sha256"] and b["bytes"] and b["sources"]
            # verified only with a board run on record for this very file
            assert b["verified"] == any(r["sha256"] == b["sha256"] and r["model"] == m["name"] for r in records)
            assert bool(b["verified_on"]) == b["verified"]
            assert {"chip": b["chip"], "dtype": b["dtype"]} in m["targets"]


def test_shipped_verification_records_are_well_formed_and_used():
    records = bm.load_verified()
    assert bm.check_verified(records) == []
    assert bm.unmatched(_shipped(), records) == []


def test_shipped_manifest_is_reproducible():
    with open(bm.CANDIDATES, encoding="utf-8") as f:
        cands = json.load(f)
    with open(bm.COMMUNITY, encoding="utf-8") as f:
        community = json.load(f)
    with open(bm.MATRIX, encoding="utf-8") as f:
        matrix = json.load(f)
    assert bm.dump(bm.build(cands, community, matrix, bm.load_verified())) == bm.dump(_shipped())


# ---------------------------------------------------------------- board runs on record (index/verified.json)

def _rec(**kw):
    r = {"model": "qwen3-1.7b", "file": "q.rkllm", "sha256": "a" * 64, "board": "Radxa ROCK 5B+",
         "chip": "rk3588", "runtime": "1.2.3", "npuzoo": "0.2.2", "commit": "2c097d0", "date": "2026-12-04",
         "checks": ["pull", "run", "bench", "serve"]}
    r.update(kw)
    return r


def _model(*builds):
    return {"name": "qwen3-1.7b", "builds": [dict(b) for b in builds]}


def test_a_record_marks_its_build_verified_and_nothing_else():
    m = _model(_b("rk3588", "w8a8", "1.2.3", sha256="a" * 64, verified_on=None),
               _b("rk3588", "w8a8", "1.2.1", sha256="b" * 64, verified_on=None))
    bm.apply_verified([m], [_rec()])
    assert [b["verified"] for b in m["builds"]] == [True, False]
    assert m["builds"][0]["verified_on"] == "Radxa ROCK 5B+, runtime 1.2.3, 2026-12-04"
    assert m["builds"][1]["verified_on"] is None


def test_a_rebuild_keeps_the_verification():
    # build_manifest writes verified=False for every community file; the record turns it back on
    m = _model(_b("rk3588", "w8a8", "1.2.3", sha256="a" * 64, verified=False, verified_on=None))
    bm.apply_verified([m], [_rec()])
    assert m["builds"][0]["verified"] is True


def test_a_claim_without_a_record_is_dropped():
    m = _model(_b("rk3588", "w8a8", "1.2.3", sha256="a" * 64, verified=True, verified_on="somewhere"))
    bm.apply_verified([m], [])
    assert m["builds"][0]["verified"] is False and m["builds"][0]["verified_on"] is None


@pytest.mark.parametrize("rec", [
    _rec(model="qwen3-4b"),                   # another model
    _rec(sha256="c" * 64),                    # another file
    _rec(chip="rk3576"),                      # another chip
    _rec(runtime="1.2.1"),                    # a runtime older than the file's toolkit cannot have run it
])
def test_a_record_must_match_model_file_chip_and_runtime(rec):
    m = _model(_b("rk3588", "w8a8", "1.2.3", sha256="a" * 64, verified_on=None))
    bm.apply_verified([m], [rec])
    assert m["builds"][0]["verified"] is False
    assert bm.unmatched({"models": [m]}, [rec]) == [rec]


def test_rk3588s_board_verifies_the_rk3588_build():
    m = _model(_b("rk3588", "w8a8", "1.2.3", sha256="a" * 64, verified_on=None))
    bm.apply_verified([m], [_rec(chip="rk3588s", board="Orange Pi 5")])
    assert m["builds"][0]["verified"] is True


def test_newest_run_first_when_several_boards_ran_it():
    m = _model(_b("rk3588", "w8a8", "1.2.3", sha256="a" * 64, verified_on=None))
    bm.apply_verified([m], [_rec(date="2026-12-04"), _rec(board="Orange Pi 5", chip="rk3588s", date="2026-12-09")])
    assert m["builds"][0]["verified_on"].startswith("Orange Pi 5, runtime 1.2.3, 2026-12-09; Radxa ROCK 5B+")


@pytest.mark.parametrize("rec,why", [
    ({k: v for k, v in _rec().items() if k != "commit"}, "missing commit"),
    (_rec(sha256="xyz"), "sha256"),
    (_rec(runtime="v1.2.3"), "runtime"),
    (_rec(date="4 Dec 2026"), "date"),
    (_rec(commit="main"), "commit"),
    (_rec(chip="RK3588"), "chip"),
    (_rec(checks=[]), "checks"),
])
def test_bad_records_are_refused(rec, why):
    problems = bm.check_verified([rec])
    assert problems and why in problems[0]


def test_the_same_run_twice_is_refused():
    assert "twice" in bm.check_verified([_rec(), _rec(date="2026-12-05")])[0]


def test_build_manifest_refuses_to_write_with_a_bad_record(tmp_path, monkeypatch):
    bad = tmp_path / "verified.json"
    bad.write_text(json.dumps({"records": [_rec(sha256="nope")]}))
    monkeypatch.setattr(bm, "VERIFIED", str(bad))
    outs = [str(tmp_path / "a.json"), str(tmp_path / "b.json")]
    monkeypatch.setattr(bm, "OUTS", outs)
    assert bm.main([]) == 1
    assert not any(os.path.exists(o) for o in outs)


def test_pull_and_list_say_where_a_community_file_ran(tmp_path, monkeypatch, capsys):
    src = _fake_site(tmp_path, monkeypatch)
    man = json.load(open(src))
    b = man["models"][0]["builds"][0]
    b.update(verified=True, verified_on="Radxa ROCK 5B+, runtime 1.2.3, 2026-12-04")
    json.dump(man, open(src, "w"))
    assert registry.cmd_pull("q", src, board=b["chip"], runtime="1.2.3", dest=str(tmp_path / "o"), dry_run=True) == 0
    out = capsys.readouterr().out
    assert "ran it on Radxa ROCK 5B+, runtime 1.2.3, 2026-12-04" in out and "has not tested" not in out
    assert registry.cmd_list(src, board=b["chip"], runtime="1.2.3") == 0
    assert "tested on a board" in capsys.readouterr().out


# ---------------------------------------------------------------- matching community files

@pytest.mark.parametrize("repo,path,base,ok", [
    ("GatekeeperZA/Qwen3-1.7B-RKLLM-v1.2.3", "Qwen3-1.7B-w8a8-rk3588.rkllm", "Qwen/Qwen3-1.7B", True),
    ("someone/Qwen3-1.7B-RKLLM-RK3588", "Qwen3-1.7B_W8A8_RK3588_rkllm-1.2.1.rkllm", None, True),
    ("dulimov/Qwen3-1.7B-rk3588-1.2.1-base", "Qwen3-1.7B-rk3588-w8a8.rkllm", "Qwen/Qwen3-1.7B-Base", False),
    ("someone/tomi-qwen3-1.7b-rkllm", "model.rkllm", "Qwen/Qwen3-1.7B", False),        # a fine-tune
    ("romancone/rkllm-models", "models/qwen3-1.7b/rk3588/rkllm-1.3.0/w8a8/model.rkllm", None, True),
])
def test_is_same_model(repo, path, base, ok):
    assert bm.is_same_model({"repo": repo, "path": path, "base_model": base}, "Qwen/Qwen3-1.7B") is ok


def test_fine_tunes_and_other_releases_do_not_match():
    e = {"repo": "th3fox/Vikhr-Qwen-2.5-1.5B-Instruct-rk3588-1.1.2", "path": "x.rkllm", "base_model": None}
    assert not bm.is_same_model(e, "Qwen/Qwen2.5-1.5B-Instruct")
    e = {"repo": "a/Qwen3-4B-Instruct-2507-rk3588-1.2.2", "path": "x.rkllm", "base_model": None}
    assert not bm.is_same_model(e, "Qwen/Qwen3-4B")


def test_pull_again_does_not_download_again(tmp_path, monkeypatch, capsys):
    src = _fake_site(tmp_path, monkeypatch)
    dest = tmp_path / "out"
    assert registry.cmd_pull("q", src, board="rk3588", runtime="1.2.3", dest=str(dest)) == 0
    # the site is gone: a second pull can only succeed from the file already here
    import shutil
    shutil.rmtree(tmp_path / "hf")
    capsys.readouterr()
    assert registry.cmd_pull("q", src, board="rk3588", runtime="1.2.3", dest=str(dest)) == 0
    out = capsys.readouterr().out
    assert "Already downloaded" in out and "↓" not in out


def test_pull_replaces_a_damaged_file(tmp_path, monkeypatch, capsys):
    src = _fake_site(tmp_path, monkeypatch)
    dest = tmp_path / "out"
    assert registry.cmd_pull("q", src, board="rk3588", runtime="1.2.3", dest=str(dest)) == 0
    f = dest / "q-rk3588.rkllm"
    good = f.read_bytes()
    f.write_bytes(b"x" * len(good))           # same size, wrong bytes
    capsys.readouterr()
    assert registry.cmd_pull("q", src, board="rk3588", runtime="1.2.3", dest=str(dest)) == 0
    assert "↓" in capsys.readouterr().out
    assert f.read_bytes() == good
