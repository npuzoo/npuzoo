#!/usr/bin/env python3
# npuzoo doctor — standalone, generated file. Do not edit.
# Source: https://github.com/npuzoo/npuzoo  (src/npuzoo/, tools/build_standalone.py)
# Apache-2.0
#
#   python3 npuzoo-doctor.py              # check this board
#   python3 npuzoo-doctor.py --json       # machine-readable
#   python3 npuzoo-doctor.py --explain f  # read an RKLLM/RKNN log instead
#   python3 npuzoo-doctor.py --pc         # check the x86 PC you convert models on
#   python3 npuzoo-doctor.py --inspect m.rkllm [--board rk3588] [--runtime 1.2.1]
#                                         # will this model file load here?
#
# Reads only /proc, /sys and the runtime .so files. Sends nothing anywhere.

import sys

# --------------------------------------------------------------------
# from src/npuzoo/known_issues.py
# --------------------------------------------------------------------
"""A knowledge base of real RKLLM / RKNPU failure signatures.

Every entry here was taken from a log someone actually posted publicly
(upstream issues, Hugging Face model cards, vendor docs) — not invented.
`docs/UPSTREAM.md` lists where each family of signatures came from.

Used by two things:
  * `npuzoo doctor`  — to phrase its fixes the same way
  * `npuzoo explain` — paste a log, get the diagnosis

Keep `match` patterns narrow. A false positive here sends someone down the
wrong road, which is worse than saying nothing.
"""
import re

REPO = "https://github.com/npuzoo/npuzoo"
DOC = REPO + "/blob/main/docs/fixes.md"

# severity
BLOCKER, PROBLEM, NOISE = "blocker", "problem", "noise"

ISSUES = [
    {
        "id": "driver-too-old",
        "severity": PROBLEM,
        "match": [r"rknpu driver version is too low",
                  r"please upgrade to 0\.9\.\d"],
        "title": "RKNPU kernel driver is older than the runtime wants",
        "why": (
            "The RKLLM runtime checks the kernel driver version at init. Older drivers "
            "(0.8.x, and 0.9.x below the runtime's minimum) either refuse large models or "
            "fail later during weight allocation. The warning is often the real cause of "
            "the error printed a few lines further down."
        ),
        "fix": [
            "Check what you have:  cat /sys/kernel/debug/rknpu/version   (needs root)",
            "Debian/Ubuntu images from Radxa:  sudo apt update && sudo apt install rknpu2-rk3588",
            "  (RK356x boards:  sudo apt install rknpu2-rk356x)",
            "Otherwise the driver ships with the kernel — update to the board vendor's",
            "  current image/kernel. Aim for 0.9.8; 0.9.6 is the practical floor.",
        ],
    },
    {
        "id": "npu-oom",
        "severity": BLOCKER,
        "match": [r"failed to allocate handle.*errno:\s*12",
                  r"can ?not create weight memory for domain",
                  r"failed to malloc npu memory"],
        "title": "Out of memory allocating NPU weights",
        "why": (
            "The model does not fit. On RK3588 the published dtype is w8a8, so a model "
            "needs roughly 1 GB of RAM per billion parameters, plus the KV cache, plus "
            "whatever else is running. A 3B VLM lands around 9-10 GB in practice, a 7B "
            "around 11-12 GB. An old driver makes this worse, so check the driver first "
            "if the 'driver version is too low' warning is also present."
        ),
        "fix": [
            "Smaller model, or a 16 GB board. 8 GB boards top out around 3B at w8a8.",
            "Lower max_context_len — the KV cache is a large part of the footprint.",
            "Free RAM first: stop the desktop session, check `free -h`.",
            "w4a16 would halve the weights, but Rockchip publishes it for RK3576 and",
            "  RV1126B only — not for RK3588. Do not assume it works on RK3588.",
        ],
    },
    {
        "id": "model-runtime-mismatch",
        "severity": BLOCKER,
        "match": [r"load model file error"],
        "title": "The .rkllm file and librkllmrt.so do not match",
        "why": (
            "A .rkllm file is produced by one rkllm-toolkit version and is only loadable "
            "by a matching runtime. Mixing them fails at load with no useful message. "
            "This is the single most common way a model that 'works for everyone else' "
            "fails on your board — and the reason every npuzoo package records the exact "
            "toolkit and runtime version it was built against."
        ),
        "fix": [
            "Read the versions off your own system:",
            "  strings /usr/lib/librkllmrt.so | grep -i 'rkllm-runtime version'",
            "The loader also prints both lines at init — compare:",
            "  'rkllm-runtime version: X'  vs  'rkllm-toolkit version: Y'",
            "Then either get the runtime that matches the model, or a model built for",
            "  the runtime you have. Do not mix.",
        ],
    },
    {
        "id": "unsupported-architecture",
        "severity": BLOCKER,
        "match": [r"Not support \w+For\w*CausalLM",
                  r"Not support \w+Model!"],
        "title": "rkllm-toolkit does not support this model architecture",
        "why": (
            "The toolkit converts a fixed list of architectures, read from config.json. "
            "Anything outside that list is rejected up front, however small the model is."
        ),
        "fix": [
            "Check the supported-model list for YOUR toolkit version, not the newest one.",
            "Newer toolkit releases add architectures — upgrading the toolkit is usually",
            "  the fix, but it then also needs a matching runtime on the board.",
        ],
    },
    {
        "id": "toolkit-too-old-for-model",
        "severity": BLOCKER,
        "match": [r"Not found the weight of model\.layers\.\d+\.",
                  r"WARNING: Not found the weight of"],
        "title": "Toolkit is too old for this model's weight layout",
        "why": (
            "The architecture name is recognised but the weight names are not, so the "
            "converter silently finds nothing to quantize. This is what a newer model "
            "family looks like on an older toolkit — the conversion 'succeeds' into "
            "something useless, or dies late."
        ),
        "fix": [
            "Upgrade rkllm-toolkit to the release that lists this model family, then",
            "  upgrade the runtime on the board to the same release.",
            "If no release supports it yet, it is not convertible yet. Nothing on the",
            "  board side will fix it.",
        ],
    },
    {
        "id": "rknn-model-runtime-mismatch",
        "severity": PROBLEM,
        "match": [r"RKNN Model version: [\d.]+ not match with rknn runtime version"],
        "title": "librknnrt.so is older than the .rknn file",
        "why": (
            "Same class of problem as the RKLLM one, on the RKNN side (vision and audio "
            "encoders). It often still runs, but accuracy and speed are not guaranteed "
            "and some ops fall back or misbehave."
        ),
        "fix": [
            "Replace librknnrt.so with the version matching the toolkit that exported",
            "  the .rknn, and keep them together from then on.",
            "Check what you have:  strings /usr/lib/librknnrt.so | grep librknnrt",
        ],
    },
    {
        "id": "missing-libomp",
        "severity": BLOCKER,
        "match": [r"libomp\.so[\w.]*: cannot open shared object file",
                  r"error while loading shared libraries: libomp"],
        "title": "libomp.so is missing next to librkllmrt.so",
        "why": (
            "The RKLLM runtime links against OpenMP. Some board images do not ship it, "
            "and upstream's own notes call this out as a known gotcha."
        ),
        "fix": [
            "sudo apt install libomp-dev        # on most Debian/Ubuntu board images",
            "or copy libomp.so from the aarch64 cross-toolchain into the same directory",
            "  as librkllmrt.so, then: sudo ldconfig",
        ],
    },
    {
        "id": "matmul-run-failed",
        "severity": BLOCKER,
        "match": [r"matmul\(w8a8\) run failed", r"matmul\(\w+\) run failed"],
        "title": "NPU matmul failed at runtime",
        "why": (
            "Usually downstream of something else: an old kernel driver, or a model built "
            "by a toolkit the runtime does not match. Look at the lines above this one — "
            "they normally carry the real cause."
        ),
        "fix": [
            "Check the driver version warning and the toolkit/runtime pair first.",
            "If both are clean, this is worth reporting upstream with the full log.",
        ],
    },
    {
        "id": "no-npu-node",
        "severity": BLOCKER,
        "match": [r"/dev/rknpu.*No such file",
                  r"/sys/kernel/debug/rknpu.*No such file",
                  r"rknpu.*not found"],
        "title": "No NPU device — the driver is not loaded",
        "why": (
            "The rknpu driver is a vendor kernel driver. Mainline and many 'edge'/'current' "
            "community kernels build without it, so the hardware is there and completely "
            "unreachable. Nothing in userspace fixes this."
        ),
        "fix": [
            "lsmod | grep rknpu        # loaded?",
            "sudo dmesg | grep -i npu  # did it probe and fail, or never appear?",
            "If it never appears: boot a vendor-kernel image (6.1.y on RK3588) instead",
            "  of a mainline/edge one.",
        ],
    },
    {
        "id": "debugfs-permission",
        "severity": NOISE,
        "match": [r"/sys/kernel/debug.*Permission denied"],
        "title": "debugfs needs root",
        "why": "The driver version lives in debugfs, which is root-only on most images.",
        "fix": ["sudo cat /sys/kernel/debug/rknpu/version",
                "or re-run the whole command with sudo."],
    },
    {
        "id": "runtime-older-than-toolkit",
        "severity": BLOCKER,
        "match": [r"rkllm-runtime version is lower than the rkllm-toolkit version"],
        "title": "Runtime is older than the toolkit that built this model",
        "why": (
            "The precise form of the pairing problem, and the runtime tells you so outright: "
            "the model was converted by a newer rkllm-toolkit than the librkllmrt.so on this "
            "board. The message names the minimum runtime version you need."
        ),
        "fix": [
            "Read the version it asks for from the message itself, then install that runtime.",
            "Check what you have:  strings /usr/lib/librkllmrt.so | grep 'RKLLM SDK'",
            "Upgrading the runtime is normally easier than re-converting the model.",
        ],
    },
    {
        "id": "model-too-old",
        "severity": PROBLEM,
        "match": [r"model version is too old, please use the latest toolkit"],
        "title": "The .rkllm file predates this runtime",
        "why": (
            "The other direction: the runtime is newer than the file. Older model formats are "
            "dropped over time, so a .rkllm someone published a year ago may simply no longer "
            "load. Most community model repos never state which toolkit built their files."
        ),
        "fix": [
            "Re-convert from the original weights with a toolkit matching your runtime.",
            "Or install the older runtime the file was built for, if you can identify it.",
        ],
    },
    {
        "id": "wrong-target-platform",
        "severity": BLOCKER,
        "match": [r"model's target_platform does not match the real platform"],
        "title": "This model was built for a different chip",
        "why": (
            "A .rkllm records its target chip. An RK3576 package will not run on RK3588 and "
            "vice versa — the NPU layouts differ. Model repos frequently fail to say which "
            "chip a file targets, so this is easy to hit by downloading the wrong one."
        ),
        "fix": [
            "Check your chip:  npuzoo doctor",
            "Then get the package built for it. npuzoo checks this before downloading.",
        ],
    },
    {
        "id": "unsupported-rope",
        "severity": BLOCKER,
        "match": [r"unsupported rope type was detected"],
        "title": "Runtime too old for this model's positional encoding",
        "why": (
            "The model uses a RoPE variant this runtime does not implement. It is a capability "
            "gap, not a configuration mistake — newer model families keep introducing these."
        ),
        "fix": ["Upgrade librkllmrt.so to the release that supports this model family.",
                "If the newest runtime still refuses it, the model is not convertible yet."],
    },
    {
        "id": "kv-cache-alloc-failed",
        "severity": BLOCKER,
        "match": [r"Failed to allocate buffer for kv cache",
                  r"Failed to allocate compute buffers"],
        "title": "Out of memory for the KV cache, not the weights",
        "why": (
            "The weights loaded; the context did not. The KV cache grows with max_context_len, "
            "and it is allocated separately — which is why a model that 'fits' still dies when "
            "you raise the context."
        ),
        "fix": [
            "Lower max_context_len. Halving it roughly halves the cache.",
            "Check free RAM at the moment of failure:  free -h",
            "This is the first thing to try before concluding the model is too big.",
        ],
    },
    {
        "id": "context-too-small",
        "severity": PROBLEM,
        "match": [r"Max_context\[\d+\] must be less than the model's max_context_limit",
                  r"The length of prompt is greater than max context",
                  r"The context is not enough! history_s"],
        "title": "Context length misconfigured or exceeded",
        "why": (
            "max_context_limit is baked in at conversion time; you cannot raise it at runtime "
            "past that ceiling. Conversions before runtime 1.2.0 were commonly capped at 4096, "
            "so an old package cannot be given a long context no matter what you pass."
        ),
        "fix": [
            "The ceiling is printed at init as max_context_limit — you cannot exceed it.",
            "To go higher, re-convert with a larger limit (1.2.0 and later support up to 16K).",
            "If the prompt itself is too long, trim it or raise max_context within the ceiling.",
        ],
    },
    {
        "id": "invalid-model-file",
        "severity": BLOCKER,
        "match": [r"Invalid magic number, got",
                  r"magic does not match the current model",
                  r"Invalid rkllm model!"],
        "title": "Not a valid .rkllm file",
        "why": (
            "Usually a truncated or partial download, a Git LFS pointer committed instead of "
            "the real file, or an HTML error page saved under a .rkllm name."
        ),
        "fix": [
            "Check the size and the first bytes:  ls -l model.rkllm && head -c 64 model.rkllm | xxd",
            "A few hundred bytes of text means you downloaded a pointer or an error page.",
            "Re-download and verify the checksum. npuzoo pull verifies sha256 for you.",
        ],
    },
    {
        "id": "unsupported-architecture-runtime",
        "severity": BLOCKER,
        "match": [r"model architecture \S+ is not supported by rkllm",
                  r"Unsupported model architecture"],
        "title": "Runtime does not support this architecture",
        "why": "The runtime, not the converter, is refusing it. Pair with a toolkit/runtime that lists it.",
        "fix": ["Upgrade both toolkit and runtime to a release that names this model family."],
    },
    {
        "id": "armhf-2gb-limit",
        "severity": BLOCKER,
        "match": [r"32-bit systems only support models with weights smaller than 2GB"],
        "title": "You are running a 32-bit userland",
        "why": (
            "The board is 64-bit but the OS image is armhf, which caps model weights at 2 GB. "
            "Easy to miss, because everything else works."
        ),
        "fix": ["Confirm:  uname -m   (expect aarch64, not armv7l)",
                "Reflash a 64-bit (arm64/aarch64) image. There is no workaround in userland."],
    },
    {
        "id": "cpu-affinity-misconfigured",
        "severity": PROBLEM,
        "match": [r"number of enabled CPUs must be greater than or equal to the number of NPU cores",
                  r"Expected The number of enabled CPUs between"],
        "title": "CPU core mask does not fit the NPU core count",
        "why": (
            "RK3588 drives its 3 NPU cores from CPU threads, so the enabled-CPU mask has to be "
            "at least as large as the NPU core count."
        ),
        "fix": ["Leave the CPU mask at its default unless you have measured a reason to change it.",
                "If you must set it, enable at least as many CPUs as NPU cores in use."],
    },
    {
        "id": "missing-eos-token",
        "severity": PROBLEM,
        "match": [r"Cannot find tokenizer eos token id in model file"],
        "title": "No EOS token — generation will not stop cleanly",
        "why": (
            "Without an end-of-sequence id the model runs until it hits the context limit, which "
            "looks like rambling or repetition rather than an error. A conversion-time problem, "
            "surfacing at runtime."
        ),
        "fix": [
            "Re-convert with a toolkit that reads this tokenizer correctly (1.3.0 added support",
            "  for multiple EOS token ids).",
            "As a stopgap, set a stop string in your client.",
        ],
    },
    {
        "id": "init-failed",
        "severity": PROBLEM,
        "generic": True,          # suppressed when a specific blocker also matched
        "match": [r"rkllm_init failed", r"rkllm init failed"],
        "title": "rkllm_init failed — cause is further up the log",
        "why": (
            "This line is the symptom, never the cause. The runtime prints the real "
            "reason one to three lines above it: a driver warning, an allocation failure, "
            "or a model-load error."
        ),
        "fix": [
            "Re-run with more logging:  export RKLLM_LOG_LEVEL=1",
            "Then send the whole log through `npuzoo explain` again, including the lines",
            "  printed before this one.",
        ],
    },
    {
        # Seen in npuzoo's own conversion matrix (public GitHub Actions logs,
        # Nov 2026): rkllm-toolkit 1.2.3 on Python 3.10 with current setuptools.
        "id": "toolkit-no-pkg-resources",
        "severity": BLOCKER,
        "match": [r"No module named 'pkg_resources'"],
        "title": "rkllm-toolkit cannot start: this setuptools no longer has pkg_resources",
        "why": (
            "The toolkit imports pkg_resources when RKLLM() is created, before any model is "
            "loaded. Recent setuptools releases removed it, so a fresh install of the toolkit "
            "fails at the first line of a conversion script even though `import rkllm` works."
        ),
        "fix": [
            "In the environment where rkllm-toolkit is installed:",
            '  pip install "setuptools<80"',
        ],
    },
    {
        # Same source: rkllm-toolkit 1.1.4, which pins datasets 2.14.6.
        "id": "toolkit-pyarrow-too-new",
        "severity": BLOCKER,
        "match": [r"module 'pyarrow' has no attribute 'PyExtensionType'"],
        "title": "rkllm-toolkit cannot import: pyarrow is too new for its datasets version",
        "why": (
            "rkllm-toolkit 1.1.x pins datasets 2.14.6 but leaves pyarrow unpinned. That "
            "datasets release subclasses pyarrow.PyExtensionType, which current pyarrow has "
            "removed, so `from rkllm.api import RKLLM` fails on a fresh install today."
        ),
        "fix": [
            "In the environment where rkllm-toolkit is installed:",
            '  pip install "pyarrow<15"',
            "Or move to toolkit 1.2.x or newer — and a runtime of the same version on the board.",
        ],
    },
    {
        "id": "rknn-dynamic-shape-warning",
        "severity": NOISE,
        "match": [r"query RKNN_QUERY_INPUT_DYNAMIC_RANGE error",
                  r"Query dynamic range failed"],
        "title": "Harmless: static-shape RKNN model",
        "why": "The caller asked a dynamic-shape question of a static-shape model. Ignore it.",
        "fix": ["Nothing to do."],
    },
]


SUCCESS_MARKERS = [
    r"RKLLM initialized successfully",
    r"Model init time \(ms\)",
    r"rkllm_init.*success",
]


def looks_healthy(text):
    """True when the log shows a successful init and no blocker matched."""
    if any(re.search(p, text, re.IGNORECASE) for p in SUCCESS_MARKERS):
        return not any(h["severity"] == BLOCKER for h in scan(text))
    return False


def scan(text):
    """Return the issues whose signatures appear in `text`, most severe first.

    A `generic` entry (one that only says 'something failed') is dropped when a
    specific blocker already explains the same failure.
    """
    hits = []
    for issue in ISSUES:
        for pat in issue["match"]:
            m = re.search(pat, text, re.IGNORECASE)
            if m:
                hits.append({**issue, "evidence": m.group(0)[:160]})
                break
    specific = any(h["severity"] == BLOCKER and not h.get("generic") for h in hits)
    if specific:
        hits = [h for h in hits if not h.get("generic")]
    order = {BLOCKER: 0, PROBLEM: 1, NOISE: 2}
    hits.sort(key=lambda h: order[h["severity"]])
    return hits


def by_id(issue_id):
    for issue in ISSUES:
        if issue["id"] == issue_id:
            return issue
    return None

# --------------------------------------------------------------------
# from src/npuzoo/fingerprint.py
# --------------------------------------------------------------------
"""Infer which RKLLM runtime produced a log, from the messages in it.

Most logs people paste do not contain a version line — the banner scrolled off,
or they pasted only the error. But the runtime's message catalogue grew a lot
between releases (17 log strings in 1.1.0, 210 in 1.3.1), so the *presence* of a
message pins a lower bound on the version.

data/runtime_fingerprints.json was produced by extracting the literal strings
from the official librkllmrt.so at every release tag from 1.1.0 to 1.3.1 and
recording which release each message first appears in. See
tools/build_fingerprints.py.

This gives a lower bound, never an exact version: a 1.3.1 runtime can still emit
a message introduced in 1.2.0. Phrase it that way to the user.
"""
import json
import os

_DATA = os.path.join(os.path.dirname(__file__), "data", "runtime_fingerprints.json")

_cache = None

# The standalone build inlines the table here, because a single file has no
# package data directory to read from. tools/build_standalone.py fills it in.
EMBEDDED = None


def _load():
    global _cache
    if _cache is None:
        if EMBEDDED:
            _cache = (EMBEDDED["versions"], EMBEDDED["stems"])
            return _cache
        try:
            with open(_DATA) as f:
                d = json.load(f)
            _cache = (d["versions"], d["stems"])
        except Exception:
            _cache = ([], [])
    return _cache


def infer_runtime(text):
    """Return (min_version, [evidence]) or (None, []).

    min_version is the newest 'introduced in' among the messages we recognise,
    i.e. the runtime must be at least this new.
    """
    versions, stems = _load()
    if not versions:
        return None, []
    order = {v: i for i, v in enumerate(versions)}
    best, evidence = None, []
    for stem, ver in stems:
        if stem in text:
            evidence.append((stem, ver))
            if best is None or order[ver] > order[best]:
                best = ver
    if best is None:
        return None, []
    # only the messages that actually justify the bound are worth showing
    evidence = [e for e in evidence if e[1] == best]
    return best, evidence


def is_newest(version):
    versions, _ = _load()
    return bool(versions) and version == versions[-1]


EMBEDDED = json.loads('{"versions":["1.1.0","1.1.1","1.1.2","1.1.3","1.1.4","1.2.0","1.2.1b1","1.2.1","1.2.2","1.2.3","1.3.0","1.3.1"],"stems":[["Expected The number of enabled CPUs between 1 and 4 for","1.2.0"],["Expected The number of enabled CPUs between 1 and 8 for","1.2.0"],["Mismatch between enabled CPUs mask and expected count. Please check the configuration.","1.2.0"],["RKLLMExtendParam pointer is NULL","1.2.0"],["The n_keep must be less than the max_context_len","1.2.0"],["The number of enabled CPUs must be greater than or equal to the number of NPU cores.","1.2.0"],["The rkllm-runtime version is lower than the rkllm-toolkit version. Please update rkllm-runtime to","1.2.0"],["Warning: Your rknpu driver version is too low, please upgrade to","1.2.0"],["set quant params failed(w8a8)","1.2.0"],["set quant params failed[w4a8]","1.2.0"],["32-bit systems only support models with weights smaller than 2GB","1.2.1b1"],["An unsupported rope type was detected, please try upgrading the rkllm-runtime version.","1.2.1b1"],["Calling rkllm_set_chat_template will disable the internal automatic chat template parsing, including enable_thinking. Make sure your custom prompt is complete and valid.","1.2.1"],["Chat template auto-parsing failed: please configure it via rkllm_set_chat_template.","1.2.1"],["Failed to parse chat_template: invalid format detected.","1.2.1"],["Failed to set function tools, possibly because the chat_template is empty.","1.2.1"],["Failed to set function tools: invalid format detected. if you\'re providing multiple json objects, please use the following format: R\\"([{},{}])\\", do not include extra newlines, trailing commas, or any characters outside the JSON array.","1.2.1"],["Getting the last hidden layer is not supported for multiple batches.","1.2.1"],["Getting the logits is not supported for multiple batches.","1.2.1"],["Invalid parameter: use_cross_attn is set to 1, but cross attention parameters are not properly configured.","1.2.1"],["Multi-turn conversation mode does not support multi-batch inference.","1.2.1"],["RKLLMCrossAttnParam is empty!","1.2.1"],["The cross attention feature is only supported for custom-converted models.","1.2.1"],["The encoder_k_cache of encoder_params is empty!","1.2.1"],["The encoder_mask of encoder_params is empty!","1.2.1"],["The encoder_pos of encoder_params is empty!","1.2.1"],["The encoder_v_cache of encoder_params is empty!","1.2.1"],["The input data for all batch is empty.","1.2.1"],["The input_type of rkllm_input is not set.","1.2.1"],["The n_batch must be between 1 and 100, but got","1.2.1"],["The num_tokens of encoder_params must be between 1 and","1.2.1"],["The tool_response_str cannot be empty.","1.2.1"],["To enable cross-attention, set param.extend_param.use_cross_attn = 1.","1.2.1"],["Failed to allocate buffer for kv cache","1.2.2"],["Failed to allocate compute buffers","1.2.2"],["Failed to apply lora adapter","1.2.2"],["Lora adapter path does not exist!","1.2.2"],["Please provide a valid JSON format string. example: [{\\"temperature\\": 26.1}], do not include extra newlines, trailing commas, or any characters outside the JSON array.","1.2.2"],["The n_tokens of embed_input must be between 1 and","1.2.3"],["Cannot find tokenizer eos token id in model file","1.3.0"],["External embed callback failed, expected num_tokens:","1.3.0"],["Failed to initialize context","1.3.0"],["Failed to load prompt cache from","1.3.0"],["Failed to read key-value pairs","1.3.0"],["Failed to read the tensor data","1.3.0"],["Failed to tokenize multimodal_input.image.image_content.","1.3.0"],["Failed to tokenize multimodal_input.video.video_content.","1.3.0"],["For image input, patch_h * patch_w should be equal to n_image_tokens, but got patch_h[","1.3.0"],["For multimodal_input with <image>, image_start/image_end/image_content must be set in multimodal_input.image","1.3.0"],["For multimodal_input with <video>, video_start/video_end/video_content must be set in multimodal_input.video","1.3.0"],["For video input, patch_h * patch_w should be equal to n_frame_tokens, but got patch_h[","1.3.0"],["Malloc input_embed_data mem error","1.3.0"],["Model has no embedding layer and no embed callback provided.","1.3.0"],["Multi-batch does not support save_prompt_cache.","1.3.0"],["Start_pos and end_pos are only valid when keep_history == 0 and the generation has been paused by returning 1 in the callback!","1.3.0"],["The context is not enough! history_s:","1.3.0"],["The image_embed of multimodal_input.image is empty","1.3.0"],["The length of prompt is greater than max context (prompt:","1.3.0"],["The magic does not match the current model[","1.3.0"],["The model version is too old, please use the latest toolkit to reconvert the model","1.3.0"],["The model\'s target_platform does not match the real platform","1.3.0"],["The n_frame_per_video of multimodal_input.video must be between 1 and","1.3.0"],["The n_frame_tokens of multimodal_input.video must be between 1 and","1.3.0"],["The n_image of multimodal_input.image must be between 1 and","1.3.0"],["The n_image_tokens of multimodal_input.image must be between 1 and","1.3.0"],["The n_video of multimodal_input.video must be between 1 and","1.3.0"],["The number of <image> tags (","1.3.0"],["The number of <video> tags (","1.3.0"],["The number of multimodal tokens must be less than","1.3.0"],["The video_embed of multimodal_input.video is empty","1.3.0"],["Token input requires internal embedding table or external embed callback","1.3.0"],["Tokenizer is unavailable (no internal tokenizer and no external tokenizer callback)","1.3.0"],["Tokenizer is unavailable: model has no internal tokenizer and no external tokenizer_callback provided.","1.3.0"],["Too many missing tensors, stopped after","1.3.0"],["Unsupported model architecture:","1.3.0"],["Wrong number of tensors, expected","1.3.0"],["Corrupted embed payload in prompt cache: len overflow","1.3.1"],["Failed to save prompt cache to \'","1.3.1"],["Failed to set CPU affinity! err=","1.3.1"],["Failed to tokenize multimodal_input.audio.audio_content.","1.3.1"],["For multimodal_input with <audio>, audio_start/audio_end/audio_content must be set in multimodal_input.audio","1.3.1"],["KV cache reuse failed: require full prefix match and cache_tokens < input_tokens. got cache=","1.3.1"],["Multimodal input must contain at least one <image>, <video> or <audio> tag.","1.3.1"],["The audio_embed of multimodal_input.audio is empty","1.3.1"],["The n_audio of multimodal_input.audio must be between 1 and","1.3.1"],["The n_audio_tokens of multimodal_input.audio must be between 1 and","1.3.1"],["The number of <audio> tags (","1.3.1"],["embed slot is too large to save into prompt cache","1.3.1"],["pthread_setaffinity_np() failed:","1.3.1"]]}')
_cache = None

# --------------------------------------------------------------------
# from src/npuzoo/doctor.py
# --------------------------------------------------------------------
"""npuzoo doctor — board / kernel / NPU driver / runtime health checks.

Design rules:
- Never crash on a missing file: every probe returns None gracefully.
- Every FAIL/WARN carries a `fix`: one copy-pasteable step or doc link.
- `--json` output is stable: scripts and the future web UI consume it.
- Say only what we have actually seen. Facts behind these checks are
  recorded, with sources, in docs/UPSTREAM.md.
"""
import glob
import json
import os
import platform
import re
import subprocess


OK, WARN, FAIL, INFO = "OK", "WARN", "FAIL", "INFO"


# What Rockchip's own RKLLM release actually supports, and in which weight
# formats it publishes numbers. w4a16 is published for RK3576 and RV1126B
# only — assuming it works on RK3588 is a common and expensive mistake.
RK_CHIPS = {
    "rk3588":  {"rkllm": True,  "dtypes": ["w8a8"]},
    "rk3588s": {"rkllm": True,  "dtypes": ["w8a8"]},
    "rk3576":  {"rkllm": True,  "dtypes": ["w8a8", "w4a16", "w4a16_g128"]},
    "rk3562":  {"rkllm": True,  "dtypes": ["w8a8"]},
    "rv1126b": {"rkllm": True,  "dtypes": ["w8a8", "w4a16", "w4a16_g128"]},
    "rk3566":  {"rkllm": False, "dtypes": []},
    "rk3568":  {"rkllm": False, "dtypes": []},
}

# Kernel driver versions. The runtime warns below its own minimum; 0.9.6 is
# the practical floor people report working, 0.9.8 is what current images ship.
MIN_RKNPU_DRIVER = (0, 9, 6)
GOOD_RKNPU_DRIVER = (0, 9, 8)

DEBUGFS_VERSION = "/sys/kernel/debug/rknpu/version"


def _read(path):
    """Return file contents, or a ('error', kind) marker we can act on."""
    try:
        with open(path, "rb") as f:
            return f.read().decode(errors="replace").strip().strip("\x00")
    except PermissionError:
        return "__EACCES__"
    except OSError:
        return None


def _run(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=10).stdout.strip()
    except Exception:
        return None


def _lib_version(path, patterns):
    """Scan a shared library's strings for an embedded version."""
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        return None
    for pat in patterns:
        m = re.search(pat, data)
        if m:
            return m.group(1).decode()
    return None


def _find_lib(names):
    dirs = [
        "/usr/lib", "/usr/local/lib", "/usr/lib/aarch64-linux-gnu",
        "/oem/usr/lib", "/vendor/lib64", os.path.expanduser("~/.local/lib"),
    ]
    for d in dirs:
        for n in names:
            p = os.path.join(d, n)
            if os.path.exists(p):
                return p
    out = _run(["ldconfig", "-p"])
    if out:
        for line in out.splitlines():
            for n in names:
                if n in line and "=>" in line:
                    return line.split("=>")[-1].strip()
    return None


def _ver_tuple(s):
    m = re.search(r"(\d+)\.(\d+)\.?(\d+)?", s or "")
    return tuple(int(x or 0) for x in m.groups()) if m else None


def _fits(mem_gb):
    """Largest model size that realistically loads at w8a8, given total RAM.

    Rockchip's published memory column is weights only, measured at a 128-token
    sequence. Real sessions add the KV cache and the rest of the system, and the
    reported footprints bear that out: a 7B audio VLM lands near 11.6 GB, a 3B
    vision VLM near 9.7 GB. Hence the headroom below — deliberately pessimistic,
    because a number that is too generous sends people into an allocation
    failure. Recalibrated as real boards report in.
    """
    if mem_gb is None:
        return None
    usable = mem_gb - 2.0          # OS, page cache, your shell
    if usable < 1.4:
        return "under 1B"
    return "about %.0fB" % max(1, usable / 1.45)


def compatible_list(raw):
    """The device tree 'compatible' property: NUL-separated, most specific first."""
    return [c.strip().lower() for c in (raw or "").split("\x00") if c.strip()]


def detect_chip(compatible=None, board=None):
    """SoC of this board, from the device tree.

    'radxa,rock-5b-plus\0rockchip,rk3588' -> 'rk3588'. The 'rockchip,<soc>'
    entry decides; failing that, a chip name anywhere in the list or the board
    model, longest name first so RK3588S is not read as RK3588. Shared by
    doctor, pull, find and run, so they all agree on what board this is.
    """
    entries = compatible_list(compatible) if isinstance(compatible, (str, type(None))) else list(compatible)
    for c in entries:
        vendor, _, name = c.partition(",")
        if vendor == "rockchip" and name in RK_CHIPS:
            return name
    hay = " ".join(entries + [(board or "").lower()])
    for name in sorted(RK_CHIPS, key=len, reverse=True):
        if name in hay:
            return name
    return None


def collect(demo=False):
    if demo:
        return {
            "board": "Orange Pi 5 Plus", "chip": "rk3588", "compatible": ["xunlong,orangepi-5-plus", "rockchip,rk3588"],
            "os": "Armbian 24.11 (noble)",
            "kernel": "6.1.75-vendor-rk35xx", "mem_gb": 15.6,
            "npu_node": True, "npu_driver": "0.9.6", "npu_driver_error": None,
            "rknnrt": {"path": "/usr/lib/librknnrt.so", "version": "2.3.0"},
            "rkllmrt": {"path": None, "version": None},
            "cpu_governor": "ondemand", "npu_governor": "dmc_ondemand",
        }
    info = {}
    model = _read("/proc/device-tree/model") or _read("/sys/firmware/devicetree/base/model")
    info["board"] = model if model != "__EACCES__" else None
    compat = _read("/proc/device-tree/compatible") or _read("/sys/firmware/devicetree/base/compatible")
    compat = compat if compat != "__EACCES__" else None
    info["compatible"] = compatible_list(compat)
    info["chip"] = detect_chip(compat, info["board"])

    osr = _read("/etc/os-release") or ""
    m = re.search(r'PRETTY_NAME="(.+?)"', osr)
    info["os"] = m.group(1) if m else platform.platform()
    info["kernel"] = platform.release()

    try:
        mem_kb = int(re.search(r"MemTotal:\s+(\d+)", _read("/proc/meminfo") or "0").group(1))
        info["mem_gb"] = round(mem_kb / 1048576, 1)
    except Exception:
        info["mem_gb"] = None

    info["npu_node"] = (os.path.exists("/dev/rknpu")
                        or os.path.isdir("/sys/kernel/debug/rknpu")
                        or os.path.exists("/sys/class/devfreq/fdab0000.npu")
                        or bool(glob.glob("/sys/class/devfreq/*npu*")))

    drv = _read(DEBUGFS_VERSION)          # "RKNPU driver: v0.9.8"
    if drv == "__EACCES__":
        info["npu_driver"], info["npu_driver_error"] = None, "permission"
    elif drv is None:
        info["npu_driver"], info["npu_driver_error"] = None, "missing"
    else:
        m = re.search(r"v?(\d+\.\d+\.?\d*)", drv)
        info["npu_driver"] = m.group(1) if m else None
        info["npu_driver_error"] = None if m else "unparsed"

    p = _find_lib(["librknnrt.so"])
    info["rknnrt"] = {"path": p,
                      "version": _lib_version(p, [rb"RKNN SDK \(version:\s*([\w.]+)",
                                                  rb"librknnrt version:\s*([\d.]+)"]) if p else None}
    # The runtime version is NOT in the "rkllm-runtime version: %s" line — that is a
    # format string, filled in at runtime. The literal lives in the SDK banner:
    #   RKLLM SDK (version: 1.3.1 | target: Linux | build: 20cd29809 2026-09-28 ...)
    # Verified against every release tag from 1.1.0 to 1.3.1.
    p = _find_lib(["librkllmrt.so"])
    info["rkllmrt"] = {"path": p,
                       "version": _lib_version(p, [rb"RKLLM SDK \(version:\s*([\w.]+)",
                                                   rb"rkllm-runtime version:\s*([\d.]+\w*)"]) if p else None}

    govs = {_read(f) for f in glob.glob("/sys/devices/system/cpu/cpufreq/policy*/scaling_governor")}
    govs.discard(None)
    govs.discard("__EACCES__")
    info["cpu_governor"] = "/".join(sorted(govs)) if govs else None
    ngov = None
    for f in glob.glob("/sys/class/devfreq/*npu*/governor"):
        v = _read(f)
        if v and v != "__EACCES__":
            ngov = v
            break
    info["npu_governor"] = ngov
    return info


def diagnose(info):
    checks = []

    def add(status, name, detail, fix=None):
        checks.append({"status": status, "name": name, "detail": detail, "fix": fix})

    chip = info.get("chip")
    spec = RK_CHIPS.get(chip or "")
    if spec and spec["rkllm"]:
        add(OK, "board", "%s (%s)" % (info.get("board") or "unknown board", chip.upper()))
        add(INFO, "weights", "%s publishes %s for LLMs." % (chip.upper(), ", ".join(spec["dtypes"]))
            + ("" if "w4a16" in spec["dtypes"] else
               " There is no published w4a16 path here — a 4-bit model built for another chip will not help you."))
    elif spec:
        add(WARN, "board", "%s detected. Its NPU is not an RKLLM target; LLMs will run on CPU."
            % chip.upper(), fix="RKNN vision/audio models still work. See %s#boards" % DOC)
    elif chip:
        add(WARN, "board", "Detected %s, not a primary npuzoo target yet." % chip)
    else:
        add(FAIL, "board", "Not a recognized Rockchip board (or not running on the board).",
            fix="npuzoo targets RK3588/RK3588S/RK3576 first. See %s#boards" % DOC)
        if platform.machine().lower() in ("x86_64", "amd64"):
            add(INFO, "this-pc", "This is an x86 machine. If it is the one you convert models on, run: "
                "npuzoo doctor --pc")

    add(INFO, "os", "%s · kernel %s" % (info.get("os"), info.get("kernel")))
    k = info.get("kernel") or ""
    vendor_kernel = bool(re.match(r"^(5\.10|6\.1)\b", k))
    if not vendor_kernel and spec and spec["rkllm"]:
        add(WARN, "kernel",
            "Kernel %s is not a Rockchip vendor branch. Mainline and most 'edge'/'current' "
            "community kernels are built without the rknpu driver, so the NPU is simply "
            "absent — no userspace fix exists for that." % k,
            fix="Check `lsmod | grep rknpu` first. If empty, boot a vendor-kernel (6.1.y) image. %s#kernel" % DOC)

    gb = info.get("mem_gb")
    if gb:
        fits = _fits(gb)
        if gb >= 15:
            add(OK, "memory", "%s GB RAM — fits %s at w8a8, VLMs included." % (gb, fits))
        elif gb >= 7:
            add(OK, "memory", "%s GB RAM — fits %s at w8a8. 7B models and most VLMs will not load." % (gb, fits))
        else:
            add(WARN, "memory", "%s GB RAM — fits %s at w8a8." % (gb, fits),
                fix="Pick smaller packages, and lower max_context_len: the KV cache is a big share of the footprint.")

    if info.get("npu_node"):
        add(OK, "npu-device", "NPU present")
    else:
        add(FAIL, "npu-device", "No NPU device node, no rknpu debugfs, no NPU devfreq entry.",
            fix="lsmod | grep rknpu  and  sudo dmesg | grep -i npu — then %s#npu-node" % DOC)

    drv, drv_err = info.get("npu_driver"), info.get("npu_driver_error")
    if drv:
        t = _ver_tuple(drv)
        if t and t >= GOOD_RKNPU_DRIVER:
            add(OK, "npu-driver", "rknpu driver v%s" % drv)
        elif t and t >= MIN_RKNPU_DRIVER:
            add(OK, "npu-driver", "rknpu driver v%s — above the 0.9.6 floor, but current "
                                  "runtimes ask for newer; upgrade if a model fails to allocate." % drv)
        else:
            add(WARN, "npu-driver",
                "rknpu driver v%s is below 0.9.6. Expect 'driver version is too low' at init, "
                "and allocation failures on larger models." % drv,
                fix="Radxa images: sudo apt install rknpu2-rk3588 — otherwise update the board image. %s#driver" % DOC)
    elif drv_err == "permission":
        add(INFO, "npu-driver", "Driver version needs root to read.",
            fix="sudo cat %s   (or re-run: sudo npuzoo doctor)" % DEBUGFS_VERSION)
    elif drv_err == "missing" and info.get("npu_node"):
        add(WARN, "npu-driver", "rknpu debugfs entry not readable — debugfs may not be mounted.",
            fix="sudo mount -t debugfs none /sys/kernel/debug  # then re-run")

    r = info.get("rknnrt") or {}
    if r.get("path"):
        add(OK, "librknnrt", r["path"] + (" (v%s)" % r["version"] if r.get("version") else " (version unknown)"))
    else:
        add(WARN, "librknnrt", "librknnrt.so not found — RKNN vision/audio models won't run.",
            fix="get it from Rockchip (rknn-toolkit2, rknpu2/runtime/Linux/librknn_api/aarch64/) "
                "or your board vendor's image; see %s#rknnrt" % DOC)

    r = info.get("rkllmrt") or {}
    if r.get("path"):
        v = r.get("version")
        add(OK, "librkllmrt", r["path"] + (" (v%s)" % v if v else " (version unknown)"))
        add(INFO, "version-pairing",
            "A .rkllm file only loads on the runtime it was built for"
            + (" — yours is v%s, so you need packages built against it." % v if v else ".")
            + " Mismatches fail with 'load model file error' and nothing more useful.")
    else:
        add(WARN, "librkllmrt", "librkllmrt.so not found — LLM packages can't run on the NPU yet.",
            fix="Copy librkllmrt.so from Rockchip's rknn-llm release (rkllm-runtime/Linux/librkllm_api/aarch64/) "
                "to /usr/lib — the release your models were built with. %s#rkllmrt" % DOC)

    cg, ng = info.get("cpu_governor"), info.get("npu_governor")
    if cg or ng:
        detail = "CPU governor %s" % (cg or "?") + (", NPU devfreq %s" % ng if ng else "")
        if cg and "performance" not in cg:
            add(INFO, "clocks", detail + ". Vendor benchmark figures are measured with clocks "
                                         "pinned at maximum, so your numbers will be lower — that is "
                                         "normal, and it is what npuzoo measures and reports.")
        else:
            add(OK, "clocks", detail)

    return checks


ICON = {OK: "✓", WARN: "!", FAIL: "✗", INFO: "·"}


def run_doctor(as_json=False, demo=False):
    info = collect(demo=demo)
    checks = diagnose(info)
    if as_json:
        print(json.dumps({"info": info, "checks": checks}, ensure_ascii=False, indent=2))
        return 1 if any(c["status"] == FAIL for c in checks) else 0

    print("npuzoo doctor" + (" (demo board)" if demo else ""))
    print("─" * 64)
    for c in checks:
        print(" %s %-15s %s" % (ICON[c["status"]], c["name"], c["detail"]))
        if c.get("fix"):
            for i, line in enumerate(str(c["fix"]).split("\n")):
                print("   %s %s" % ("↳ fix:" if i == 0 else "      ", line))
    fails = sum(1 for c in checks if c["status"] == FAIL)
    warns = sum(1 for c in checks if c["status"] == WARN)
    print("─" * 64)
    if fails:
        print(" %d problem(s) block the NPU. Fix the ✗ items first." % fails)
    elif warns:
        print(" NPU usable with caveats (%d warning(s))." % warns)
    else:
        print(" Board looks good. Try: npuzoo list")
    print(" Got a log that fails? Pipe it through:  npuzoo explain < your.log")
    print(" Stuck? Paste this output into %s/discussions" % REPO)
    return 1 if fails else 0

# --------------------------------------------------------------------
# from src/npuzoo/models.py
# --------------------------------------------------------------------
"""Which model families and chips each RKLLM release supports.

Source: airockchip/rknn-llm CHANGELOG.md and README.md at release-v1.3.1
(2026-09-29). "since" is the first release whose changelog names the family
or platform. None means the README lists it as supported but no changelog
entry says when it arrived.

Toolkit and runtime ship together, so a family needs both: a toolkit that
can convert it and a runtime on the board that can run it, of that release
or newer.
"""
import re

SOURCE = "https://github.com/airockchip/rknn-llm/blob/release-v1.3.1/CHANGELOG.md"
CHANGELOG_URL = SOURCE   # the name explain.py imports (the standalone bundle cannot rename imports)

# (key, display name, since, pattern for repo/file names, architecture keys)
# Order matters: the first pattern that matches a name wins, so the more
# specific names (qwen3.5, qwen3-vl) come before the general ones (qwen3).
# Architecture keys are config.json class names, lowercased, with
# ForCausalLM / ForConditionalGeneration / LMHeadModel / Model and
# non-alphanumerics removed: Qwen2_5_VLForConditionalGeneration -> qwen25vl.
FAMILIES = [
    ("qwen3.5", "Qwen3.5", "1.3.0", r"qwen[-_ ]?3[._]5(?!\d)", ["qwen35"]),
    ("qwen3-vl", "Qwen3-VL", "1.2.3", r"qwen[-_ ]?3[-_ ]?vl", ["qwen3vl"]),
    ("qwen2.5-vl", "Qwen2.5-VL", "1.2.0", r"qwen[-_ ]?2[._]5[-_ ]?vl", ["qwen25vl"]),
    ("qwen2-vl", "Qwen2-VL", None, r"qwen[-_ ]?2[-_ ]?vl", ["qwen2vl"]),
    ("qwen3", "Qwen3", "1.2.1", r"qwen[-_ ]?3(?![._]?\d)", ["qwen3"]),
    ("qwen2", "Qwen2 / Qwen2.5", "1.0.0", r"qwen[-_ ]?2", ["qwen2"]),
    ("qwen", "Qwen", "1.0.0", r"qwen", ["qwen"]),
    ("gemma4", "Gemma 4", "1.3.0", r"gemma[-_ ]?4", ["gemma4"]),
    ("gemma3n", "Gemma 3n", "1.2.2", r"gemma[-_ ]?3n", ["gemma3n"]),
    ("gemma3", "Gemma 3", "1.2.0", r"gemma[-_ ]?3", ["gemma3", "gemma3text"]),
    ("gemma2", "Gemma 2", "1.1.0", r"gemma[-_ ]?2", ["gemma2"]),
    ("gemma", "Gemma", "1.0.1", r"gemma", ["gemma"]),
    ("smollm3", "SmolLM3", "1.3.0", r"smollm[-_ ]?3", ["smollm3"]),
    ("smolvlm", "SmolVLM", None, r"smolvlm", []),
    ("internvl3.5", "InternVL3.5", "1.2.3", r"internvl[-_ ]?3[._]5", []),
    ("internvl3", "InternVL3", "1.2.2", r"internvl[-_ ]?3", []),
    ("internvl2", "InternVL2", "1.2.0", r"internvl[-_ ]?2", ["internvlchat"]),
    ("internlm2", "InternLM2", "1.0.1", r"internlm[-_ ]?2", ["internlm2"]),
    ("minicpm-v", "MiniCPM-V", None, r"minicpm[-_ ]?v", ["minicpmv"]),
    ("minicpm4", "MiniCPM4", "1.2.1", r"minicpm[-_ ]?4", []),
    ("minicpm3", "MiniCPM3", "1.1.0", r"minicpm[-_ ]?3", ["minicpm3"]),
    ("minicpm", "MiniCPM", "1.0.1", r"minicpm", ["minicpm"]),
    ("phi3", "Phi-3", "1.0.1", r"phi[-_ ]?3", ["phi3"]),
    ("phi2", "Phi-2", "1.0.0", r"phi[-_ ]?2", ["phi"]),
    ("chatglm3", "ChatGLM3", "1.0.1", r"chatglm[-_ ]?3", ["chatglm"]),
    ("telechat2", "TeleChat2", None, r"telechat[-_ ]?2", ["telechat2"]),
    ("rwkv7", "RWKV7", "1.2.1", r"rwkv[-_ ]?7", ["rwkv7"]),
    ("janus", "Janus", "1.2.0", r"janus", []),
    ("deepseek-ocr", "DeepSeek-OCR", "1.2.3", r"deepseek[-_ ]?ocr", ["deepseekocr"]),
    ("lfm2.5-vl", "LFM2.5-VL", "1.3.1", r"lfm[-_ ]?2[._]5[-_ ]?vl", []),
    ("spark-x2.5", "Spark-X2.5", "1.3.1", r"spark[-_ ]?x[-_ ]?2[._]5", []),
    ("llama3", "Llama 3", "1.1.0", r"(?<!o)llama[-_ ]?3", []),
    ("llama", "Llama / TinyLlama", "1.0.0", r"(?<!o)llama", ["llama"]),   # not "ollama"
]

PLATFORMS = {"rk3588": "1.0.0", "rk3588s": "1.0.0", "rk3576": "1.0.0",
             "rk3562": "1.2.0", "rv1126b": "1.2.1"}

FEATURES = {
    "group-wise quantization (w4a16_g32/64/128, w8a8_g128/256/512)": "1.1.0",
    "GGUF conversion (q4_0, fp16)": "1.1.0",
    "GRQ int4 quantization": "1.2.0",
    "16K context": "1.2.0",
    "chat_template configuration": "1.2.0",
    "function calling": "1.2.1",
    "multiple EOS tokens": "1.3.0",
}

_SUFFIX = re.compile(r"(forcausallm|forconditionalgeneration|lmheadmodel|model)$")
_COMPILED = [(k, d, s, re.compile(p), a) for k, d, s, p, a in FAMILIES]


def _row(t):
    k, d, s, _p, a = t
    return {"key": k, "name": d, "since": s, "archs": a}


def family_for_name(name):
    """Family a repo or file name points to, or None. A guess from the name."""
    low = (name or "").lower()
    for t in _COMPILED:
        if t[3].search(low):
            return _row(t)
    return None


def arch_key(arch):
    key = re.sub(r"[^a-z0-9]", "", (arch or "").lower())
    return _SUFFIX.sub("", key)


def family_for_arch(arch):
    """Family for a config.json architecture class, e.g. Qwen3ForCausalLM."""
    key = arch_key(arch)
    for t in _COMPILED:
        if key in t[4]:
            return _row(t)
    return None


def ver(s):
    m = re.match(r"(\d+)\.(\d+)\.(\d+)", s or "")
    return tuple(int(x) for x in m.groups()) if m else None


def supports(version, since):
    """True / False, or None when either side is unknown."""
    a, b = ver(version), ver(since)
    if a is None or b is None:
        return None
    return a >= b


def cmd_support(query=None):
    """Print the table, or the rows matching a model or chip name."""
    rows = [_row(t) for t in _COMPILED]
    q = (query or "").lower().strip()
    if q:
        if q in PLATFORMS:
            print("%s: RKLLM toolkit and runtime %s or newer." % (q.upper(), PLATFORMS[q]))
            return 0
        fam = family_for_name(q) or family_for_arch(q)
        if not fam:
            print("No RKLLM release names '%s'. Check the list: npuzoo support" % query)
            return 1
        rows = [fam]
    print("%-20s %s" % ("MODEL FAMILY", "TOOLKIT AND RUNTIME"))
    for r in rows:
        print("%-20s %s" % (r["name"], (r["since"] + " or newer") if r["since"]
                            else "listed in 1.3.1 (first release not stated)"))
    if not q:
        print("\n%-20s %s" % ("CHIP", "TOOLKIT AND RUNTIME"))
        for chip, since in PLATFORMS.items():
            print("%-20s %s or newer" % (chip.upper(), since))
    print("\nSource: Rockchip's changelog, %s" % SOURCE)
    return 0

# --------------------------------------------------------------------
# from src/npuzoo/explain.py
# --------------------------------------------------------------------
"""npuzoo explain — paste an RKLLM/RKNN log, get the diagnosis.

Useful with no hardware at all: the knowledge base in known_issues.py is
built from logs people posted publicly, so this works on anyone's log.

    npuzoo explain board.log
    ./demo ... 2>&1 | npuzoo explain
"""
import re
import sys




EXPLAIN_ICON = {BLOCKER: "✗", PROBLEM: "!", NOISE: "·"}
EXPLAIN_LABEL = {BLOCKER: "blocker", PROBLEM: "problem", NOISE: "noise"}


def _versions(text):
    """Pull the version lines the runtime prints at init, if they are there."""
    import re
    found = {}
    for key, pat in (
        ("runtime", r"rkllm-runtime version:\s*([\w.]+)"),
        ("toolkit", r"rkllm-toolkit version:\s*([\w.]+)"),
        ("driver", r"rknpu driver version:\s*([\w.]+)"),
        ("platform", r"platform:\s*(RK\w+|RV\w+)"),
        ("dtype", r"model_dtype:\s*(\w+)"),
        ("context", r"max_context_limit:\s*(\d+)"),
        ("librknnrt", r"librknnrt version:\s*([\d.]+)"),
    ):
        m = re.search(pat, text, re.IGNORECASE)
        if m:
            found[key] = m.group(1)
    return found


_ARCH = re.compile(r"(?:Not support|model architecture)\s+(\w+)")


def arch_note(text):
    """What Rockchip's changelog says about the architecture in the log."""
    m = _ARCH.search(text)
    if not m:
        return []
    arch = m.group(1)
    fam = family_for_arch(arch)
    if fam is None:
        return ["%s is not in RKLLM's supported list as of 1.3.1, so no release converts it yet." % arch]
    if fam["since"]:
        return ["%s is %s, which Rockchip added in RKLLM %s. Use toolkit %s or newer, and the same" % (
                    arch, fam["name"], fam["since"], fam["since"]),
                "runtime version on the board. (%s)" % CHANGELOG_URL]
    return ["%s is %s, listed as supported in RKLLM 1.3.1." % (arch, fam["name"])]


def cmd_explain(path=None):
    if path:
        try:
            with open(path, "r", errors="replace") as f:
                text = f.read()
        except OSError as e:
            print("npuzoo explain: cannot read %s (%s)" % (path, e.strerror))
            return 2
    else:
        if sys.stdin.isatty():
            print("npuzoo explain: paste a log on stdin, or give a file.")
            print("  npuzoo explain board.log")
            print("  ./demo ... 2>&1 | npuzoo explain")
            return 2
        text = sys.stdin.read()

    if not text.strip():
        print("npuzoo explain: empty input.")
        return 2

    v = _versions(text)
    if v:
        print("From the log:")
        for k in ("platform", "runtime", "toolkit", "driver", "librknnrt", "dtype", "context"):
            if k in v:
                print("   %-10s %s" % (k, v[k]))
        if "runtime" in v and "toolkit" in v and v["runtime"].split("b")[0] != v["toolkit"].split("b")[0]:
            print("   note       runtime %s vs toolkit %s — these should normally match."
                  % (v["runtime"], v["toolkit"]))
        print()

    if "runtime" not in v:
        guess, why = infer_runtime(text)
        if guess:
            print("Runtime version is not in this log, but it is at least %s:" % guess)
            for stem, _ in why[:2]:
                print('   "%s..." was introduced in %s' % (stem[:58], guess))
            print()

    hits = scan(text)
    if looks_healthy(text):
        print("This log shows a successful init — nothing here needs fixing.")
        if hits:
            print("(Non-blocking notes follow.)\n")
        else:
            return 0
    elif not hits:
        print("No known failure signature found.")
        print("That is not the same as 'nothing is wrong' — it means this log does not")
        print("match anything npuzoo has seen yet. Please open it as a discussion so the")
        print("next person gets an answer:  %s/discussions" % REPO)
        return 0

    real = [h for h in hits if h["severity"] != NOISE]
    if not looks_healthy(text):
        print("%d finding(s):\n" % len(hits))
    for h in hits:
        print(" %s [%s] %s" % (EXPLAIN_ICON[h["severity"]], EXPLAIN_LABEL[h["severity"]], h["title"]))
        print("   matched: %s" % h["evidence"])
        print("   %s" % h["why"])
        if h["id"] in ("unsupported-architecture", "unsupported-architecture-runtime"):
            for line in arch_note(text):
                print("   " + line)
        for line in h["fix"]:
            print("     %s" % line)
        print()

    if real:
        print("Still stuck after that? Paste the log and your `npuzoo doctor` output into")
        print("%s/discussions — unmatched logs are how this list grows." % REPO)
    return 1 if any(h["severity"] == BLOCKER for h in hits) else 0

# --------------------------------------------------------------------
# from src/npuzoo/inspect.py
# --------------------------------------------------------------------
"""`npuzoo inspect` — check a model file before you copy it to the board.

What this can tell without a board:

  * the file is not a model at all: a Git LFS pointer, an HTML or JSON error
    page, or a GGUF file. These produce the same bare "load model file error!"
    as a version mismatch, and cost people hours.
  * the file carries the .rkllm container signature.
  * the chip, weight format and toolkit version the *filename* claims, and
    whether that chip supports that weight format at all.
  * whether the file matches an expected size or SHA-256 (Hugging Face shows
    the SHA-256 as the file's LFS object id), i.e. whether a download finished.

What it deliberately does not do: decode the .rkllm header. Past the
signature the toolkit obfuscates the header, and we do not reverse-engineer a
vendor's format. The runtime itself reports toolkit version and target
platform when it loads a model; on a board, `npuzoo explain` reads that report.
See docs/rkllm-format.md.
"""
import hashlib
import json
import os
import re
import sys




# Signature at offset 0 of Rockchip-format .rkllm files. Present in 43 of 44
# public files sampled on 2026-11-17: June 2024 to November 2026, toolkit
# 1.0.x to 1.3.1, RK3588 and RK3576 targets. The container field after it was
# the same in all 43, so the toolkit version is not readable from the header.
RKLLM_MAGIC = bytes.fromhex("daeeb336")
# The 44th file used the .rkllm extension for a different, third-party format
# (ASCII "RKLL", then an architecture name and a llama.cpp-style quant tag).
THIRD_PARTY_RKLL = b"RKLL"
GGUF_MAGIC = b"GGUF"
LFS_POINTER = b"version https://git-lfs.github.com/spec/v1"

# A real model is hundreds of MB at the very least. Anything this small that
# still carries the signature is a broken download.
MIN_PLAUSIBLE_BYTES = 16 * 1024 * 1024

# WARN, FAIL and INFO come from doctor so the two commands share one vocabulary
PASS = "PASS"
INSPECT_ICON = {PASS: "✓", WARN: "!", FAIL: "✗", INFO: "·"}

_CHIP_RE = re.compile(r"(rk3588s|rk3588|rk3576|rk3562|rv1126b|rk3566|rk3568|rk182x|rk1820|rk1828)", re.I)
_DTYPE_RE = re.compile(r"(w4a16|w8a8|w4a8|w8a16)(?:[_-](g\d+))?", re.I)
_VER_RE = re.compile(r"(?:^|[-_v])(1\.[0-9]\.[0-9]+(?:b\d+)?)(?=$|[-_.])", re.I)


def _ver(s):
    """'1.2.1b1' -> (1, 2, 1, 0, 1); a beta sorts before its release."""
    m = re.match(r"(\d+)\.(\d+)\.(\d+)(?:b(\d+))?$", s or "")
    if not m:
        return None
    a, b, c, beta = m.groups()
    return (int(a), int(b), int(c), 0 if beta else 1, int(beta or 0))


def sniff(head):
    """Classify the first bytes of a file."""
    stripped = head.lstrip()
    low = stripped[:64].lower()
    if head.startswith(RKLLM_MAGIC):
        return "rkllm"
    if head.startswith(THIRD_PARTY_RKLL):
        return "rkll-third-party"
    if head.startswith(GGUF_MAGIC):
        return "gguf"
    if stripped.startswith(LFS_POINTER):
        return "lfs-pointer"
    if low.startswith(b"<!doctype html") or low.startswith(b"<html"):
        return "html"
    if stripped.startswith(b"{") and b'"error"' in stripped[:4096]:
        return "json-error"
    return "unknown"


def parse_lfs_pointer(text):
    """Return (sha256, size) from a Git LFS pointer, either may be None."""
    oid = re.search(r"oid sha256:([0-9a-f]{64})", text)
    size = re.search(r"^size (\d+)", text, re.M)
    return (oid.group(1) if oid else None, int(size.group(1)) if size else None)


def parse_name(name):
    """What the filename claims. Nothing here is verified."""
    base = os.path.basename(name)
    out = {"chip": None, "dtype": None, "group": None, "toolkit": None}
    m = _CHIP_RE.search(base)
    if m:
        out["chip"] = m.group(1).lower()
    m = _DTYPE_RE.search(base)
    if m:
        out["dtype"] = m.group(1).lower()
        out["group"] = m.group(2).lower() if m.group(2) else None
    m = _VER_RE.search(base)
    if m:
        out["toolkit"] = m.group(1)
    return out


def sha256_of(path, chunk=4 * 1024 * 1024):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def check_claims(claimed, board=None, runtime=None, family=None):
    """Check what a name claims (chip, weight format, toolkit) against a board and runtime.

    Used by inspect for a file on disk and by find for files not yet downloaded.
    """
    findings = []

    def add(status, check, detail, fix=None):
        findings.append({"status": status, "check": check, "detail": detail, "fix": fix})

    chip, dtype = claimed["chip"], claimed["dtype"]
    if not chip and not dtype:
        add(INFO, "filename", "The name does not say which chip or weight format it was built for.",
            fix=["Ask the uploader, or load it on the board and run: npuzoo explain"])
    if chip in ("rk1820", "rk1828", "rk182x"):
        add(WARN, "target", "Built for the %s AI co-processor, not for the NPU inside RK3588/RK3576." % chip.upper())
    elif chip:
        spec = RK_CHIPS.get(chip)
        if spec and not spec["rkllm"]:
            add(FAIL, "target", "%s has no RKLLM support; no .rkllm model runs on it." % chip.upper(),
                fix=["Use an RK3588, RK3576, RK3562 or RV1126B board for language models. See %s#boards" % DOC])
        elif spec and dtype and dtype not in [d.split("_")[0] for d in spec["dtypes"]]:
            add(FAIL, "weight format",
                "The name says %s on %s. Rockchip publishes %s for %s only." % (
                    dtype, chip.upper(), " / ".join(sorted(set(d.split("_")[0] for d in spec["dtypes"]))), chip.upper()),
                fix=["Get a %s build of the model for %s." % (spec["dtypes"][0], chip.upper())])
        elif spec and dtype:
            add(PASS, "weight format", "%s%s is a published format for %s." % (
                dtype, ("_" + claimed["group"]) if claimed["group"] else "", chip.upper()))
    if claimed["group"]:
        add(INFO, "weight format", "Group-wise quantization (%s) needs runtime 1.1.0 or newer." % claimed["group"])

    if board:
        b = board.lower()
        if chip and chip not in ("rk1820", "rk1828", "rk182x") and not (b == chip or (b, chip) in (("rk3588s", "rk3588"), ("rk3588", "rk3588s"))):
            add(FAIL, "target", "The name says %s, but this board is %s. The runtime will refuse it with "
                "\"The model's target_platform does not match the real platform\"." % (chip.upper(), b.upper()),
                fix=["Get the %s build of this model." % b.upper()])

    tk = claimed["toolkit"]
    if tk and runtime:
        if _ver(tk) and _ver(runtime) and _ver(tk) > _ver(runtime):
            add(FAIL, "versions", "The name says toolkit %s, newer than runtime %s. The runtime will refuse it." % (tk, runtime),
                fix=["Upgrade the runtime to %s or newer, or get a build made with toolkit %s." % (tk, runtime)])
        elif _ver(tk) and _ver(runtime) and _ver(tk)[:2] < _ver(runtime)[:2]:
            add(WARN, "versions",
                "The name says toolkit %s; your runtime is %s. Rockchip does not document which older "
                "models newer runtimes still load. If you see 'The model version is too old', re-convert." % (tk, runtime))
        elif _ver(tk) and _ver(runtime):
            add(PASS, "versions", "Toolkit %s in the name fits runtime %s." % (tk, runtime))
    elif not tk:
        add(INFO, "versions", "The toolkit version is not in the name and is not readable from the file. "
            "The runtime prints it when it loads the model; send that log to: npuzoo explain")

    # What Rockchip's changelog says each release supports (models.py).
    since = (family or {}).get("since")
    if since:
        name = family["name"]
        if runtime and supports(runtime, since) is False:
            add(FAIL, "model family", "This looks like %s, which Rockchip added in RKLLM %s. "
                "Runtime %s cannot run it." % (name, since, runtime),
                fix=["Upgrade the board's runtime (librkllmrt.so) to %s or newer, with a model built by the "
                     "same toolkit version." % since])
        if tk and supports(tk, since) is False:
            add(WARN, "model family", "The name says toolkit %s, but Rockchip added %s in %s, so the version in "
                "the name is probably wrong. The runtime prints the real one when it loads the model." % (tk, name, since))
    if board and runtime:
        b = board.lower()
        psince = PLATFORMS.get(b)
        if psince and supports(runtime, psince) is False:
            add(FAIL, "board", "%s support arrived in RKLLM %s; runtime %s predates it." % (b.upper(), psince, runtime),
                fix=["Upgrade the runtime to %s or newer." % psince])
    return findings


def inspect_file(path, board=None, runtime=None, expect_sha256=None, expect_size=None, name=None):
    """Return a list of findings: dicts with status, check, detail, fix."""
    findings = []

    def add(status, check, detail, fix=None):
        findings.append({"status": status, "check": check, "detail": detail, "fix": fix})

    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            head = f.read(4096)
    except OSError as e:
        add(FAIL, "file", "cannot read %s: %s" % (path, e.strerror or e))
        return findings

    kind = sniff(head)
    claimed = parse_name(name or path)

    if kind == "lfs-pointer":
        oid, real = parse_lfs_pointer(head.decode("utf-8", "replace"))
        add(FAIL, "file type",
            "This is a Git LFS pointer (%d bytes), not the model. The real file is %s." % (
                size, ("%.2f GB" % (real / 1e9)) if real else "elsewhere"),
            fix=["git lfs install && git lfs pull      # inside the cloned repo",
                 "or download the file itself: https://huggingface.co/<repo>/resolve/main/<file>"])
        return findings
    if kind == "html":
        add(FAIL, "file type", "This is a web page, not a model — the download saved an error or login page.",
            fix=["Download from the 'resolve' URL, not the 'blob' page URL:",
                 "  https://huggingface.co/<repo>/resolve/main/<file>"])
        return findings
    if kind == "json-error":
        add(FAIL, "file type", "This is a JSON error response, not a model — the server refused the download.",
            fix=["Check the repo is public, or log in (huggingface-cli login) for gated repos."])
        return findings
    if kind == "gguf":
        add(FAIL, "file type",
            "This is a GGUF file (llama.cpp format). Rockchip's NPU runtime only loads .rkllm files.",
            fix=["Run GGUF on the CPU with llama.cpp or Ollama,",
                 "or get the .rkllm build of the same model for the NPU: npuzoo list"])
        return findings
    if kind == "rkll-third-party":
        m = re.match(rb"RKLL.{4}([a-z0-9_]{2,24})", head, re.S)
        arch = m.group(1).decode() if m else None
        add(WARN, "file type",
            "Named .rkllm, but this is not Rockchip's format: it starts with 'RKLL'%s, a format made for a "
            "third-party runtime. Rockchip's runtime (librkllmrt) will most likely refuse it with "
            "\"load model file error!\"." % ((" and names the architecture '%s'" % arch) if arch else ""),
            fix=["Load it with the runtime its uploader names (read the model page),",
                 "or get a build made with Rockchip's rkllm-toolkit."])
        return findings
    if kind == "unknown":
        if path.lower().endswith(".rknn"):
            add(INFO, "file type",
                "An .rknn file: a vision or audio model for the RKNN runtime, not a language model for RKLLM.")
        else:
            add(WARN, "file type",
                "No Rockchip .rkllm signature at the start of the file. 43 of 44 public .rkllm files we "
                "sampled carry it, so Rockchip's runtime will most likely refuse this one.",
                fix=["If it came from a converter that failed, re-run the conversion and check its log."])
        return findings

    add(PASS, "file type", ".rkllm signature present (%.2f GB)." % (size / 1e9))

    if size < MIN_PLAUSIBLE_BYTES:
        add(FAIL, "size", "Only %d bytes — far too small for a model. The download stopped early." % size,
            fix=["Download it again and compare the size with the one listed on the model page."])
    if expect_size is not None:
        if size == expect_size:
            add(PASS, "size", "Matches the expected %d bytes." % expect_size)
        else:
            add(FAIL, "size", "%d bytes, expected %d. The download is incomplete or a different file." % (
                size, expect_size), fix=["Download it again."])
    if expect_sha256:
        got = sha256_of(path)
        if got == expect_sha256.lower():
            add(PASS, "checksum", "SHA-256 matches.")
        else:
            add(FAIL, "checksum", "SHA-256 does not match the expected value. The file is corrupt or not the one published.",
                fix=["Download it again; on Hugging Face the expected value is the LFS 'oid sha256' of the file."])

    # What the filename claims, checked against what the chip can do.
    findings.extend(check_claims(claimed, board=board, runtime=runtime,
                                 family=family_for_name(name or path)))
    return findings


def cmd_inspect(path, board=None, runtime=None, expect_sha256=None, expect_size=None, as_json=False):
    if board is None and os.path.exists("/proc/device-tree/compatible"):
        try:
            board = collect().get("chip")
        except Exception:
            board = None
    findings = inspect_file(path, board=board, runtime=runtime,
                            expect_sha256=expect_sha256, expect_size=expect_size)
    worst = 0 if not any(f["status"] == FAIL for f in findings) else 1
    if as_json:
        print(json.dumps({"file": path, "board": board, "findings": findings}, ensure_ascii=False, indent=2))
        return worst
    print("npuzoo inspect  %s" % path)
    if board:
        print("  board: %s" % board.upper())
    for f in findings:
        print("  %s %-14s %s" % (INSPECT_ICON[f["status"]], f["check"], f["detail"]))
        for line in (f["fix"] or []):
            print("      %s" % line)
    if worst:
        print("\nProblems above will stop the model from loading. More help: %s/issues" % REPO)
    return worst

# --------------------------------------------------------------------
# from src/npuzoo/pc.py
# --------------------------------------------------------------------
"""npuzoo doctor --pc — the PC where you convert models with rkllm-toolkit.

Conversion happens on an x86 Linux machine, not on the board, and it has its
own ways to fail before a model is even loaded. Each check here comes from
something that actually broke, mostly in npuzoo's own conversion matrix
(docs/conversion-matrix.md, public GitHub Actions logs).
"""
import json
import os
import platform
import re
import shutil
import subprocess
import sys


PC_OK, PC_WARN, PC_FAIL, PC_INFO = "OK", "WARN", "FAIL", "INFO"
PC_ICON = {PC_OK: "✓", PC_WARN: "!", PC_FAIL: "✗", PC_INFO: "·"}

# Python versions Rockchip ships wheels for (rkllm-toolkit/packages at each tag).
WHEEL_PYTHONS = {
    "1.3.1": ["3.10", "3.11", "3.12"], "1.3.0": ["3.9", "3.10", "3.11", "3.12"],
    "1.2.3": ["3.9", "3.10", "3.11", "3.12"], "1.2.1": ["3.8", "3.9", "3.10", "3.11", "3.12"],
    "1.1.4": ["3.8", "3.10"],
}

# Peak memory while converting at float32, measured in the conversion matrix
# on a 4-core, 16 GB runner: Qwen3-0.6B about 7 GB, Qwen2.5-1.5B about 13 GB.
# A straight line through those: about 3 GB plus 6.5 GB per billion parameters.
def conversion_peak_gb(params_b):
    return 3.0 + 6.5 * params_b


def largest_convertible_b(mem_gb):
    return max(0.0, (mem_gb - 3.0) / 6.5)


def _dist_version(name):
    try:
        from importlib.metadata import version
        return version(name)
    except Exception:
        return None


def _dist_requires(name):
    try:
        from importlib.metadata import requires
        return requires(name) or []
    except Exception:
        return []


def _has_module(name):
    try:
        import importlib.util
        return importlib.util.find_spec(name) is not None
    except Exception:
        return False


def _pyarrow_has_pyextensiontype():
    try:
        import pyarrow
        return hasattr(pyarrow, "PyExtensionType")
    except Exception:
        return None


def _mem_gb():
    try:
        with open("/proc/meminfo") as f:
            m = re.search(r"MemTotal:\s+(\d+)", f.read())
        return round(int(m.group(1)) / 1048576, 1)
    except Exception:
        return None


def _gpu():
    if not shutil.which("nvidia-smi"):
        return None
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"],
                             capture_output=True, text=True, timeout=10).stdout.strip()
        return out.splitlines()[0] if out else None
    except Exception:
        return None


def collect_pc():
    info = {
        "machine": platform.machine(),
        "system": platform.system(),
        "python": "%d.%d.%d" % sys.version_info[:3],
        "mem_gb": _mem_gb(),
        "disk_free_gb": None,
        "gpu": _gpu(),
        "toolkit": _dist_version("rkllm-toolkit"),
        "requires": _dist_requires("rkllm-toolkit"),
        "installed": {},
        "pkg_resources": _has_module("pkg_resources"),
        "pyarrow_pyextensiontype": None,
    }
    try:
        info["disk_free_gb"] = round(shutil.disk_usage(os.getcwd()).free / 1e9, 1)
    except Exception:
        pass
    for req in info["requires"]:
        name = re.split(r"[<>=!~ ;\[]", req, maxsplit=1)[0].strip()
        if name and name not in info["installed"]:
            info["installed"][name] = _dist_version(name)
    if info["toolkit"] and _dist_version("datasets"):
        info["pyarrow_pyextensiontype"] = _pyarrow_has_pyextensiontype()
    return info


def _pins(requires):
    """{name: version} for the exact (==) pins in a wheel's requirements."""
    out = {}
    for req in requires:
        req = req.split(";")[0]
        m = re.match(r"\s*([A-Za-z0-9_.\-]+)\s*==\s*([\w.+]+)\s*$", req)
        if m:
            out[m.group(1)] = m.group(2)
    return out


def _norm(v):
    return (v or "").split("+")[0]


def diagnose_pc(info):
    checks = []

    def add(status, name, detail, fix=None):
        checks.append({"status": status, "name": name, "detail": detail, "fix": fix})

    machine = (info.get("machine") or "").lower()
    if info.get("system") != "Linux":
        add(PC_FAIL, "system", "%s. Rockchip ships rkllm-toolkit for Linux only." % info.get("system"),
            fix="Use a Linux machine or VM (WSL2 on Windows works for many people).")
    if machine in ("x86_64", "amd64"):
        add(PC_OK, "cpu", "x86_64")
    else:
        add(PC_FAIL, "cpu", "%s. rkllm-toolkit wheels are built for x86_64 only — you cannot convert "
            "models on the board itself." % (machine or "unknown"),
            fix="Convert on an x86_64 Linux PC or cloud VM, then copy the .rkllm file to the board.")

    tk, py = info.get("toolkit"), ".".join(info["python"].split(".")[:2])
    if tk:
        add(PC_OK, "rkllm-toolkit", "version %s" % tk)
        ok_py = WHEEL_PYTHONS.get(tk)
        if ok_py and py not in ok_py:
            add(PC_WARN, "python", "Python %s, but Rockchip ships toolkit %s for Python %s only." % (
                py, tk, ", ".join(ok_py)))
        else:
            add(PC_OK, "python", "Python %s" % info["python"])
        add(PC_INFO, "pairing", "Models you convert here need runtime %s on the board (librkllmrt.so). "
            "Check the board with: npuzoo doctor" % tk)
    else:
        add(PC_WARN, "rkllm-toolkit", "Not installed in this Python (%s)." % info["python"],
            fix="Get the wheel for your Python from https://github.com/airockchip/rknn-llm "
                "(rkllm-toolkit/packages). Current release 1.3.1 has wheels for Python %s."
                % ", ".join(WHEEL_PYTHONS["1.3.1"]))

    if tk and not info.get("pkg_resources"):
        add(PC_FAIL, "setuptools", "pkg_resources is missing; RKLLM() imports it when it starts, so every "
            "conversion fails with \"No module named 'pkg_resources'\".", fix='pip install "setuptools<80"')
    if info.get("pyarrow_pyextensiontype") is False:
        ds = (info.get("installed") or {}).get("datasets") or "?"
        if ds.startswith("2."):
            add(PC_FAIL, "pyarrow", "datasets %s needs pyarrow.PyExtensionType, which this pyarrow no longer "
                "has; importing the toolkit fails." % ds, fix='pip install "pyarrow<15"')

    pins = _pins(info.get("requires") or [])
    drift = []
    for name, want in sorted(pins.items()):
        have = (info.get("installed") or {}).get(name)
        if have is None:
            drift.append("%s missing (wants %s)" % (name, want))
        elif _norm(have) != _norm(want):
            drift.append("%s %s (wants %s)" % (name, have, want))
    if drift:
        add(PC_WARN, "dependencies", "Not what the toolkit pins: " + "; ".join(drift[:6])
            + (" …" if len(drift) > 6 else ""),
            fix="Use a fresh virtualenv for each toolkit version, and install the wheel last.")
    elif pins:
        add(PC_OK, "dependencies", "%d pinned dependencies match." % len(pins))

    mem = info.get("mem_gb")
    if mem:
        b = largest_convertible_b(mem)
        detail = "%s GB RAM: models up to about %.1fB parameters at float32 " % (mem, b)
        detail += "(measured: 0.6B needs about 7 GB, 1.5B about 13 GB)."
        if b < 1.5:
            add(PC_WARN, "memory", detail, fix="Add swap, or convert with dtype='float16' in load_huggingface "
                "(roughly half the memory, at some precision cost), or use a bigger machine.")
        else:
            add(PC_OK, "memory", detail + " 4B models need about 30 GB.")
    if info.get("gpu"):
        add(PC_INFO, "gpu", "%s — load_huggingface(device='cuda') is faster than the CPU." % info["gpu"])
    else:
        add(PC_INFO, "gpu", "No NVIDIA GPU: conversion runs on the CPU. On 4 cores, a 1.5B model "
            "took 35–45 minutes per target in our runs.")
    disk = info.get("disk_free_gb")
    if disk is not None and disk < 20:
        add(PC_WARN, "disk", "%s GB free here. A 2B model needs about 4 GB to download plus 2–3 GB "
            "per converted file." % disk)
    return checks


def run_pc(as_json=False):
    info = collect_pc()
    checks = diagnose_pc(info)
    fails = sum(1 for c in checks if c["status"] == PC_FAIL)
    if as_json:
        print(json.dumps({"info": info, "checks": checks}, ensure_ascii=False, indent=2))
        return 1 if fails else 0
    print("npuzoo doctor --pc   (the machine that converts models)")
    print("─" * 64)
    for c in checks:
        print(" %s %-15s %s" % (PC_ICON[c["status"]], c["name"], c["detail"]))
        if c.get("fix"):
            print("   ↳ fix: %s" % c["fix"])
    print("─" * 64)
    print(" Conversion failed anyway? Pipe its output through:  npuzoo explain")
    print(" Which release supports your model:  npuzoo support <model>")
    print(" Stuck? %s/discussions" % REPO)
    return 1 if fails else 0



def _main(argv):
    # people pipe this into head/less; a closed pipe is not an error
    try:
        return _cli(argv)
    except BrokenPipeError:
        try:
            sys.stdout.close()
        except Exception:
            pass
        return 0
    except KeyboardInterrupt:
        return 130


def _cli(argv):
    argv = list(argv)
    if "--help" in argv or "-h" in argv:
        print(__doc__ or "")
        print("usage: npuzoo-doctor.py [--json] [--demo] [--pc] [--explain [FILE]]\n"
              "       npuzoo-doctor.py --inspect FILE [--board CHIP] [--runtime VER]\n"
              "                        [--sha256 HEX] [--size BYTES] [--json]")
        return 0
    if "--pc" in argv:
        return run_pc(as_json="--json" in argv)
    if "--inspect" in argv:
        i = argv.index("--inspect")
        if len(argv) <= i + 1:
            print("--inspect needs a model file path", file=sys.stderr)
            return 2

        def opt(flag):
            if flag in argv and len(argv) > argv.index(flag) + 1:
                return argv[argv.index(flag) + 1]
            return None
        size = opt("--size")
        return cmd_inspect(argv[i + 1], board=opt("--board"), runtime=opt("--runtime"),
                           expect_sha256=opt("--sha256"),
                           expect_size=int(size) if size else None,
                           as_json="--json" in argv)
    if "--explain" in argv:
        i = argv.index("--explain")
        path = argv[i + 1] if len(argv) > i + 1 else None
        return cmd_explain(path)
    return run_doctor(as_json="--json" in argv, demo="--demo" in argv)


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
