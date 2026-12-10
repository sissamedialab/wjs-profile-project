## 2026-12-02 — EO AC cleanup carries dismissals over and deletes the personal rows
**What:** `cleanup_eo_attention_conditions` (`ac_service.cleanup_personal_eo_acs`) now deletes the old per-person EO rows in any status, instead of resolving the active and dismissed ones. Before deleting, it carries a personal dismissal over to the shared EO system user row. The function returns an `EOCleanupResult` with both counts, and the command prints both.
**Why:** this follows Matteo's review of !1670, agreed with Maite and Marco. In the old cleanup, an AC dismissed by EO1 but not by EO2 came back active for everyone, which would undo a deliberate action at deploy time. Resolved per-person copies would also keep cluttering the per-article AC page.
**Decisions:**
- **Most recent dismisser wins.** When several EO people dismissed the same AC, the shared row records the latest `updated_at` as `dismissed_by`.
- **Mixed state:** if anyone dismissed it, the shared row becomes dismissed.
- **Shared row already dismissed:** it keeps its own dismisser.
- **Shared row resolved:** left alone, because the condition has ended.
- **Role check kept.** A row produced by the person's current role is theirs, dismissal included, so it is neither deleted nor carried over. Matteo allowed dropping the check, since EO "should never" hold another role, but it costs little and deletion makes a mistake costlier.
- **Already-resolved per-person rows are deleted too**, so the per-article page shows each EO AC once.
- **One transaction.** It uses `select_for_update(of=("self",))`, because Postgres refuses FOR UPDATE on the nullable side of the `select_related` join. This also closes the "not atomic" point parked earlier.
- **Still a manual command with `--dry-run`**, not a migration. The migration question in note 84134 is still unanswered.
- **Spec:** an addendum to D5 records the change; the original text stays as history.
**Considered & dropped:**
- Earliest dismisser: the latest one is the most relevant to EO now.
- Resolving instead of deleting: Matteo's preference, and the rows have no audit value.
**Follow-ups:**
- The MR description still says "resolves" in Required actions and still mentions the !1649 merge order (!1649 is now closed, and specs#3447 was added as a main issue). Update it when posting is allowed.
- Deploy to t2 for Maite's tests: dry run first, then the real run.
**Refs:**
- !1670 notes 84613 and 84614
- wjs/wjs-help#207, specs#3447
- Previous entry: artifacts/activity-log/2026-11-26-eo-acs-owned-only-by-the-eo-system-user.md
