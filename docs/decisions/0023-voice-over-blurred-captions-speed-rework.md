# ADR 0023: Voice-over by default, source captions blurred under the Vietnamese subtitles, output speed, rework

Status: accepted (product owner, 2026-12-10). Implemented locally on branch
`studio-voiceover-rework`; not deployed. Changes ADR 0020 decision 3 and ADR 0021 decisions 3
and 4 in the points named below; those documents keep their text as it was written.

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
3. **Where the source has Chinese captions of its speech burned in, that strip of the picture
   is blurred for the whole video and the Vietnamese subtitles are placed over it.** The script
   writer, which already sees a few frames, says where the captions are (top and bottom, in
   percent of the frame's height); the strip, a little taller, is cut out, blurred and laid
   back, and the subtitles sit in its middle. This replaces "never covered, blurred" in ADR
   0020 decision 3 and ADR 0021 decision 4 **for captions of the speech only**, because they
   are replaced by their translation. A placed block is held inside the picture (4 % from its
   edges), not inside the safe area, because that is where such captions are.
   **Not changed, and asked for and declined on the same day:** Studio has no tool to blur,
   hide or remove a watermark, logo or credit of the source. Those say whose video it is;
   hiding them is not translation. Titles and stickers ("overlay") are still only reported.
   Should this be wanted for sources the organization owns or is licensed to alter, it needs
   its own decision and a gate on the source's recorded usage rights (ADR 0018).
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
   `audio.original_gain_db`, `blur` (the strip), `subtitles.box_colour`, `subtitles.centre_pct`. Versions 1 and 2
   load and render as before and keep their names.

## Consequences

- A script written before this ADR does not say where captions are. Scripts are named anew
  (`SCRIPT_FORMAT = 2`), so reworking an earlier video asks for its script once more (a few
  cents) and speaks the new lines.
- The mix of a voice over the original sound was never rendered before; its command was one
  ffmpeg refuses (a simple filter after a filter graph). It is now one graph, also for version 2.
- The strip is where the writer saw captions in three frames. Captions that move, or a wrong
  estimate, leave them partly visible: the reviewer sees it and can rework or reject.
- With `voiceover`, Chinese speech is audible under the Vietnamese voice. That is the intent.
- Migration 0037 adds `studio_localizations.options` and `.revision`; additive, with downgrade.
- A reworked video leaves more than one final for a source in the library until one is rejected.
