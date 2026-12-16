# ADR 0018: Reup sources, lineage and usage confirmation

Status: accepted for R0A-1 (not deployed). Date: 2026-12-01.

## Context

Reup works with videos made elsewhere. Permissions and legal documents are handled by the owner
outside AFFILIO. AFFILIO needs to know where material came from, which sources are in a final, and
that an operator said usage was checked before third-party material leaves.

## Decisions

1. **External sources are their own asset kind and root** (`source`). Nothing that expects footage
   or finals accepts them, scans never walk their folder, and the library never lists them.
2. **Classification is the operator's statement**, set by a trusted import or an editor, audited.
   No rights records, evidence, expiry or reviewers.
3. **Lineage is recorded per final**, as its editor confirmed it, never inferred from a project.
   Equal bytes are recorded by the system and cannot be taken away.
4. **A confirmation covers one final and one lineage fingerprint** (final, source ids, classes).
   Any change of the sources or their classes needs a new one; nothing else does.
5. **One question, asked of the database every time** (`media/usage.py`). It belongs to `media`
   because exports do, and `media` may not import `studio`.
6. **Client material is not publishable in R0**, whoever confirms it.
7. The confirmation is a record of a statement, never proof of permission.

## Consequences

- A final without lineage is treated as today. An edit uploaded without naming its sources cannot
  be recognised unless its bytes equal a source.
- Client finals take the client's workspace and so leave the ordinary library.

## Amendment R0C (2026-12-02)

- Removing a declared source from a final requires a short reason, enforced in
  `media.usage.set_sources` and kept in the audit event. Adding needs none.
- A final uploaded from a Reup project declares the project's sources (or the editor's
  correction of them) at upload start; the project's list is never the lineage itself.

## Amendment (2026-12-16): the confirmation per video is removed

The product owner keeps the proof of usage on paper, outside AFFILIO, for everything posted,
and had the confirmation removed ("remove it altogether"; a switch per organization was
offered and declined). With Autopilot on, 29 approved videos were all left unplanned with
`usage_confirmation_required`.

- `usage_confirmation_required` is never raised: a video made of third-party or unknown
  sources is planned, posted and exported like any other.
- `usage_restricted` (client material) and `usage_lineage_inconsistent` stay as they were, at
  every step that checked before.
- Lineage is still recorded. Confirmations given before are kept and one can still be
  recorded through the API; nothing waits for it and the app no longer asks.
- AFFILIO therefore holds no statement that usage was checked for a given video. That record
  is the owner's, outside the system.
