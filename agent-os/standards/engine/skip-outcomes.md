# Skip Outcomes

`decide()` returns `(mode, skip_outcome, target_kbps)` with **exactly one** of
mode/outcome set. A skip is always a named `Outcome`, never a bare `False`.

The reason decides what the *next* run does, not just what the report says:

```python
# DEFER_MODERN is the one outcome that is NOT a settled answer — the file
# qualified, this run's budget was spent.
if ledger.enabled and skip_outcome is not Outcome.DEFER_MODERN:
    ledger.add(lkey)
```

- A ledgered outcome is a settled answer: the file is not re-examined under the
  same settings signature. An unledgered one is re-offered next run.
- A deferred outcome is never *worded* as a skip. `DEFER_MODERN` reads "queued
  for a later run" (GUI), "QUEUE bloated — waiting for a later run's budget"
  (CLI), "queued: bloated, outside this run's budget" (report).
- A new skip case gets a **new `Outcome` member** — never reuse a near-enough
  existing one. Adding it means deciding explicitly whether it is settled or
  deferred.
