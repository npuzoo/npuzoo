"""Is it really running on the NPU? The driver's own load counter, sampled while a model runs.

Rockchip's rknpu driver reports the load of each NPU core in debugfs:

    $ sudo cat /sys/kernel/debug/rknpu/load
    NPU load:  Core0: 37%, Core1: 35%, Core2: 36%,

(chips with one core print a single percentage). debugfs is root-only on most
images, and the file is absent when the vendor rknpu driver is not the one
loaded; in both cases the result says so instead of guessing.

Next to it, how busy the CPU was over the same time (/proc/stat). A run that
keeps the CPU busy while the NPU stays near idle did not run where the user
thinks it did: the model, or an operator in it, fell back to the CPU. That is
the "it runs, but not on the NPU" case people only find out about when the
frame rate or token rate is a tenth of what it should be.
"""
import os
import re
import threading

LOAD_PATH = "/sys/kernel/debug/rknpu/load"
_CORE = re.compile(r"Core(\d+):\s*(\d+)\s*%")
_SINGLE = re.compile(r"load:\s*(\d+)\s*%")

IDLE_PCT = 5            # below this for a whole run, the NPU did not do the work
MIN_SAMPLES = 3         # too short a run to judge


def load_path():
    return os.environ.get("NPUZOO_NPU_LOAD") or LOAD_PATH


def parse_load(text):
    """Per-core load in percent, in core order, or None if the text is not the driver's format."""
    cores = sorted((int(c), int(v)) for c, v in _CORE.findall(text or ""))
    if cores:
        return [v for _, v in cores]
    m = _SINGLE.search(text or "")
    return [int(m.group(1))] if m else None


def read_load(path=None, opener=open):
    """(per-core list, None), or (None, why it could not be read)."""
    path = path or load_path()
    try:
        with opener(path) as f:
            cores = parse_load(f.read())
    except PermissionError:
        return None, "the NPU load counter is root-only; run as root to record it: sudo $(which npuzoo) ..."
    except FileNotFoundError:
        return None, ("%s does not exist: debugfs is not mounted, or the vendor rknpu driver is not the one "
                      "loaded" % path)
    except OSError as e:
        return None, "cannot read %s: %s" % (path, e.strerror or e)
    if cores is None:
        return None, "%s is not in the format this version of npuzoo knows" % path
    return cores, None


def cpu_times(path="/proc/stat"):
    """(busy, total) jiffies over all CPUs, or None."""
    try:
        with open(path) as f:
            parts = f.readline().split()
        vals = [int(x) for x in parts[1:9]]           # user nice system idle iowait irq softirq steal
    except (OSError, ValueError, IndexError):
        return None
    if len(vals) < 5:
        return None
    total = sum(vals)
    return total - vals[3] - vals[4], total


def summarise(samples, cpu0=None, cpu1=None, error=None, path=None):
    out = {"source": path or load_path(), "samples": len(samples)}
    if samples:
        width = min(len(s) for s in samples)
        per_core = [round(sum(s[i] for s in samples) / len(samples), 1) for i in range(width)]
        out["npu_mean"] = round(sum(per_core) / len(per_core), 1)
        out["npu_max"] = max(max(s[:width]) for s in samples)
        out["per_core"] = per_core
    elif error:
        out["error"] = error
    if cpu0 and cpu1 and cpu1[1] > cpu0[1]:
        out["cpu_busy"] = round(100.0 * (cpu1[0] - cpu0[0]) / (cpu1[1] - cpu0[1]), 1)
    return out


def merge(summaries):
    """One summary for several runs of the same workload."""
    summaries = [s for s in summaries if s]
    if not summaries:
        return None
    with_load = [s for s in summaries if "npu_mean" in s]
    out = {"source": summaries[0].get("source"), "samples": sum(s.get("samples", 0) for s in summaries)}
    if with_load:
        out["npu_mean"] = round(sum(s["npu_mean"] for s in with_load) / len(with_load), 1)
        out["npu_max"] = max(s["npu_max"] for s in with_load)
    else:
        out["error"] = next((s["error"] for s in summaries if s.get("error")), "no samples")
    cpus = [s["cpu_busy"] for s in summaries if s.get("cpu_busy") is not None]
    if cpus:
        out["cpu_busy"] = round(sum(cpus) / len(cpus), 1)
    return out


def verdict(summary):
    """A sentence when the run plainly did not use the NPU, else None. Never guesses."""
    if not summary or "npu_max" not in summary or summary.get("samples", 0) < MIN_SAMPLES:
        return None
    if summary["npu_max"] >= IDLE_PCT:
        return None
    cpu = summary.get("cpu_busy")
    return ("The NPU stayed below %d%% for the whole run%s: the work did not run on the NPU. Check that the "
            "model was converted for this chip and that every operator is supported (the conversion log "
            "lists the ones that fall back to the CPU)."
            % (IDLE_PCT, " while the CPU was %.0f%% busy" % cpu if cpu is not None else ""))


def describe(summary):
    """Short text for a result line: 'NPU 37% (max 61%)', or why there is no number."""
    if not summary:
        return None
    if "npu_mean" in summary:
        text = "NPU %.0f%% (max %d%%)" % (summary["npu_mean"], summary["npu_max"])
        if summary.get("cpu_busy") is not None:
            text += " · CPU %.0f%%" % summary["cpu_busy"]
        return text
    return "NPU load not recorded (%s)" % summary.get("error", "no samples")


class Sampler(object):
    """Samples the NPU load counter in a thread while the body of a `with` runs.

        with Sampler() as s:
            session.generate(...)
        s.summary   ->  {"npu_mean": 37.0, "npu_max": 61, "per_core": [...], "cpu_busy": 22.5, ...}

    librkllmrt is called through ctypes, which releases the GIL for the call,
    so the sampler keeps running while the model generates.
    """

    def __init__(self, interval=0.1, path=None):
        self.interval, self.path = interval, path or load_path()
        self.summary, self._samples, self._error = None, [], None
        self._stop, self._thread, self._cpu0 = threading.Event(), None, None

    def _sample(self):
        cores, err = read_load(self.path)
        if cores is not None:
            self._samples.append(cores)
        return err

    def _loop(self):
        while not self._stop.wait(self.interval):
            self._sample()

    def __enter__(self):
        self._samples, self.summary = [], None
        _, self._error = read_load(self.path)           # readable at all? (this sample is not counted)
        self._cpu0 = cpu_times()
        if self._error is None:
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, name="npuzoo-npu-load", daemon=True)
            self._thread.start()
        return self

    def __exit__(self, *exc):
        if self._thread:
            self._stop.set()
            self._thread.join(timeout=2)
            self._thread = None
            self._sample()                               # the driver's counter covers the last moments too
        self.summary = summarise(self._samples, self._cpu0, cpu_times(), self._error, self.path)
        return False
