"""On-disk cache of per-bird shape work for the local renderer.

A bird's collision runs (render_local.Mask) and its traced outline
(render_labels.outline) depend only on its silhouette in masks.json, yet
building them took ~3 s per render on a Pi Zero W. They are kept here, keyed
by a hash of the silhouette itself (so a new illustration bundle simply adds
entries), in ~/.cache/avian-frame. AVIAN_NO_SHAPE_CACHE disables it. Bump
VERSION when the mask or outline code changes what it produces.
"""
import hashlib
import os
import pickle

import fsutil

VERSION = 1
_store = None
_dirty = False


def path():
    if os.environ.get("AVIAN_NO_SHAPE_CACHE"):
        return None
    base = os.environ.get("AVIAN_NATIVE_CACHE") or os.path.join(os.path.expanduser("~"), ".cache", "avian-frame")
    return os.path.join(base, f"shapes-v{VERSION}.pkl")


def key(rec):
    return hashlib.sha1(f"{rec['w']}x{rec['h']}:{rec['bits']}".encode()).hexdigest()[:20]


def store():
    """The shared {silhouette key: {"runs": ..., "outline": ...}} dict, loaded once."""
    global _store
    if _store is None:
        _store = {}
        p = path()
        if p:
            try:
                with open(p, "rb") as f:          # our own cache file, written by save()
                    data = pickle.load(f)
                if isinstance(data, dict):
                    _store = data
            except (OSError, EOFError, pickle.UnpicklingError, AttributeError, ValueError):
                pass
    return _store


def put(k, field, value):
    global _dirty
    if path() is None:
        return
    store().setdefault(k, {})[field] = value
    _dirty = True


def get(k, field):
    if path() is None:
        return None
    return store().get(k, {}).get(field)


def save():
    global _dirty
    p = path()
    if not _dirty or p is None:
        return
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = f"{p}.{os.getpid()}.tmp"
        with open(tmp, "wb") as f:
            pickle.dump(store(), f, protocol=pickle.HIGHEST_PROTOCOL)
        fsutil.commit(tmp, p)
        _dirty = False
    except OSError:
        pass


def reset():
    """Forget the in-memory copy (tests)."""
    global _store, _dirty
    _store, _dirty = None, False
