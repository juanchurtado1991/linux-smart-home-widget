"""Crash-safe file writes."""
import json
import os
import tempfile


def write_text(path, text, mode=None):
    """Replaces path in one step: readers (and a power cut) only ever see the old
    or the new content, never a half-written file. Keeps the file's current
    permissions unless mode is given; new files default to 0644."""
    path = os.path.realpath(path)
    if mode is None:
        try:
            mode = os.stat(path).st_mode & 0o777
        except FileNotFoundError:
            mode = 0o644
    # mkstemp creates it 0600, so secrets are never readable by others meanwhile
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def write_json(path, data, indent=None, mode=None):
    write_text(path, json.dumps(data, indent=indent), mode)
