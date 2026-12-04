"""Durable file replacement for a frame that loses power without warning.

os.replace() alone is atomic but not durable: after a power cut ext4 can
leave the new name pointing at an empty file, since the data may not have
reached the SD card. commit() flushes the temporary file, renames it over the
target and flushes the directory, so a reader sees either the old file or the
complete new one.
"""
import os


def commit(tmp, dst):
    """Flush tmp to disk and atomically move it to dst."""
    fd = os.open(tmp, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(tmp, dst)
    try:
        dfd = os.open(os.path.dirname(os.path.abspath(dst)), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(dfd)
    except OSError:
        pass
    finally:
        os.close(dfd)
