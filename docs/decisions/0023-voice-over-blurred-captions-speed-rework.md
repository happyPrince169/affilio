# ADR 0023: Voice-over by default, Chinese on-screen text blurred, output speed, rework

Status: accepted (product owner, 2026-12-10; decision 3 extended 2026-12-11). Decisions 1, 2, 4
and 5 deployed 2026-12-10 (`14574f3`); decision 3 as written here is on branch
`studio-blur-regions`. Changes ADR 0020 decision 3 and ADR 0021 decisions 3 and 4 in the points
named below; those documents keep their text as it was written.

## Context

The first videos localized on production (2026-12-10) were watched by the owner. The Vietnamese
voice had replaced the whole original sound, music included; the subtitles were small, and where
the source had Chinese captions burned in, both languages showed at once. A video that came out
with subtitles only could not be made again in any other way.

## Decisions

1. **Three ways to make a Vietnamese version, chosen by the person who asks.**
   - `voiceover` (the default, also for automatic requests on import): the Vietnamese voice is
     laid over the source's own sound, which stays and is made quieter (-16 dB).
   - `dub`: the Vietnamese voice alone; the original sound is removed. This was the only way
     until now (ADR 0021 decision 3).
   - `subtitles`: the original sound as it is, Vietnamese subtitles, no voice made at all.
   Speech is still not separated from music; under a voice-over the whole original is quieter.
2. **Vietnamese subtitles are larger and sit on an opaque plate of one colour** (dark text on
   yellow; 4.6 % of the frame height, 18 characters a line).
3. **Chinese text laid over the source's picture is blurred, and the Vietnamese subtitles go
   where the captions are.** Captions of the speech, titles, labels, notes and disclaimers:
   each is blurred where it is, as a rectangle, while it shows (a place that holds text in
   half the sampled frames or more is blurred all the time). This replaces "never covered,
   blurred" in ADR 0020 decision 3 and ADR 0021 decision 4 for such text (owner, 2026-12-10
   and 2026-12-11, after watching the first results).
   How the places are found, after two ways that failed on production videos (a writer's
   estimate of one strip landed on the black bar of a letterboxed video; its estimate of
   rectangles was off by a tenth of the frame and missed captions at a second height):
   - **A reader on the worker (OCR: PP-OCR through `rapidocr-onnxruntime`, on the CPU, its
     models inside the package) reads frames sampled over the whole video**, one a second up
     to 300, and says what text is where. Only Chinese text counts; a single character seen in
     a frame or two is dropped.
   - **The script writer says what each place is**, from the texts seen there and a few
     frames: `captions`, `text`, or `keep`. It never gives a position.
   - Places are in the source's frame and are carried to the output frame through the crop
     (`fit` or `fill`), a little larger.
   **Not blurred, by the writer's `keep` and by design:** a logo, a watermark, the name or
   handle of a channel, account, studio or platform, a credit, and text that belongs to the
   scene itself. Studio still has no tool whose purpose is to hide those, and text that is not
   Chinese is never a reason to blur. The owner states that the sources carry no logo or
   watermark and that usage rights are settled outside AFFILIO; the rule stays in the code
   either way. The usage confirmation and publishing gates of ADR 0018 are unchanged.
   A placed subtitle block is held inside the picture (4 % from its edges), not inside the
   safe area, because that is where such captions are.
4. **The output may run faster or slower than the source**, 0.75 to 1.5 times, chosen with the
   mode (the screen offers 0.9, 1, 1.1 and 1.25). Picture and sound change together, after
   everything else, so subtitle and voice times are still the source's. A voice line may then
   be heard faster than the 1.3 bound of its own speed-up; the reviewer's note says the speed.
5. **Rework.** A finished Vietnamese version (ready, needs attention, failed or cancelled) can
   be made again with another mode and speed, by an admin. It goes back to the queue as a new
   revision with its own edit and its own final. Finals made before are left alone: a person
   keeps or rejects them. What was heard, written and spoken before is used again where it still
   applies, so a rework costs little or nothing.
6. **Recipe schema version 3, engine `translate-reel@3`**, carries these: `speed`,
   `audio.original_gain_db`, `blur` (a strip; used by one early production recipe only),
   `subtitles.box_colour`, `subtitles.centre_pct`. **Version 4, `translate-reel@4`,** adds
   `blur_rects`: up to 12 rectangles of the output frame, each with the times it is blurred. Versions 1 and 2
   load and render as before and keep their names.

## Consequences

- A script written before this ADR does not say where captions are. Scripts are named anew
  (`SCRIPT_FORMAT = 2`), so reworking an earlier video asks for its script once more (a few
  cents) and speaks the new lines.
- The mix of a voice over the original sound was never rendered before; its command was one
  ffmpeg refuses (a simple filter after a filter graph). It is now one graph, also for version 2.
- Text is found in sampled frames: something shown for less than a second between two samples
  can be missed, and a blur starts and ends within a second of its text. Text in a script the
  reader does not read, or drawn as a picture, is not found. The reviewer sees the result.
- The look costs under a cent a video (measured on three production sources, 2026-12-11) and
  12 to 45 s of the PC's CPU; it is stored and not repeated on a rework.
- A writer that cannot sort the places twice fails the attempt (retried), so a video is never
  handed over with its Chinese text when the look was merely unavailable.
- With `voiceover`, Chinese speech is audible under the Vietnamese voice. That is the intent.
- Migration 0037 adds `studio_localizations.options` and `.revision`; additive, with downgrade.
- A reworked video leaves more than one final for a source in the library until one is rejected.
