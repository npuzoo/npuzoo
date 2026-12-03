"""npuzoo pull / npuzoo list — the release manifest.

The manifest (index/manifest.json, built by tools/build_manifest.py) lists the
models npuzoo publishes. Each model has builds keyed by chip, weight format
and toolkit version; a .rkllm file loads only on a runtime at least as new as
the toolkit that made it. pull reads this board's chip from the device tree
and its runtime from librkllmrt, picks the one build that fits, downloads it
(Hugging Face, or ModelScope), checks size and SHA-256, and runs inspect.

Until our own conversions are published, some builds point at files other
people published; those say origin=community, and pull says so before
downloading. A build is verified=true only once it passed the board test on
a real board (index/verified.json); pull says on which board and runtime.
"""
import json
import os
import sys
import time
import urllib.request

from . import USER_AGENT
from .doctor import RK_CHIPS
from .models import ver

MANIFEST_URL = "https://raw.githubusercontent.com/npuzoo/npuzoo/main/index/manifest.json"
PACKAGED = os.path.join(os.path.dirname(__file__), "data", "manifest.json")
HOME = os.path.expanduser(os.environ.get("NPUZOO_HOME", "~/.npuzoo"))
CACHE = os.path.join(HOME, "manifest.json")
MAX_AGE = 24 * 3600

# RK3588S boards run RK3588 builds: same NPU, one RKLLM target
SAME_TARGET = {"rk3588s": "rk3588"}
SOURCE_ORDER = ("huggingface", "modelscope")


def target_of(chip):
    return SAME_TARGET.get((chip or "").lower(), (chip or "").lower()) or None


# ---------------------------------------------------------------- loading

def load(src=None, refresh=False, now=None, out=sys.stderr):
    """(manifest, where it came from). Remote copy cached for a day; offline falls back to the packaged one."""
    src = src or os.environ.get("NPUZOO_MANIFEST") or MANIFEST_URL
    if not src.startswith(("http://", "https://")):
        with open(src, encoding="utf-8") as f:
            return json.load(f), src
    now = now or time.time()
    if not refresh and os.path.exists(CACHE) and now - os.path.getmtime(CACHE) < MAX_AGE:
        with open(CACHE, encoding="utf-8") as f:
            return json.load(f), CACHE
    try:
        req = urllib.request.Request(src, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read()
        data = json.loads(raw.decode("utf-8"))
        os.makedirs(HOME, exist_ok=True)
        with open(CACHE, "wb") as f:
            f.write(raw)
        return data, src
    except Exception as e:
        for fallback in (CACHE, PACKAGED):
            if os.path.exists(fallback):
                out.write("! could not fetch the manifest (%s); using %s\n" % (e, fallback))
                with open(fallback, encoding="utf-8") as f:
                    return json.load(f), fallback
        raise


def find_model(manifest, name):
    """A model by its npuzoo name, its upstream repo id, or the upstream's short name."""
    want = (name or "").strip().lower()
    for key in ("name", "upstream"):
        for m in manifest.get("models", []):
            if (m.get(key) or "").lower() == want:
                return m
    for m in manifest.get("models", []):
        if (m.get("upstream") or "").split("/")[-1].lower() == want:
            return m
    return None


# ---------------------------------------------------------------- choosing

def _dtype_rank(chip, dtype):
    order = (RK_CHIPS.get(target_of(chip)) or {}).get("dtypes") or []
    base = (dtype or "").split("_")[0]
    for i, d in enumerate(order):
        if d == dtype or d == base:
            return i
    return len(order)


def _rank(b):
    return (bool(b.get("verified")), b.get("origin") == "npuzoo",
            -_dtype_rank(b.get("chip"), b.get("dtype")), ver(b.get("toolkit")) or (0, 0, 0))


def select(model, chip, runtime=None):
    """(build, notes) for this chip and runtime, or (None, reasons it cannot be chosen)."""
    name = model.get("name")
    if not chip:
        return None, ["Could not tell which chip this board has. Pass it: --board rk3588 (or rk3588s, rk3576)."]
    target = target_of(chip)
    builds = model.get("builds") or []
    if not builds:
        return None, ["%s is on npuzoo's list, but nothing is published for it yet." % name]
    on_chip = [b for b in builds if target_of(b.get("chip")) == target]
    if not on_chip:
        have = ", ".join(sorted({b.get("chip", "?").upper() for b in builds}))
        return None, ["No %s build of %s yet; there are builds for %s." % (chip.upper(), name, have)]

    rt = ver(runtime) if runtime else None
    since = model.get("rkllm_since")
    if rt and ver(since) and rt < ver(since):
        return None, ["%s needs RKLLM runtime %s or newer (that release added the model family); "
                      "this board has %s." % (name, since, runtime)]
    if rt is None:
        best = max(on_chip, key=_rank)
        return best, ["RKLLM runtime not found on this board, so the newest build is chosen. "
                      "It needs librkllmrt %s or newer: npuzoo doctor says how to install it." % best.get("toolkit")]

    fits = [b for b in on_chip if ver(b.get("toolkit")) and ver(b["toolkit"]) <= rt]
    if not fits:
        oldest = min((b.get("toolkit") for b in on_chip), key=lambda v: ver(v) or (99,))
        return None, ["Every %s build of %s was made with toolkit %s or newer, and this board's runtime is %s. "
                      "A runtime refuses files from a newer toolkit: upgrade librkllmrt." % (chip.upper(), name, oldest, runtime)]
    same = [b for b in fits if ver(b["toolkit"])[:2] == rt[:2]]
    best = max(same or fits, key=_rank)
    notes = []
    if not same:
        notes.append("No build was made with toolkit %d.%d; this one was made with %s. Rockchip does not say "
                     "whether newer runtimes load older files. If it fails with 'The model version is too old', "
                     "that is why." % (rt[0], rt[1], best.get("toolkit")))
    return best, notes


def source_urls(build, prefer=None):
    """[(site, url)] in the order to try them."""
    from .community import resolve_url
    order = list(SOURCE_ORDER)
    prefer = prefer or os.environ.get("NPUZOO_SOURCE")
    if prefer in order:
        order.remove(prefer)
        order.insert(0, prefer)
    out = []
    for site in order:
        where = (build.get("sources") or {}).get(site)
        if where:
            out.append((site, resolve_url(where["repo"], where["path"], source=site)))
    return out


# ---------------------------------------------------------------- commands

def _gb(n):
    return "?" if not n else "%.2f GB" % (n / 1e9)


def _where_we_are(board, runtime):
    if board and runtime:
        return board, runtime
    from .community import _target
    chip, rt = _target()
    return board or chip, runtime or rt


def _already_here(path, build):
    """True when the file is there with the manifest's size and SHA-256: pull again costs a hash, not a download."""
    want_bytes, want_sha = build.get("bytes"), (build.get("sha256") or "").lower()
    if not (want_bytes and want_sha and os.path.isfile(path) and os.path.getsize(path) == want_bytes):
        return False
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest() == want_sha


def cmd_pull(name, src=None, board=None, runtime=None, source=None, dest=None,
             dry_run=False, refresh=False, force=False, manifest=None, where=None):
    from .community import download
    from .inspect import inspect_file, PASS, INSPECT_ICON
    from .doctor import FAIL

    if manifest is None:
        try:
            manifest, where = load(src, refresh=refresh)
        except Exception as e:
            print("✗ Could not load the manifest (%s). Try again, or pass --index PATH." % e)
            return 2
    model = find_model(manifest, name)
    if model is None:
        print("✗ No model named '%s' in the manifest. See them all: npuzoo list" % name)
        print("  Or search files other people published:  npuzoo find %s" % name)
        return 1

    board, runtime = _where_we_are(board, runtime)
    print("npuzoo pull %s   for %s" % (model["name"], ", ".join(
        x for x in ((board or "unknown chip").upper(), "runtime " + runtime if runtime else "runtime not found") if x)))

    if not model.get("runs_with_npuzoo_run", True):
        print("! %s also needs a %s encoder (.rknn) next to the .rkllm, and npuzoo run does not drive that yet."
              % (model["name"], "vision" if model.get("task") in ("vision", "ocr") else "audio"))
        if not force:
            print("  The .rkllm alone is only half of it. Download it anyway: add --force")
            return 1

    build, notes = select(model, board, runtime)
    if build is None:
        for r in notes:
            print("✗ " + r)
        short = (model.get("upstream") or model["name"]).split("/")[-1]
        print("  Files other people published, checked against this board:  npuzoo find %s" % short)
        return 1
    for n in notes:
        print("! " + n)

    print("→ %s  (%s %s, toolkit %s, %s)" % (build["file"], build["chip"].upper(), build["dtype"],
                                             build["toolkit"], _gb(build.get("bytes"))))
    if build.get("origin") == "community" and build.get("verified"):
        print("  Published by %s; npuzoo links to it and ran it on %s." % (build.get("author"), build.get("verified_on")))
    elif build.get("origin") == "community":
        print("  Published by %s; npuzoo links to it and has not tested it yet." % build.get("author"))
    elif not build.get("verified"):
        print("  Converted by npuzoo; not yet run on a board.")
    else:
        print("  Converted by npuzoo; run on %s." % build.get("verified_on"))
    if model.get("license"):
        print("  License: %s (you are bound by it)" % model["license"])

    urls = source_urls(build, source)
    if not urls:
        print("✗ The manifest has no download location for this build.")
        return 1
    if dry_run:
        for site, url in urls:
            print("  %s: %s" % (site, url))
        return 0

    dest = dest or os.path.join(HOME, "models", model["name"])
    os.makedirs(dest, exist_ok=True)
    out = os.path.join(dest, build["file"])
    ok, msg = False, "no source tried"
    if _already_here(out, build):
        ok, msg, urls = True, "Already downloaded; size and SHA-256 match the manifest.", []
    for site, url in urls:
        print("↓ %s" % url)
        try:
            ok, msg = download(url, out, build.get("bytes"), build.get("sha256"))
        except Exception as e:
            ok, msg = False, "Download failed: %s" % e
        if ok:
            break
        print("✗ " + msg)
    if not ok:
        print("  If huggingface.co is slow or blocked here:  HF_ENDPOINT=https://hf-mirror.com npuzoo pull %s" % name)
        return 1
    print("✓ " + msg)

    findings = inspect_file(out, board=board, runtime=runtime)
    for f in findings:
        if f["status"] != PASS:
            print("  %s %-14s %s" % (INSPECT_ICON[f["status"]], f["check"], f["detail"]))
    if any(f["status"] == FAIL for f in findings):
        return 1
    print("\nSaved to %s" % out)
    print("Chat with it:   npuzoo run %s" % out)
    print("Measure it:     npuzoo bench %s" % out)
    return 0


def cmd_list(src=None, board=None, runtime=None, refresh=False, as_json=False, manifest=None, where=None):
    if manifest is None:
        try:
            manifest, where = load(src, refresh=refresh)
        except Exception as e:
            print("✗ Could not load the manifest (%s)." % e)
            return 2
    board, runtime = _where_we_are(board, runtime)
    rows = []
    for m in manifest.get("models", []):
        b, why = select(m, board, runtime) if board else (None, [])
        rows.append({"name": m["name"], "task": m.get("task"), "license": m.get("license"),
                     "chips": sorted({x["chip"] for x in m.get("builds") or []}),
                     "status": m.get("status"), "pick": b, "why": why})
    if as_json:
        print(json.dumps({"board": board, "runtime": runtime, "manifest": where, "models": rows},
                         ensure_ascii=False, indent=2))
        return 0
    print("npuzoo list   %s" % (("for %s%s" % (board.upper(), ", runtime " + runtime if runtime else ""))
                                if board else "(not on a board: add --board rk3588 --runtime 1.3.1)"))
    print("%-18s %-10s %-12s %s" % ("NAME", "TASK", "LICENSE", "FOR THIS BOARD" if board else "BUILDS FOR"))
    for r in rows:
        if board:
            p = r["pick"]
            fit = ("%s toolkit %s, %s%s" % (p["dtype"], p["toolkit"], _gb(p.get("bytes")),
                                           ", tested on a board" if p.get("verified") else ", untested")) if p else "—"
        else:
            fit = ", ".join(c.upper() for c in r["chips"]) or "nothing published yet"
        print("%-18s %-10s %-12s %s" % (r["name"], r["task"] or "", (r["license"] or "?")[:12], fit))
    print("\nGet one:  npuzoo pull NAME      Files other people published:  npuzoo find NAME")
    return 0
