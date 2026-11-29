**What this changes, and why:**

- [ ] `python vq.py selftest` passes, and so does `python -m pytest`.
- [ ] New behaviour has a test that fails without it.
- [ ] A new or changed rule cites the learning id that earned it, has cases where
      it must fire and where it must stay quiet, and has been swept against code
      its author did not write.
- [ ] `NOTES.md` is regenerated (`python maintainers/notes_index.py`) if the
      coverage map changed. No learnings file is in the diff: they stay with the
      maintainers.
- [ ] No credential, customer name or namespace name anywhere in the diff.
