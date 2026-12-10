# ADR 0020: Studio edit recipes, AI voice and cloud media providers

Status: accepted for S1.0 (local, not deployed). Date: 2026-12-07. Decision 3 is changed for
captions of the speech by ADR 0023 (2026-12-10); the text below is as it was written.

## Context

Studio V1 turns a Reup source into a Vietnamese video: transcription, translation, subtitles,
crop, optional Vietnamese speech, optional music, render, checks, hand-off as a final. The first
case is a Douyin source the owner may use; other platforms and languages follow.

Two earlier decisions touch this:

- `docs/milestones/R3-studio-design.md` (2026-11-29) chose **text and music only, no AI voice**
  for R3 product videos, and listed AI voice under "considered and not used" as "not yet".
- ADR 0019 says AFFILIO does not remove watermarks or alter the source file.

## Decisions (product owner, 2026-12-07)

1. **AI-generated Vietnamese speech and voice replacement are allowed** in Studio V1 edits.
   This replaces the 2026-11-29 choice for edits made with recipes. That choice stays in the R3
   document as it was written; the R3 story-video plan it belonged to is not changed by this ADR.
2. **Cloud providers for transcription, translation and speech are permitted** for source
   material the owner may use. Each is a configured adapter behind an interface with a mock, its
   key a `SecretStr` in `Settings`, its cost recorded per call. No media leaves AFFILIO in S1.0:
   that milestone has no provider at all.
3. **Cropping is composition.** A recipe may fit, fill or choose a rectangle to reach an aspect
   ratio. Studio has no tool whose purpose is to remove or hide a watermark, logo or credit, and
   none is to be added without a new decision. Burned-in subtitles in a source are handled by
   layout (keeping the whole picture, placing our text elsewhere), never by automatically
   covering, blurring or inpainting. Sources stay read-only and unaltered (ADR 0019).
4. **Provenance and gates are unchanged.** Lineage per final, usage confirmation, client
   material not publishable (ADR 0018), approval and the publishing gates apply to a Studio
   render exactly as to an uploaded final. Studio will record a render's sources itself.
5. **An edit is a recipe plus content.** The recipe is a JSON document that selects bounded
   parameters of an engine fixed in this repository (`translate-reel@1`). It holds no code,
   command, filter text or path. Unknown fields, engines and schema versions are refused.
6. **Recipes are immutable and named by content**: the SHA-256 of the canonical JSON with every
   default written out. A change is a new recipe. The same recipe, inputs and ffmpeg build give
   the same command, and the same bytes.
7. **AI may choose parameters, never behaviour.** A model's proposal passes the same validation
   as a person's. Encoding numbers live in output profiles in code; a recipe names a profile.
   Changing what the engine does is a commit and, when results change, a new engine version, so
   older renders can still be told apart.
8. **Words are content, not recipe.** The subtitle track (language, timed cues) is validated and
   versioned on its own, so translating again or correcting a line does not change the recipe.

## Consequences

- Engine behaviour is pinned by golden files (`apps/api/tests/golden/studio_recipes`); changing
  one is a visible, reviewed diff.
- Subtitle text cannot carry ASS override codes, and nothing free-form from a recipe reaches the
  ffmpeg command line.
- Safe-area floors (top 8 %, bottom 12 %, sides 4 %) cannot be lowered by a recipe.
- A new schema version needs an explicit migration in `recipes.load_recipe`; stored recipes are
  never rewritten.
- Synthetic voice may need the platform's AI-content label when published. That belongs to the
  milestone that adds speech, not to S1.0.
- Voice replacement that keeps a source's music needs source separation; cloning a real
  person's voice needs that person's consent. Neither is decided here.
