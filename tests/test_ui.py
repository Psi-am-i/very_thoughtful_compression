"""Drive the real Advanced-settings UI in a DOM and check it does what it says.

The page is loaded exactly as shipped, then the controls are operated the way a
person operates them — type in the box, click the toggle — and the state handed
to the engine is read back. Pairs with tests/test_advanced_labels.py, which takes
that state and proves the engine then behaves as the label promised.

Needs node + jsdom (`cd tests/ui && npm install jsdom`); skipped without them, so
a plain `pytest tests/` on a machine with no node still passes.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

try:
    import pytest
except ModuleNotFoundError:                      # standalone: no pytest available
    class _Stub:                                 # just enough to define the tests
        class mark:
            @staticmethod
            def skipif(cond, reason=""):
                def deco(fn):
                    fn.__skip__ = cond
                    return fn
                return deco
    pytest = _Stub()

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_UI = Path(__file__).resolve().parent / "ui"


def _have_jsdom() -> bool:
    if not shutil.which("node"):
        return False
    r = subprocess.run(["node", "-e", "require('jsdom')"], cwd=_UI,
                       capture_output=True, stdin=subprocess.DEVNULL)
    return r.returncode == 0


@pytest.mark.skipif(not _have_jsdom(), reason="node + jsdom not installed (see tests/ui/README)")
def test_advanced_settings_ui():
    r = subprocess.run(["node", "drive.js"], cwd=_UI, capture_output=True, text=True,
                       stdin=subprocess.DEVNULL, timeout=180)
    assert r.stdout.strip(), f"harness produced nothing:\n{r.stderr[:2000]}"
    out = json.loads(r.stdout)
    assert "fatal" not in out, f"{out['fatal']}: {out.get('errors')}"
    failed = [x for x in out["results"] if not x["ok"]]
    assert not failed, "UI controls not behaving as labelled:\n" + "\n".join(
        f"  {x['name']}: got {x['got']!r}, want {x['want']!r}" for x in failed)
    assert len(out["results"]) >= 40, "harness ran fewer checks than expected"


@pytest.mark.skipif(not _have_jsdom(), reason="node + jsdom not installed (see tests/ui/README)")
def test_parallel_progress_rows():
    """With jobs>1 every file in flight must stay visible.

    A single curName meant the workers overwrote each other: one file showed as
    processing and the rest vanished, while the Stop button was already saying
    "files in flight" (plural).
    """
    r = subprocess.run(["node", "flight.js"], cwd=_UI, capture_output=True, text=True,
                       stdin=subprocess.DEVNULL, timeout=120)
    assert r.stdout.strip(), f"harness produced nothing:\n{r.stderr[:2000]}"
    failed = [x for x in json.loads(r.stdout) if not x["ok"]]
    assert not failed, "parallel progress broken:\n" + "\n".join(
        f"  {x['n']}: got {x['g']!r}, want {x['e']!r}" for x in failed)


@pytest.mark.skipif(not _have_jsdom(), reason="node + jsdom not installed (see tests/ui/README)")
def test_start_when_measured():
    """Armed while a folder is still being measured, the run starts by itself once it
    is — and not when measuring finds nothing to re-encode, or after a cancel."""
    r = subprocess.run(["node", "autostart.js"], cwd=_UI, capture_output=True, text=True,
                       stdin=subprocess.DEVNULL, timeout=120)
    assert r.stdout.strip(), f"harness produced nothing:\n{r.stderr[:2000]}"
    out = json.loads(r.stdout)
    failed = [x for x in out if not x["ok"]]
    assert not failed, "start-when-measured broken:\n" + "\n".join(
        f"  {x['n']}: got {x['g']!r}, want {x['e']!r}" for x in failed)
    assert len(out) == 7


@pytest.mark.skipif(not _have_jsdom(), reason="node + jsdom not installed (see tests/ui/README)")
def test_step_navigation_does_not_strand_you():
    """Going back to change an answer must not disable the question you came from.

    Reported from use: jumping from an unanswered DESTINATION back to QUALITY left
    destination neither done nor current, so it disabled itself and the only way
    forward was re-confirming every question in between.
    """
    r = subprocess.run(["node", "nav.js"], cwd=_UI, capture_output=True, text=True,
                       stdin=subprocess.DEVNULL, timeout=120)
    assert r.stdout.strip(), f"harness produced nothing:\n{r.stderr[:2000]}"
    failed = [x for x in json.loads(r.stdout) if not x["ok"]]
    assert not failed, "step navigation broken:\n" + "\n".join(
        f"  {x['n']}: got {x['g']!r}, want {x['e']!r}" for x in failed)


@pytest.mark.skipif(not _have_jsdom(), reason="node + jsdom not installed (see tests/ui/README)")
def test_frame_size_answer_reaches_the_settings():
    """Committing the FRAME SIZE step must mirror the cap into the settings.

    The run maps `answers.resize` itself, but the tier previews only ever see the
    settings dict — so without the mirror the previews would encode 4K panels for
    a run that is about to write 1080p, and misreport both size and density.
    """
    r = subprocess.run(["node", "frame.js"], cwd=_UI, capture_output=True, text=True,
                       stdin=subprocess.DEVNULL, timeout=120)
    assert r.stdout.strip(), f"harness produced nothing:\n{r.stderr[:2000]}"
    failed = [x for x in json.loads(r.stdout) if not x["ok"]]
    assert not failed, "frame-size wiring broken:\n" + "\n".join(
        f"  {x['n']}: got {x.get('g')!r}, want {x['e']!r}" for x in failed)


@pytest.mark.skipif(not _have_jsdom(), reason="node + jsdom not installed (see tests/ui/README)")
def test_modern_review_opens_on_all_not_a_chosen_number():
    """The review sheet must never open pre-set to a budget.

    How many hours to spend is the user's decision; the sheet exists to show them
    the work and let them reduce it. Opening on "top 25" would read as a
    recommendation — and a budget stored from a previous answer must not creep
    back in as one either.
    """
    r = subprocess.run(["node", "modernsel.js"], cwd=_UI, capture_output=True, text=True,
                       stdin=subprocess.DEVNULL, timeout=120)
    assert r.stdout.strip(), f"harness produced nothing:\n{r.stderr[:2000]}"
    failed = [x for x in json.loads(r.stdout) if not x["ok"]]
    assert not failed, "review sheet pre-selects a budget:\n" + "\n".join(
        f"  {x['n']}: got {x.get('g')!r}, want {x['e']!r}" for x in failed)


@pytest.mark.skipif(not _have_jsdom(), reason="node + jsdom not installed (see tests/ui/README)")
def test_av1_ui_tells_the_truth_about_this_machine():
    """AV1's UI has to change with the machine, and getting it wrong states a
    falsehood rather than looking untidy.

    Three profiles: a Mac (software only — no Apple silicon encodes AV1), a PC
    with a hardware AV1 card, and a machine with neither. The encoder question
    must follow the CHOSEN codec rather than "is there any hardware at all",
    which is what it used to do — pick AV1 on a Mac and Hardware stayed
    selectable while the engine silently ran software.
    """
    r = subprocess.run(["node", "av1.js"], cwd=_UI, capture_output=True, text=True,
                       stdin=subprocess.DEVNULL, timeout=120)
    assert r.stdout.strip(), f"harness produced nothing:\n{r.stderr[:2000]}"
    failed = [x for x in json.loads(r.stdout) if not x.get("ok")]
    assert not failed, "AV1 UI misstates this machine:\n" + "\n".join(
        f"  {x.get('n')}: got {x.get('g')!r}, want {x.get('e')!r}" for x in failed)


@pytest.mark.skipif(not _have_jsdom(), reason="node + jsdom not installed (see tests/ui/README)")
def test_benchmark_section_and_settings_passthrough():
    """The "This machine" section, and the thing it must never do: lose what the
    engine measured. Rates live in the same object as the user's preferences, so a
    save that dropped unknown keys would delete an hour of benchmarking. Python is
    now authoritative for those keys, and this pins the UI half."""
    r = subprocess.run(["node", "bench.js"], cwd=_UI, capture_output=True, text=True,
                       stdin=subprocess.DEVNULL, timeout=120)
    assert r.stdout.strip(), f"harness produced nothing:\n{r.stderr[:2000]}"
    failed = [x for x in json.loads(r.stdout) if not x.get("ok")]
    assert not failed, "benchmark section broken:\n" + "\n".join(
        f"  {x.get('n')}: got {x.get('g')!r}, want {x.get('e')!r}" for x in failed)


@pytest.mark.skipif(not _have_jsdom(), reason="node + jsdom not installed (see tests/ui/README)")
def test_the_first_run_benchmark_offer_asks_once():
    """Offered, never imposed: shown only when nothing has measured this machine,
    suppressed by a real run or an existing benchmark, queued behind the other
    up-front sheets, and recorded on every route out so it cannot nag."""
    r = subprocess.run(["node", "benchoffer.js"], cwd=_UI, capture_output=True, text=True,
                       stdin=subprocess.DEVNULL, timeout=120)
    assert r.stdout.strip(), f"harness produced nothing:\n{r.stderr[:2000]}"
    failed = [x for x in json.loads(r.stdout) if not x.get("ok")]
    assert not failed, "first-run offer broken:\n" + "\n".join(
        f"  {x.get('n')}: got {x.get('g')!r}, want {x.get('e')!r}" for x in failed)


@pytest.mark.skipif(not _have_jsdom(), reason="node + jsdom not installed (see tests/ui/README)")
def test_utilities_mode_refuses_what_it_must_refuse():
    """Utilities driven end to end, on the mock that now speaks the engine's own
    callbacks — so what passes here is what the real engine gets.

    The load-bearing checks are the refusals. A file whose sample index has
    desynchronised can never be armed for a remux (remuxing it destroys the frames
    a repair could still recover, and reports success), a refusal has to read as a
    refusal rather than a failure, and a DRM file — intact, and playable in
    whatever app it belongs to — must never reach the trash flow.
    """
    r = subprocess.run(["node", "utils.js"], cwd=_UI, capture_output=True, text=True,
                       stdin=subprocess.DEVNULL, timeout=180)
    assert r.stdout.strip(), f"harness produced nothing:\n{r.stderr[:2000]}"
    failed = [x for x in json.loads(r.stdout) if not x.get("ok")]
    assert not failed, "Utilities behaving unsafely:\n" + "\n".join(
        f"  {x.get('n')}: got {x.get('g')!r}, want {x.get('e')!r}" for x in failed)


@pytest.mark.skipif(not _have_jsdom(), reason="node + jsdom not installed (see tests/ui/README)")
def test_an_hours_figure_says_how_solid_it_is():
    """Four sources can price a night of encoding, and they are not equally solid.

    Quoting "about 46 hours" off a five-second preview clip in the same words as a
    measured one makes a guess look like a measurement — at the exact moment
    someone decides whether to commit a night to it. The weak source has to say so.
    """
    r = subprocess.run(["node", "estsource.js"], cwd=_UI, capture_output=True, text=True,
                       stdin=subprocess.DEVNULL, timeout=120)
    assert r.stdout.strip(), f"harness produced nothing:\n{r.stderr[:2000]}"
    failed = [x for x in json.loads(r.stdout) if not x["ok"]]
    assert not failed, "an estimate misstates where it came from:\n" + "\n".join(
        f"  {x['n']}: got {x['g']!r}, want {x['e']!r}" for x in failed)


def _run_all():
    # Ask the question directly. When pytest IS installed the decorator is
    # pytest's own and leaves no attribute behind, so relying on the marker ran
    # the harness on a machine with no jsdom and failed the build.
    if not _have_jsdom():
        print("  (node/jsdom not installed — UI harness skipped)")
        return
    fns = [v for k, v in sorted(globals().items())
           if k.startswith("test_") and callable(v)]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"\n{len(fns)} UI test(s) passed.")


if __name__ == "__main__":
    _run_all()


def test_the_interface_can_report_its_own_failures():
    """A JavaScript exception used to be invisible: the window stopped responding,
    the log ended mid-sentence with nothing wrong in it, and the only evidence was
    someone saying "it froze". Most of this app's behaviour lives in the page, so
    that was the largest blind spot in the whole diagnostic story.

    Checks the Python end — which must never itself throw, whatever it is handed —
    and that the bridge installs the three handlers covering what actually goes
    wrong: thrown errors, rejected promises, and console.error.
    """
    from vtc import webapp
    api = webapp.Api.__new__(webapp.Api)
    assert api.log_ui("error", "boom", "stack") == {"ok": True}
    for bad in (None, 12345, {"not": "a string"}, "x" * 50_000):
        assert api.log_ui("error", bad, bad) == {"ok": True}
    assert api.log_ui("nonsense-level", "still fine") == {"ok": True}

    js = webapp._BRIDGE_JS
    for handler in ("addEventListener('error'", "addEventListener('unhandledrejection'",
                    "console.error =", "api.log_ui("):
        assert handler in js, f"the bridge does not install {handler}"


@pytest.mark.skipif(not _have_jsdom(), reason="node + jsdom not installed (see tests/ui/README)")
def test_custom_saving_bar():
    """The SAVING step's Custom option: a percentage box writing ADV.savingCustom,
    clamped 1-90, a hint giving the kept-at figure, and a recap that names it."""
    r = subprocess.run(["node", "saving.js"], cwd=_UI, capture_output=True, text=True,
                       stdin=subprocess.DEVNULL, timeout=120)
    assert r.stdout.strip(), f"harness produced nothing:\n{r.stderr[:2000]}"
    failed = [x for x in json.loads(r.stdout) if not x["ok"]]
    assert not failed, "custom saving broken:\n" + "\n".join(
        f"  {x['n']}: got {x.get('g')!r}, want {x['e']!r}" for x in failed)


@pytest.mark.skipif(not _have_jsdom(), reason="node + jsdom not installed (see tests/ui/README)")
def test_paused_preview_panels_land_on_the_same_frame():
    """A paused position snaps to the CENTRE of the frame it falls in.

    Reported from use: parked exactly on a frame boundary (0.04s, where PV_ANCHOR
    and the frame-step buttons both land), the source panel showed frame 1 while a
    hardware-encoded tier — whose PTS drifts a tick ahead of source on every 4th
    frame — still showed frame 0, so every tier looked softer/brighter than source
    regardless of bitrate. Snapping to the centre keeps every encoder's PTS safely
    inside the same frame.
    """
    r = subprocess.run(["node", "parkframe.js"], cwd=_UI, capture_output=True, text=True,
                       stdin=subprocess.DEVNULL, timeout=120)
    assert r.stdout.strip(), f"harness produced nothing:\n{r.stderr[:2000]}"
    failed = [x for x in json.loads(r.stdout) if not x["ok"]]
    assert not failed, "paused preview frame-parking broken:\n" + "\n".join(
        f"  {x['n']}: got {x.get('g')!r}, want {x['e']!r}" for x in failed)


@pytest.mark.skipif(not _have_jsdom(), reason="node + jsdom not installed (see tests/ui/README)")
def test_previews_follow_the_run_and_flag_left_alone_tiers():
    """Previews take the run's codec and encoder until the user changes them; a tier
    the run would leave alone is marked, and a source below every tier is called out."""
    r = subprocess.run(["node", "preview.js"], cwd=_UI, capture_output=True, text=True,
                       stdin=subprocess.DEVNULL, timeout=120)
    assert r.stdout.strip(), f"harness produced nothing:\n{r.stderr[:2000]}"
    failed = [x for x in json.loads(r.stdout) if not x["ok"]]
    assert not failed, "preview wiring broken:\n" + "\n".join(
        f"  {x['n']}: got {x.get('g')!r}, want {x['e']!r}" for x in failed)
