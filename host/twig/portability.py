"""QNX Portability and Real-Time Readiness Doctor.

Preprocessor-aware scanner: comments and string literals are blanked, and code in
branches that cannot compile on QNX (#ifdef __linux__ ...) is skipped. A condition the
scanner cannot decide is scanned with lower confidence ("conditional").
Findings carry rule, file:line, severity, explanation, QNX correction, confidence and a
verification status. verify_with_qcc() compiles a probe with the real toolchain when present;
otherwise status stays "unverified" (never "verified").
"""
from __future__ import annotations
import os, re, shutil, subprocess, tempfile, json

QNX_DEFS = {"__QNX__": 1, "__QNXNTO__": 1, "__unix__": 1}
EXTRA_LINUX: set[str] = set()      # project macros that are only defined for Linux builds (e.g. QNXSIM)
LINUX_ONLY = {"__linux__", "__linux", "linux", "__gnu_linux__", "_WIN32", "__APPLE__", "__FreeBSD__", "__ANDROID__"}
DOC = "https://www.qnx.com/developers/docs/"

# id, regex (on cleaned code), severity, title, why, qnx fix, domain
RULES = [
    ("QP001", r"#\s*include\s*<sys/epoll\.h>|\bepoll_(create1?|ctl|wait)\s*\(", "error", "epoll is Linux-only",
     "QNX has no epoll.", "Use select()/poll(), or a MsgReceive()/pulse event loop (ChannelCreate, SIGEV_PULSE).", "port"),
    ("QP002", r"#\s*include\s*<linux/[\w/.]+>", "error", "Linux kernel header", "linux/* headers do not exist in the QNX SDP.",
     "Replace with POSIX or <sys/neutrino.h>/<sys/*.h> equivalents.", "port"),
    ("QP003", r"\bsyscall\s*\(|#\s*include\s*<sys/syscall\.h>", "error", "Linux syscall interface", "syscall() numbers are Linux ABI.",
     "Call the libc/POSIX wrapper or the QNX kernel call directly.", "port"),
    ("QP004", r"\bsysinfo\s*\(|#\s*include\s*<sys/sysinfo\.h>", "error", "sysinfo() is Linux-only", "No struct sysinfo on QNX.",
     "Use sysconf(), or the SYSPAGE (<sys/syspage.h>) for memory/CPU information.", "port"),
    ("QP005", r"""["']/proc/(?!mounts\b)[\w/%.-]*["']""", "warning", "Linux /proc assumption",
     "QNX procfs is /proc/<pid>/as and /proc/boot, not Linux's text files.", "Use pidin/devctl(DCMD_PROC_INFO) or sysconf().", "port"),
    ("QP006", r"\b(sched_setaffinity|sched_getaffinity|pthread_setaffinity_np|pthread_getaffinity_np|CPU_SET|CPU_ZERO)\b", "error",
     "Linux CPU-affinity API", "QNX sets CPU placement with runmasks.", "ThreadCtl(_NTO_TCTL_RUNMASK, &mask) (or the aps/ThreadCtl RUNMASK_INHERIT variant).", "port"),
    ("QP007", r"\bCLOCK_(BOOTTIME|MONOTONIC_RAW|REALTIME_ALARM|BOOTTIME_ALARM|TAI)\b", "error", "clock id not available on QNX",
     "QNX supports CLOCK_REALTIME, CLOCK_MONOTONIC and CLOCK_SOFTTIME.", "Use CLOCK_MONOTONIC (or ClockCycles() for cycle counts).", "port"),
    ("QP008", r"\bsignalfd\s*\(|\btimerfd_\w+\s*\(|\beventfd\s*\(|\binotify_\w+\s*\(|\bprctl\s*\(", "error", "Linux fd-based primitive",
     "signalfd/timerfd/eventfd/inotify/prctl do not exist on QNX.", "Use timer_create() with SIGEV_PULSE and a channel, or pulses.", "port"),
    ("QP009", r"\bfork\s*\(\s*\)", "warning", "fork() in a multithreaded or real-time process",
     "QNX supports fork() but it is unsafe in multi-threaded processes.", "Use posix_spawn() or spawn().", "port"),
    ("QP010", r"\bmalloc\s*\(|\bcalloc\s*\(|\brealloc\s*\(|\bnew\s+\w|\bfree\s*\(", "info", "heap allocation",
     "Heap allocation has unbounded latency on a periodic real-time path.", "Preallocate before the control loop starts.", "rt"),
    ("QP011", r"\b(sleep|usleep|nanosleep)\s*\(|\bprintf\s*\(|\bfprintf\s*\(|\bfopen\s*\(|\bfread\s*\(|\bfwrite\s*\(", "info",
     "blocking call", "Sleep and stdio can block for unbounded time.", "Use timers+pulses for periods; slog2f()/a ring buffer for logging.", "rt"),
    ("QP012", r"\bpthread_mutex_init\s*\(", "info", "mutex without priority protocol",
     "Without PTHREAD_PRIO_INHERIT a high-priority thread can be blocked by a lower one.", "pthread_mutexattr_setprotocol(PTHREAD_PRIO_INHERIT).", "rt"),
    ("QP013", r"\bSCHED_(BATCH|IDLE|DEADLINE)\b", "error", "scheduling policy not in QNX", "QNX policies: FIFO, RR, SPORADIC, OTHER.",
     "Use SCHED_FIFO or SCHED_RR.", "port"),
    ("QP014", r"(^|\s)-l(rt|dl|pthread)\b", "warning", "link flag not needed on QNX", "librt/libdl/libpthread are part of libc on QNX; -lrt/-lpthread can fail to link.",
     "Remove the flag (dlopen is in libc).", "build"),
]
_CODE_EXT = {".c", ".h", ".cc", ".cpp", ".cxx", ".hpp", ".hh"}
_BUILD = {"Makefile", "makefile", "CMakeLists.txt", "meson.build", "configure.ac", "common.mk"}
SAFE_FIXES = {"QP014": (re.compile(r"[ \t]+-l(rt|pthread)\b"), "")}


def clean(src: str) -> list[str]:
    """Blank comments and string/char literal *contents* (keeps line count and column positions)."""
    out, i, n, st = [], 0, len(src), None
    buf = []
    while i < n:
        c, d = src[i], src[i:i + 2]
        if st is None:
            if d == "//":
                st = "line"; buf.append("  "); i += 2; continue
            if d == "/*":
                st = "block"; buf.append("  "); i += 2; continue
            if c in "\"'":
                st = c; buf.append(c); i += 1; continue
            buf.append(c)
        elif st == "line":
            if c == "\n":
                st = None; buf.append(c)
            else:
                buf.append(" ")
        elif st == "block":
            if d == "*/":
                st = None; buf.append("  "); i += 2; continue
            buf.append("\n" if c == "\n" else " ")
        else:
            if c == "\\" and i + 1 < n:
                buf.append("  "); i += 2; continue
            if c == st:
                st = None; buf.append(c)
            elif c == "\n":
                st = None; buf.append(c)
            else:
                buf.append(" ")
        i += 1
    return "".join(buf).split("\n")


def _eval(expr: str):
    """True/False on QNX, or None if undecidable."""
    e = expr.strip()
    e = re.sub(r"defined\s*\(?\s*(\w+)\s*\)?", lambda m: {True: "1", False: "0", None: "U"}[_def(m.group(1))], e)
    e = re.sub(r"\b[A-Za-z_]\w*\b", "U", e)
    if "U" in e:
        # short-circuit forms that are decidable despite an unknown operand
        if re.fullmatch(r"\s*0\s*&&.*", e) or re.fullmatch(r".*&&\s*0\s*", e):
            return False
        if re.fullmatch(r"\s*1\s*\|\|.*", e) or re.fullmatch(r".*\|\|\s*1\s*", e):
            return True
        return None
    try:
        return bool(eval(e.replace("&&", " and ").replace("||", " or ").replace("!", " not "), {"__builtins__": {}}))
    except Exception:
        return None


def _def(name: str):
    if name in QNX_DEFS:
        return True
    if name in LINUX_ONLY or name in EXTRA_LINUX:
        return False
    return None


def active_lines(lines: list[str]) -> list[tuple[int, str, bool]]:
    """[(lineno, text, certain)] for lines that can compile on QNX. certain=False inside an undecidable #if."""
    out, stack = [], []        # stack entries: [taken_state, parent_active, cond_certain, any_taken]
    def live():
        return all(s["on"] for s in stack)
    def certain():
        return all(s["certain"] for s in stack)
    for no, text in enumerate(lines, 1):
        m = re.match(r"\s*#\s*(if|ifdef|ifndef|elif|else|endif)\b(.*)", text)
        if m:
            d, rest = m.group(1), m.group(2)
            if d in ("if", "ifdef", "ifndef"):
                v = _eval(rest) if d == "if" else (lambda x: x if d == "ifdef" or x is None else not x)(_def(rest.strip().split()[0]) if rest.strip() else None)
                stack.append({"on": v is not False, "certain": v is not None, "taken": v is True})
            elif d == "elif" and stack:
                s = stack[-1]
                v = _eval(rest)
                if s["taken"]:
                    s["on"], s["certain"] = False, True
                else:
                    s["on"], s["certain"], s["taken"] = v is not False, v is not None, v is True
            elif d == "else" and stack:
                s = stack[-1]
                s["on"], s["certain"] = (not s["taken"]) or not s["certain"], True if s["taken"] else s["certain"]
            elif d == "endif" and stack:
                stack.pop()
        if live():
            out.append((no, text, certain()))
    return out


def scan_text(path: str, text: str, only: set[str] | None = None) -> list[dict]:
    is_build = os.path.basename(path) in _BUILD or path.endswith((".mk", ".cmake"))
    lines = text.split("\n") if is_build else clean(text)
    act = [(n, t, True) for n, t in enumerate(lines, 1)] if is_build else active_lines(lines)
    raw = text.split("\n")
    res = []
    for rid, rx, sev, title, why, fix, dom in RULES:
        if only and rid not in only:
            continue
        if (dom == "build") != is_build:
            continue
        r = re.compile(rx)
        for no, t, cert in act:
            if r.search(t):
                res.append({"rule": rid, "file": path, "line": no, "severity": sev, "title": title, "explanation": why, "qnx_fix": fix,
                            "domain": dom, "doc": DOC, "confidence": "high" if cert else "low", "context": "certain" if cert else "conditional",
                            "snippet": raw[no - 1].strip()[:160], "fix_preview": _preview(rid, raw[no - 1]), "verification": "unverified"})
    return res


def _preview(rid, line):
    if rid in SAFE_FIXES:
        rx, rep = SAFE_FIXES[rid]
        new = rx.sub(rep, line)
        if new != line:
            return {"safe": True, "before": line.strip(), "after": new.strip()}
    return None


def scan_path(root: str, linux_macros=()) -> dict:
    EXTRA_LINUX.clear()
    EXTRA_LINUX.update(linux_macros)
    files, findings = 0, []
    paths = [root] if os.path.isfile(root) else [os.path.join(d, f) for d, _, fs in os.walk(root) for f in fs
                                                  if not any(p in (".git", "node_modules", "build") for p in d.split(os.sep))]
    for p in sorted(paths):
        b = os.path.basename(p)
        if os.path.splitext(p)[1] in _CODE_EXT or b in _BUILD or p.endswith((".mk", ".cmake")):
            try:
                findings += scan_text(os.path.relpath(p, root) if os.path.isdir(root) else p, open(p, errors="replace").read())
                files += 1
            except OSError:
                pass
    errs = sum(f["severity"] == "error" for f in findings if f["domain"] == "port" and f["confidence"] == "high")
    score = max(0, 100 - 12 * errs - 3 * sum(f["severity"] == "warning" for f in findings))
    return {"files": files, "findings": findings, "readiness_score": score,
            "rt_hazards": sum(f["domain"] == "rt" for f in findings), "qcc": shutil.which("qcc") is not None,
            "note": "static scan; 'unverified' findings have not been compiled with qcc"}


def verify_with_qcc(finding: dict, arch: str = "gcc_ntox86_64") -> dict:
    """Compile a tiny probe of the offending header/symbol with real qcc. Without qcc: status stays unverified."""
    qcc = shutil.which("qcc")
    if not qcc:
        return {"status": "unverified", "reason": "qcc not found (source the QNX SDP environment)"}
    inc = re.search(r"#\s*include\s*<([^>]+)>", finding.get("snippet", ""))
    body = f"#include <{inc.group(1)}>\nint main(void){{return 0;}}\n" if inc else None
    if not body:
        return {"status": "unverified", "reason": "no compilable probe for this rule"}
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "p.c")
        open(p, "w").write(body)
        r = subprocess.run([qcc, f"-V{arch}", "-c", p, "-o", os.path.join(d, "p.o")], capture_output=True, text=True, timeout=60)
    return {"status": "confirmed-by-qcc" if r.returncode else "not-reproduced", "qcc_exit": r.returncode, "stderr": r.stderr[-300:]}


def apply_safe_fixes(path: str) -> list[dict]:
    """Apply only fixes marked safe (build-flag removals). Returns changes; caller reviews the diff."""
    changed = []
    for f in scan_text(path, open(path).read()):
        pv = f["fix_preview"]
        if pv and pv["safe"]:
            src = open(path).read().split("\n")
            src[f["line"] - 1] = SAFE_FIXES[f["rule"]][0].sub(SAFE_FIXES[f["rule"]][1], src[f["line"] - 1])
            open(path, "w").write("\n".join(src))
            changed.append({"rule": f["rule"], "line": f["line"], "before": pv["before"], "after": pv["after"]})
    return changed


def sarif(res: dict) -> dict:
    lv = {"error": "error", "warning": "warning", "info": "note"}
    return {"version": "2.1.0", "$schema": "https://json.schemastore.org/sarif-2.1.0.json", "runs": [{
        "tool": {"driver": {"name": "twig-port", "rules": [{"id": r[0], "shortDescription": {"text": r[3]}} for r in RULES]}},
        "results": [{"ruleId": f["rule"], "level": lv[f["severity"]], "message": {"text": f"{f['title']}: {f['qnx_fix']}"},
                     "locations": [{"physicalLocation": {"artifactLocation": {"uri": f["file"]}, "region": {"startLine": f["line"]}}}]}
                    for f in res["findings"]]}]}
