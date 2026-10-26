"""Resume ledger — skip files already finished under the same settings.

A completed file is recorded as one line::

    <settings-sig> TAB <abspath> TAB <size> TAB <mtime>

The settings signature (from ``RunConfig.settings_signature``) means a re-run
with the SAME tier/codec/options skips done files, while changing any of them
re-evaluates everything. Appends are atomic for short lines, so parallel
workers can share the one file. Mirrors the bash ``ledger_*`` helpers.
"""

from __future__ import annotations

import datetime
import os
from pathlib import Path

from .config import RunConfig


class Ledger:
    """Persistent resume ledger built from a :class:`RunConfig`.

    Disabled (a no-op) when the config disables it or the file cannot be
    written; in that case :meth:`has` always returns ``False`` and
    :meth:`add` does nothing. Neither :meth:`has` nor :meth:`add` ever raise.
    """

    def __init__(self, config: RunConfig) -> None:
        self._signature: str = config.settings_signature()
        # Per-FILE encoder choices can't live in the run-wide signature, so they
        # ride on the individual key instead: a file done in hardware must not
        # count as done once it has been picked out for software.
        self._config = config
        path = config.resolved_ledger_file()
        self._path: Path | None = None
        if path is not None:
            # Mirror the bash "cannot write ledger -> disabled" behavior: try to
            # touch/create the file; if that fails, run as a no-op.
            try:
                with open(path, "a", encoding="utf-8"):
                    pass
                self._path = path
            except OSError:
                self._path = None
        # Trial memory: encodes that ran to the end and were THROWN AWAY by the
        # min-saving gate. The ledger alone could not stop them repeating: its key
        # holds the whole run's settings, so changing any setting (even one that
        # cannot affect the file) made it re-encode — measured 11 Oct, four films
        # fully encoded and discarded twice. A trial is keyed only by what changes
        # that file's output size, and kept beside the ledger.
        self._trials_path: Path | None = (
            self._path.with_name(".vtc_trials.log") if self._path else None)
        self._trials: dict[tuple, list[dict]] | None = None

    @property
    def enabled(self) -> bool:
        """True when the ledger is active (writable and not disabled)."""
        return self._path is not None

    def key(self, path: Path) -> str:
        """Return the ledger line for ``path`` (without a trailing newline).

        Format: ``"{signature}\\t{abspath}\\t{size}\\t{mtime}"``. The abspath is
        the resolved absolute path; size and mtime come from :func:`os.stat`
        (mtime as an int). If the file no longer exists, size 0 / mtime 0 are
        used instead of raising — compute the key while the source still exists.
        """
        abspath = path.resolve()
        try:
            st = os.stat(abspath)
            size = st.st_size
            mtime = int(st.st_mtime)
        except OSError:
            size = 0
            mtime = 0
        sig = self._signature
        if self._config.forces_software(path):
            sig += "|sw"
        return f"{sig}\t{abspath}\t{size}\t{mtime}"

    def has(self, key: str) -> bool:
        """True if ``key`` is present as an exact line in the ledger file.

        Returns ``False`` when disabled or the file is missing; never raises.
        """
        if self._path is None:
            return False
        try:
            with open(self._path, "r", encoding="utf-8") as fh:
                for line in fh:
                    if line.rstrip("\n") == key:
                        return True
        except OSError:
            return False
        return False

    @property
    def path(self) -> Path | None:
        """The ledger file in use, or None when disabled."""
        return self._path

    def count(self) -> int:
        """How many files the history holds, at ANY settings signature.

        Deliberately signature-blind: the "clear history" button in the UI wipes
        the whole file, so the number beside it must count the whole file too.
        """
        if self._path is None:
            return 0
        try:
            with open(self._path, "r", encoding="utf-8") as fh:
                return sum(1 for line in fh if line.strip())
        except OSError:
            return 0

    def clear(self) -> int:
        """Empty the history. Returns how many entries were removed (0 on failure)."""
        n = self.count()
        if self._path is None:
            return 0
        try:
            with open(self._path, "w", encoding="utf-8"):
                pass
        except OSError:
            return 0
        if self._trials_path is not None and self._trials_path.exists():
            try:
                with open(self._trials_path, "w", encoding="utf-8"):
                    pass
            except OSError:
                pass
        self._trials = None
        return n

    def entries(self) -> list[dict]:
        """Every well-formed line, parsed: ``{"sig", "path", "size", "mtime"}``.

        At ANY settings signature, like :meth:`count`. Malformed lines are skipped,
        not raised on. Empty when disabled or unreadable.
        """
        if self._path is None:
            return []
        out = []
        try:
            with open(self._path, "r", encoding="utf-8") as fh:
                for line in fh:
                    parts = line.rstrip("\n").split("\t")
                    if len(parts) != 4:
                        continue
                    sig, p, size, mtime = parts
                    try:
                        out.append({"sig": sig, "path": p, "size": int(size), "mtime": int(mtime)})
                    except ValueError:
                        continue
        except OSError:
            return []
        return out

    def forget(self, paths: set[str]) -> int:
        """Remove every line for any of ``paths`` (at any signature). Returns how
        many lines went.

        Rewrites the file: written beside the ledger, then renamed over it, so a
        failure part-way leaves the old history intact. The temporary file must sit
        in the SAME directory — a rename from the system temp dir onto a network
        share is a cross-device move and fails. Unlike :meth:`add` this raises
        ``OSError``: a silently failed edit would read as a successful one. Must not
        run while a run is appending, or the rewrite loses the new lines.
        """
        if self._path is None or not paths:
            return 0
        with open(self._path, "r", encoding="utf-8") as fh:
            lines = fh.readlines()
        keep = []
        for line in lines:
            parts = line.rstrip("\n").split("\t")
            if len(parts) == 4 and parts[1] in paths:
                continue
            keep.append(line)
        removed = len(lines) - len(keep)
        self._forget_trials(paths)           # even when the file has no ledger line
        if not removed:
            return 0
        tmp = self._path.with_name(self._path.name + f".tmp{os.getpid()}")
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.writelines(keep)
            os.replace(tmp, self._path)
        finally:
            if tmp.exists():
                tmp.unlink()
        return removed

    def _forget_trials(self, paths: set[str]) -> None:
        """Forgetting a file forgets its trials too, so the next run really does
        try it again — what the Forget button promises."""
        tp = self._trials_path
        if tp is None or not tp.exists():
            return
        with open(tp, "r", encoding="utf-8") as fh:
            lines = fh.readlines()
        keep = [ln for ln in lines if ln.split("\t", 1)[0] not in paths]
        if len(keep) != len(lines):
            tmp = tp.with_name(tp.name + f".tmp{os.getpid()}")
            try:
                with open(tmp, "w", encoding="utf-8") as fh:
                    fh.writelines(keep)
                os.replace(tmp, tp)
            finally:
                if tmp.exists():
                    tmp.unlink()
        self._trials = None

    # ── trial memory ─────────────────────────────────────────────────────────
    def trial_key(self, path: Path) -> tuple | None:
        """(abspath, size, mtime, settings-that-shape-the-output), or None if the
        file cannot be stat'ed. The settings are those that change what an encode of
        THIS file weighs: codec, hardware or software, audio policy, frame cap."""
        try:
            abspath = path.resolve()
            st = os.stat(abspath)
        except OSError:
            return None
        c = self._config
        hw = "sw" if (not c.hardware or c.forces_software(path)) else "hw"
        shape = f"{c.out_codec.value}|{hw}|aud-{c.audio_policy.value}|cap{c.max_short_edge}"
        return (str(abspath), st.st_size, int(st.st_mtime), shape)

    def _load_trials(self) -> dict:
        if self._trials is None:
            self._trials = {}
            if self._trials_path is not None:
                try:
                    with open(self._trials_path, "r", encoding="utf-8") as fh:
                        for line in fh:
                            p = line.rstrip("\n").split("\t")
                            if len(p) != 8:
                                continue
                            try:
                                k = (p[0], int(p[1]), int(p[2]), p[3])
                                self._trials.setdefault(k, []).append(
                                    {"target": int(p[4]), "out": int(p[5]),
                                     "src": int(p[6]), "date": p[7]})
                            except ValueError:
                                continue
                except OSError:
                    pass
        return self._trials

    def trial_would_keep(self, path: Path) -> bool:
        """True if an encode of `path` was thrown away that today's settings would keep.

        Such a file is in the ledger as settled, but only because of a bar that has
        since moved (a looser saving answer, or the result margin added 26 Oct), so
        it has to be looked at again. Stats the file only when it has a trial at all.
        """
        if self._path is None:
            return False
        trials = self._load_trials()
        if not trials:
            return False
        try:
            abspath = str(path.resolve())
        except OSError:
            return False
        if not any(k[0] == abspath for k in trials):
            return False
        k = self.trial_key(path)
        return any(t["src"] and t["out"] / t["src"] <= self._config.keep_ratio
                   for t in trials.get(k, []))

    def trial_says_skip(self, path: Path, target_kbps: int) -> dict | None:
        """The earlier trial that settles this encode in advance, or None to encode.

        Settled only when the same file (size + mtime), shaped the same way, was
        already encoded at a target no higher than this one (2% slack) and still came
        out too big to KEEP under today's settings (`keep_ratio`). A lower target (a
        tighter tier) or a looser saving answer could clear the bar, so those encode
        again.
        """
        if self._path is None or target_kbps <= 0:
            return None
        k = self.trial_key(path)
        if k is None:
            return None
        for t in self._load_trials().get(k, []):
            ratio = t["out"] / t["src"] if t["src"] else 0.0
            if target_kbps * 1.02 >= t["target"] and ratio > self._config.keep_ratio:
                return t
        return None

    def trial_add(self, path: Path, target_kbps: int, out_bytes: int, src_bytes: int) -> None:
        """Record an encode the min-saving gate threw away. Never raises."""
        if self._trials_path is None:
            return
        k = self.trial_key(path)
        if k is None:
            return
        date = datetime.date.today().isoformat()
        try:
            with open(self._trials_path, "a", encoding="utf-8") as fh:
                fh.write("\t".join([k[0], str(k[1]), str(k[2]), k[3], str(target_kbps),
                                     str(out_bytes), str(src_bytes), date]) + "\n")
        except OSError:
            return
        self._load_trials().setdefault(k, []).append(
            {"target": target_kbps, "out": out_bytes, "src": src_bytes, "date": date})

    def add(self, key: str) -> None:
        """Append ``key`` (plus a newline) to the ledger file.

        No-op when disabled. Never raises; append is atomic for short lines so
        parallel workers can safely share the one file.
        """
        if self._path is None:
            return
        try:
            with open(self._path, "a", encoding="utf-8") as fh:
                fh.write(key + "\n")
        except OSError:
            pass
