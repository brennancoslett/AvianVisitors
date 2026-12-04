"""Load native/framefast.c, compiling it on first use.

The local renderer's hottest loops (label scoring and packer collisions) run
~50x faster in C on a Pi Zero W. This builds the extension with the system C
compiler into ~/.cache/avian-frame (keyed by the source and Python ABI, so an
update rebuilds it) and imports it. `fast` is None when it can't - no
compiler or Python headers, or AVIAN_NO_NATIVE set - and the renderer uses its
pure-Python versions, which give identical results.
"""
import hashlib
import importlib.util
import os
import shlex
import subprocess
import sys
import sysconfig

import fsutil

HERE = os.path.dirname(os.path.abspath(__file__))
SOURCE = os.path.join(HERE, "native", "framefast.c")
# -ffp-contract=off: never fuse a*b+c into one fma. GCC does that by default in
# GNU C mode wherever the target has fma (e.g. x86-64-v3), rounding once where
# Python rounds twice, which made layouts differ in the last bit.
CFLAGS = ["-O2", "-shared", "-fPIC", "-std=gnu99", "-ffp-contract=off"]


def _compile(lib, cache, suffix):
    """Build SOURCE into lib; True on success. Removes builds of older sources."""
    include = sysconfig.get_paths().get("include", "")
    if not os.path.exists(os.path.join(include, "Python.h")):
        return False
    cc = shlex.split(sysconfig.get_config_var("CC") or "cc")
    os.makedirs(cache, exist_ok=True)
    tmp = f"{lib}.{os.getpid()}.tmp"
    cmd = cc + CFLAGS + [f"-I{include}", SOURCE, "-o", tmp, "-lm"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    except (OSError, subprocess.SubprocessError):
        r = None
    if r is None or r.returncode != 0:
        if r is not None and r.stderr:
            print(f"native renderer build failed; using Python:\n{r.stderr[-2000:]}", file=sys.stderr)
        try:
            os.unlink(tmp)
        except OSError:
            pass
        return False
    fsutil.commit(tmp, lib)
    for old in os.listdir(cache):            # earlier builds of other source versions
        if old.startswith("framefast-") and old.endswith(suffix) and old != os.path.basename(lib):
            try:
                os.unlink(os.path.join(cache, old))
            except OSError:
                pass
    return True


def _build_and_load():
    if os.environ.get("AVIAN_NO_NATIVE"):
        return None
    try:
        with open(SOURCE, "rb") as f:
            src = f.read()
    except OSError:
        return None
    suffix = sysconfig.get_config_var("EXT_SUFFIX") or ".so"
    tag = hashlib.sha256(src + suffix.encode() + sys.version.encode() + " ".join(CFLAGS).encode()).hexdigest()[:12]
    cache = os.environ.get("AVIAN_NATIVE_CACHE") or os.path.join(os.path.expanduser("~"), ".cache", "avian-frame")
    lib = os.path.join(cache, f"framefast-{tag}{suffix}")
    for attempt in (1, 2):
        if not os.path.exists(lib) and not _compile(lib, cache, suffix):
            return None
        try:
            spec = importlib.util.spec_from_file_location("framefast", lib)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod
        except Exception as e:                  # e.g. truncated by a power cut: rebuild once
            print(f"native renderer unavailable ({e}); "
                  f"{'rebuilding' if attempt == 1 else 'using Python'}", file=sys.stderr)
            try:
                os.unlink(lib)
            except OSError:
                pass
    return None


fast = _build_and_load()
