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
