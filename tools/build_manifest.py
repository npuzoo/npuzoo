#!/usr/bin/env python3
"""Build the release manifest: which file `npuzoo pull NAME` downloads for which board.

Inputs, all in this repo:
  index/candidates.json   the models we plan to publish (hand-picked)
  index/community.json    every public .rkllm file (tools/build_community_index.py)
  matrix/conversion.json  our own conversions: which toolkit converts what, and how big
  index/verified.json     board runs that passed, one record per file and board
                          (added by hand after a board test; see check_verified)

Outputs (identical): index/manifest.json, and src/npuzoo/data/manifest.json so a
pip install works offline.

    python tools/build_manifest.py --fetch    # also refresh upstream facts from Hugging Face
    python tools/build_manifest.py            # rebuild from what is already in the repo

Manifest schema 2. One entry per model; each model has builds, keyed by
chip x weight format x toolkit (= the oldest runtime that loads the file):

  {"name": "qwen3-1.7b", "upstream": "Qwen/Qwen3-1.7B", "task": "chat",
   "license": "apache-2.0", "redistribute": "yes", "status": "candidate",
   "builds": [{"chip": "rk3588", "dtype": "w8a8", "toolkit": "1.2.1",
               "file": "...", "bytes": 1, "sha256": "...",
               "sources": {"huggingface": {"repo": "...", "path": "..."},
                           "modelscope": {"repo": "...", "path": "..."}},
               "origin": "npuzoo" | "community", "verified": false}]}

Builds with origin "community" are files other people published; we link to
them (downloads count for their authors) and say plainly that we have not
tested them. "verified" turns true only after a board run with a log: a
record in index/verified.json with the file's SHA-256, the board, the runtime
it ran on, the date and the npuzoo commit. That file is the only place a
build becomes verified, so a rebuild keeps it.

Standard library only. Runs in .github/workflows/manifest.yml.
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "tools"))

from npuzoo.community import claims_for, family_for_entry, judge, YES   # noqa: E402
from npuzoo.manifest import target_of                                                   # noqa: E402
from npuzoo.models import family_for_arch, family_for_name, ver                         # noqa: E402

CANDIDATES = os.path.join(ROOT, "index", "candidates.json")
COMMUNITY = os.path.join(ROOT, "index", "community.json")
MATRIX = os.path.join(ROOT, "matrix", "conversion.json")
VERIFIED = os.path.join(ROOT, "index", "verified.json")
OUTS = [os.path.join(ROOT, "index", "manifest.json"),
        os.path.join(ROOT, "src", "npuzoo", "data", "manifest.json")]

PERMISSIVE = {"apache-2.0", "mit", "bsd-3-clause", "bsd-2-clause", "bsd", "cc-by-4.0"}
# per chip and format, keep the best community build of the newest N toolkit lines
TOOLKIT_LINES = 2


# ---------------------------------------------------------------- upstream facts

def fetch_upstream(repo_id, get):
    """Facts Hugging Face publishes about the upstream model, or a 'missing' marker."""
    from build_community_index import license_of     # noqa: E402  (tools/, std lib only)
    q = [("expand[]", e) for e in ("cardData", "config", "safetensors", "gated", "lastModified", "tags")]
    url = "%s/api/models/%s?%s" % (os.environ.get("HF_ENDPOINT", "https://huggingface.co").rstrip("/"),
                                   repo_id, urllib.parse.urlencode(q))
    data, _ = get(url)
    stamp = time.strftime("%Y-%m-%d", time.gmtime())
    if not data:
        return {"found": False, "fetched": stamp}
    card = data.get("cardData") or {}
    cfg = data.get("config") or {}
    st = data.get("safetensors") or {}
    return {
        "found": True,
        "license": license_of(data),
        "license_name": card.get("license_name"),
        "license_link": card.get("license_link"),
        "gated": bool(data.get("gated")),
        "params": st.get("total"),
        "architectures": cfg.get("architectures"),
        "model_type": cfg.get("model_type"),
        "updated": (data.get("lastModified") or "")[:10] or None,
        "fetched": stamp,
    }


def redistribute(lic):
    if not lic:
        return "unknown"
    return "yes" if lic.lower() in PERMISSIVE else "conditions"


# ---------------------------------------------------------------- community builds

def _norm(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


# what people add to a model's name when they convert it; stripped before comparing
_DECOR = [
    r"\.rkllm$", r"rk3588s?|rk3576|rk3562|rv1126b?|rk182[0-9x]",
    r"w\d+a\d+(?:[-_]?g\d+)?", r"(?<![\d.])v?\d\.\d+\.\d+(?:b\d+)?(?![\d.])",
    r"opt[-_]?\d", r"hybrid(?:[-_]ratio)?[-_][\d.]+", r"ctx\d+", r"\d+core",
    r"(?<![a-z])(?:rkllm|rknn|npu|unsloth|normal|grq|rk)(?![a-z])",
]
_TAIL = re.compile(r"(instruct|chat|it)$")


def core_name(s):
    """'Qwen3-1.7B-RKLLM-v1.2.3' -> 'qwen317b': the model, without the conversion decorations."""
    low = (s or "").lower().replace("_", "-")
    for pat in _DECOR:
        low = re.sub(pat, " ", low)
    return _TAIL.sub("", _norm(low))


def is_same_model(entry, upstream):
    """Does a community file come from this upstream model, unmodified?

    The repo name, or one folder or the file name, must be the upstream's own
    name once conversion decorations are stripped: fine-tunes ('Vikhr-Qwen-2.5'),
    base models ('-Base') and other releases ('-2507') do not match. When
    Hugging Face records a base model, it must be the upstream too.
    """
    bm = entry.get("base_model")
    if bm and bm.lower() != upstream.lower():
        return False
    short = core_name(upstream.split("/")[-1])
    names = [entry["repo"].split("/")[-1]] + entry["path"].split("/")
    return any(core_name(n) == short for n in names)


def community_builds(model, files):
    """Best community files for each target this model is planned for."""
    targets = [tuple(t) for t in model.get("targets", [])]
    picked = {}
    for e in files:
        if e.get("source", "huggingface") != "huggingface" or e.get("gated"):
            continue
        if not (e.get("sha256") and e.get("bytes")):
            continue
        if not is_same_model(e, model["upstream"]):
            continue
        if "test" in e["repo"].lower():
            continue
        c = claims_for(e)
        if not (c["chip"] and c["dtype"] and c["toolkit"]) or "b" in c["toolkit"]:
            continue
        chip = "rk3588" if c["chip"] == "rk3588s" else c["chip"]
        dtype = c["dtype"] + ("_" + c["group"] if c["group"] else "")
        if (chip, dtype) not in targets:
            continue
        verdict, _ = judge(e, chip, c["toolkit"])
        if verdict != YES:
            continue
        line = ver(c["toolkit"])[:2] if ver(c["toolkit"]) else None
        key = (chip, dtype, line)
        plain = not re.search(r"hybrid[-_]ratio[-_](?!0\.0\b)[\d.]+", e["path"])
        rank = (e.get("downloads") or 0, plain, e.get("updated") or "", -len(e["path"]))
        if key not in picked or rank > picked[key][0]:
            picked[key] = (rank, e, c)
    builds = []
    for (chip, dtype, line), (_, e, c) in sorted(picked.items(), key=lambda kv: kv[0]):
        builds.append({
            "chip": chip, "dtype": dtype, "toolkit": c["toolkit"],
            "file": e["path"].split("/")[-1], "bytes": e["bytes"], "sha256": e["sha256"],
            "sources": {"huggingface": {"repo": e["repo"], "path": e["path"]}},
            "origin": "community", "author": e["repo"].split("/")[0],
            "license": e.get("license"), "verified": False, "verified_on": None,
        })
    # keep the newest TOOLKIT_LINES lines per chip and format
    out, seen = [], {}
    for b in sorted(builds, key=lambda b: ver(b["toolkit"]) or (0,), reverse=True):
        k = (b["chip"], b["dtype"])
        seen[k] = seen.get(k, 0) + 1
        if seen[k] <= TOOLKIT_LINES:
            out.append(b)
    return sorted(out, key=lambda b: (b["chip"], b["dtype"], ver(b["toolkit"]) or (0,)))


GENERIC = {"qwen", "llama", "gemma", "minicpm"}


def family_of(m, up):
    """RKLLM family: the candidate's own override, a specific name match, the architecture, a generic name match."""
    if "family" in m:
        key = m["family"]
        return None if key in (None, "none") else next(
            (f for f in (family_for_name(key),) if f and f["key"] == key), {"key": key, "since": None})
    by_name = family_for_name(m["upstream"].split("/")[-1])
    if by_name and by_name["key"] not in GENERIC:
        return by_name
    for arch in up.get("architectures") or []:
        by_arch = family_for_arch(arch)
        if by_arch:
            return by_arch
    return by_name


def matrix_rows(upstream, matrix):
    rows = []
    for rec in matrix.get("records", []):
        if rec.get("model", "").lower() != upstream.lower():
            continue
        for r in rec.get("results", []):
            rows.append({"toolkit": rec.get("toolkit"), "chip": r.get("target"), "dtype": r.get("dtype"),
                         "status": r.get("status"), "bytes": r.get("bytes") or None, "date": (rec.get("date") or "")[:10]})
    return rows


# ---------------------------------------------------------------- board runs that passed

# one record in index/verified.json; "checks" lists the board-test steps that passed
RECORD_FIELDS = ("model", "file", "sha256", "board", "chip", "runtime", "npuzoo", "commit", "date")
_RECORD_FORMAT = {
    "sha256": re.compile(r"[0-9a-f]{64}"),
    "runtime": re.compile(r"\d+\.\d+\.\d+"),
    "commit": re.compile(r"[0-9a-f]{7,40}"),
    "date": re.compile(r"\d{4}-\d{2}-\d{2}"),
    "chip": re.compile(r"rk\d{4}s?|rv\d{4}b?"),
}


def load_verified(path=None):
    """The records in index/verified.json; none when the file is not there."""
    path = path or VERIFIED
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return json.load(f).get("records", [])


def check_verified(records):
    """Problems with the records themselves (missing fields, wrong formats, duplicates)."""
    problems, seen = [], set()
    for i, r in enumerate(records):
        where = "record %d (%s)" % (i + 1, r.get("file") if isinstance(r, dict) else "?")
        if not isinstance(r, dict):
            problems.append("%s is not an object" % where)
            continue
        missing = [k for k in RECORD_FIELDS if not isinstance(r.get(k), str) or not r[k].strip()]
        if missing:
            problems.append("%s: missing %s" % (where, ", ".join(missing)))
            continue
        for k, pat in _RECORD_FORMAT.items():
            if not pat.fullmatch(r[k]):
                problems.append("%s: %s '%s' is not in the right form" % (where, k, r[k]))
        if not isinstance(r.get("checks"), list) or not r["checks"]:
            problems.append("%s: checks must list the steps that passed" % where)
        k = (r["sha256"], r["board"], r["runtime"])
        if k in seen:
            problems.append("%s: the same file, board and runtime twice" % where)
        seen.add(k)
    return problems


def _matches(rec, model, b):
    return (rec["model"] == model["name"] and rec["sha256"] == b.get("sha256")
            and target_of(rec["chip"]) == target_of(b.get("chip"))
            and (ver(rec["runtime"]) or (0,)) >= (ver(b.get("toolkit")) or (99,)))


def apply_verified(models, records):
    """Mark each build verified exactly when a record matches it; verified_on says where and when."""
    for m in models:
        for b in m["builds"]:
            recs = sorted((r for r in records if _matches(r, m, b)), key=lambda r: r["date"], reverse=True)
            b["verified"] = bool(recs)
            b["verified_on"] = "; ".join("%s, runtime %s, %s" % (r["board"], r["runtime"], r["date"])
                                         for r in recs) or None


def unmatched(manifest, records):
    """Records that match no build: a typo, or a build the manifest no longer lists."""
    return [r for r in records
            if not any(_matches(r, m, b) for m in manifest["models"] for b in m["builds"])]


# ---------------------------------------------------------------- build

def build(cands, community, matrix, verified=()):
    files = community.get("files", [])
    models = []
    for m in cands["models"]:
        up = m.get("upstream_facts") or {}
        fam = family_of(m, up)
        published = m.get("builds") or []          # npuzoo's own, added by the publish step
        builds = published + community_builds(m, files)
        models.append({
            "name": m["name"],
            "upstream": m["upstream"],
            "task": m["task"],
            "backend": m["backend"],
            "runs_with_npuzoo_run": m["backend"] == "rkllm",
            "family": fam["key"] if fam else None,
            "rkllm_since": fam["since"] if fam else None,
            "license": up.get("license"),
            "redistribute": redistribute(up.get("license")),
            "params": up.get("params"),
            "architectures": up.get("architectures"),
            "gated": up.get("gated"),
            "status": "published" if published else "candidate",
            "targets": [{"chip": c, "dtype": d} for c, d in m.get("targets", [])],
            "builds": builds,
            "matrix": matrix_rows(m["upstream"], matrix),
            "why": m.get("why"),
        })
    apply_verified(models, list(verified))
    return {
        "schema": 2,
        "generated": community.get("generated"),
        "note": "Which file `npuzoo pull` downloads for which board. Builds marked origin=community were "
                "published by other people; npuzoo links to them and has not tested them. "
                "verified=true only after a board run with a log.",
        "models": models,
    }


def dump(obj):
    return json.dumps(obj, ensure_ascii=False, indent=1, sort_keys=False) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--fetch", action="store_true", help="refresh upstream facts from the Hugging Face API")
    args = ap.parse_args(argv)
    with open(CANDIDATES, encoding="utf-8") as f:
        cands = json.load(f)
    if args.fetch:
        from build_community_index import _get    # noqa: E402
        for m in cands["models"]:
            m["upstream_facts"] = fetch_upstream(m["upstream"], _get)
            print("  %-40s %s" % (m["upstream"], m["upstream_facts"].get("license")
                                  if m["upstream_facts"]["found"] else "NOT FOUND"), file=sys.stderr)
            time.sleep(0.3)
        with open(CANDIDATES, "w", encoding="utf-8") as f:
            f.write(dump(cands))
    with open(COMMUNITY, encoding="utf-8") as f:
        community = json.load(f)
    with open(MATRIX, encoding="utf-8") as f:
        matrix = json.load(f)
    records = load_verified()
    problems = check_verified(records)
    if problems:
        for p in problems:
            print("✗ index/verified.json: " + p, file=sys.stderr)
        print("nothing written", file=sys.stderr)
        return 1
    manifest = build(cands, community, matrix, records)
    for r in unmatched(manifest, records):
        print("! index/verified.json: %s %s (%s) matches no build in the manifest"
              % (r["model"], r["file"], r["sha256"][:12]), file=sys.stderr)
    text = dump(manifest)
    for out in OUTS:
        with open(out, "w", encoding="utf-8") as f:
            f.write(text)
    n = sum(len(m["builds"]) for m in manifest["models"])
    v = sum(1 for m in manifest["models"] for b in m["builds"] if b["verified"])
    print("wrote %d models, %d builds (%d verified on a board)" % (len(manifest["models"]), n, v), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
