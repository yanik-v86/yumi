# Streaming ASR — handoff

This document describes the partial ("streaming") recognition path that shows Yumi's
words while the user is still speaking. It is written for the next agent or person who
continues the work: what the pieces are, the exact contract between them, the settings
that drive it, how each engine behaves, and what is still rough.

## Goal

After the wake name, the phrase ear used to stay silent until `phrase_tail_ms` of quiet
ended, then decode the whole tape and only then show the text. With streaming on, the
browser panel shows the running reading *during* the phrase. Her desktop bubble does not:
it never shows the user's words, so she does not appear to repeat after the user. The
final reading is unchanged: it still arrives after the silence, so the half-made words
never become the command Yumi acts on.

## Hard rule

The user's phrase never reaches her bubble or TTS. `Brain.hearing_partial()` updates only
`Brain.hearing` (the panel's "hearing" line); `Brain.bubble` stays her own reply. Do not
reintroduce a `kind='hearing'` bubble, a `pop()`, or a voice request from a partial.

## Architecture

```
stt_daemon.py                 Ears / senses                 Brain / panel
─────────────                 ────────────                  ─────────────
partial decoder  ───────────▶ Ears.hearing  ──────────────▶ Brain.hearing_partial()
      │                          │                              │
      │  GET /hearing (poll)     │  snapshot                     └─▶ SSE 'hearing' (panel only)
      ◀──────────────────────────┘                                    │
                                                              webpanel status → voice page
```

- **`stt_daemon.py`** owns the microphone and the decoder. While a phrase is in flight it
  keeps the latest partial text and exposes it through a small HTTP endpoint (the same
  threading server the existing `/listen`, `/wake` and status routes use). The daemon
  reads its knobs from `~/.config/yumi/settings.json` directly, so a panel change takes
  effect on the next phrase without a restart.
- **`GET /hearing`** returns the current partial snapshot. Polling it (rather than a push
  from the daemon) keeps the existing single-request-per-call contract: the app asks, the
  daemon answers, and a slow or busy daemon never blocks the GTK loop.
- **`Ears.hearing`** is the daemon-side state (read by the app as a snapshot): the last
  text, whether it is final, the selected live reader and which reader produced the text.
  `senses.py` polls `/hearing` while the ears are open and forwards new snapshots.
- **`Brain.hearing_partial(text, final=False, engine='', source='')`** is the single sink.
  It normalizes whitespace and stores the state on `Brain.hearing` / `Brain.hearing_at`.
  It never touches `Brain.bubble`: partial words exist for the panel only, so the user's
  phrase cannot echo in her desktop speech bubble. A `final` call just marks the state
  done; an empty text with `final` is still a valid "phrase over" state.
- **SSE `hearing` event** carries the same snapshot to the browser panel. The voice page
  subscribes and draws the running text; a `final` event clears or freezes it.

The partial words are deliberately **not** part of her bubble. They only update the
panel state, so neither typing an answer nor the mind thinking can expose the user's
phrase on the desktop, and a normal reply is never overwritten by it. This is the
guard against echo: she must not look like she repeats the user's words.

## Exact contract

`GET /hearing` (daemon → app):

```json
{
  "ok": true,
  "gen": 3,
  "text": "включи свет в",
  "final": false,
  "engine": "nemotron",
  "source": "nemotron",
  "at": 12345.678
}
```

- `text` — the best partial reading so far, already whitespace-normalized. Empty string
  means "nothing readable yet"; it is not an error.
- `final` — `true` once the phrase has ended and this is the settled reading. The app uses
  it to stop refreshing and let the bubble expire. It does not mean the command has been
  executed.
- `gen` — a per–phrase generation. A late poll with an older `gen` is ignored, so a stale
  partial cannot overwrite the next phrase.
- `engine` — the selected live reader (`nemotron`, `gigaam` or `vosk`). Empty when unknown.
- `source` — which reader produced this particular text (`vosk`, `nemotron`, `gigaam`).
  It can differ from `engine`: the instant Vosk draft is published first, then the engine's
  own reading supersedes it. The final snapshot synthesized by `ears.py` has `source: ''`.
- `at` — `time.monotonic()` seconds on the daemon's clock, so the app can age a snapshot
  without mixing wall clocks.

The poll is cheap and idempotent. If streaming is off, the endpoint still answers with the
last final text (or an empty snapshot); the app simply does not open a partial bubble.

`Brain.hearing_partial(text, final=False, engine='', source='')` (app → UI):

- returns `True` when it changed the bubble, `False` when it declined (no text yet, or a
  reply is in progress);
- never raises on empty text;
- keeps the final bubble visible for about 2 s so it can be read;
- does not append anything to the chat history or the mind context — the final command
  path still sends exactly one reading.

## Settings

All three live in `yumi/config.py` `DEFAULT_SETTINGS`, are placed in the **ears** section
of the panel schema, and are read by the daemon from `settings.json`:

| Key | Default | Type | Range | Meaning |
| --- | --- | --- | --- | --- |
| `stt_stream` | `true` | switch | — | Show the words while the phrase is still being spoken. Off = only the final reading. |
| `stt_stream_engine` | `'auto'` | select | `auto`, `nemotron`, `gigaam`, `vosk` | Who produces the partials. `auto` follows `stt_engine`; `whisper` maps to the Vosk draft because whisper has no streaming mode. |
| `stt_partial_interval_ms` | `300` | number | 100–1000, step 50 | How often the partial reading is refreshed. Lower feels livelier and costs more CPU. |

The panel catalog (`yumi/webpanel/catalog.py`) maps every key to the `ears` section, adds
`CHOICES`, bilingual `CHOICE_LABELS`, `TITLES` and `HINTS`, and `coerce()` validates
`stt_stream_engine` against `CHOICES` with a lowercase normalization. `stt_stream` uses the
normal boolean coercion (`'true'` → `True`); `stt_partial_interval_ms` uses the integer
branch and its `RANGES` clamp.

UI strings in `yumi/config.py` (`UI['en']`, `UI['ru']`): `stt_stream`,
`stt_stream_engine`, `stt_partial_interval_ms`, and the choice labels `se_auto`,
`se_nemotron`, `se_gigaam`, `se_vosk`.

## Engine behavior

- **Nemotron 3.5 ASR Streaming 0.6b** — a true streaming transducer. The partial is the
  decoder's current hypothesis over a **fixed 560 ms window**, so it grows word by word
  with a small, constant lag. This is the closest to "live typing" and the recommended
  engine when its model is installed (`tools/nemotron_setup.sh`).
- **GigaAM-v4** — the shipped model is an **offline ONNX graph**, not a chunked streaming
  encoder. Partial results are therefore *snapshots*: every `stt_partial_interval_ms` the
  daemon re-decodes the audio collected so far and replaces the previous text. Expect the
  text to jump and correct itself rather than appear smoothly. It is still valuable for
  Russian and under music/noise, and its partials match its final reading.
- **Vosk** — a cheap draft that is always available (the wake ear already needs it). It
  is fast and low-memory but less accurate; useful as the `auto` fallback for whisper and
  as a live preview on weak machines.
- **Whisper** — no streaming mode. `auto` maps it to the Vosk draft for partials while the
  final phrase is still read by whisper. An explicit `nemotron`/`gigaam` choice is honored
  even when `stt_engine` is whisper, for users who want a different preview ear.

Partials never reach the command matcher or the mind on their own: the authoritative text
still comes from the end-of-phrase path. When the phrase ear itself is Nemotron, the live
stream already holds the finished phrase, so its drained result is used as the final
reading and the tape is not decoded a second time — that is what keeps the final about
0.3 s after the silence. For GigaAM (snapshot preview, offline graph) and for a preview
engine chosen explicitly over a different phrase ear, the selected phrase ear still reads
the finished tape as before.

## Self-mute and generation rules

Streaming must not make Yumi hear herself:

- While her own voice sounds and `stt_selfmute` is on, the ears are closed, so no partials
  are produced from her reply. The same applies to the echo canceller path
  (`stt_echo`).
- Partial words never create a bubble on the desktop: `Brain.hearing_partial()` only
  updates `Brain.hearing` for the panel, so the user's own words cannot overwrite her
  answer or appear as her speech. `hearing_clear()` may still drop a leftover
  `kind='hearing'` bubble from older state, but new partials never produce one.
- A `final` snapshot does **not** trigger the mind or the command matcher. Execution stays
  on the existing final path, so a partial can never run a command on its own.
- Each spoken phrase is one generation: the daemon clears the partial state when a new
  phrase starts or when the previous one is finalized, so a late poll cannot resurrect an
  old text.

## Tests

- `tests/test_webpanel.py` checks the schema: `stt_stream` is a `switch` in `ears`,
  `stt_stream_engine` is a `select` with exactly `['auto', 'nemotron', 'gigaam', 'vosk']`,
  `stt_partial_interval_ms` is a number clamped to 100–1000 with step 50, and
  `validate_settings_patch({'stt_stream': 'true'})` returns `{'stt_stream': True}`.
- The panel test also keeps the invariant that every `DEFAULT_SETTINGS` key appears in the
  schema, so a missing catalog entry fails the suite.

Run:

```sh
python3 tests/test_webpanel.py        # standalone script, not pytest-collected
python3 -m pytest tests/test_stt_stream.py -q
```

`tests/test_stt_stream.py` covers `resolve_engine`, the fake Nemotron/GigaAM streams and
the generation rules of `Ears.hearing_*`. The full suite is `python3 -m pytest tests/ -q`.

## Known limitations

- **GigaAM partials are re-decoded snapshots, not a stream.** They cost a full decode per
  interval and may visibly rewrite themselves. Do not describe them as chunked streaming.
- **Whisper cannot stream.** With `auto` + whisper the preview is Vosk, which may disagree
  with the final whisper reading.
- **Fixed 560 ms window for Nemotron.** The lag is constant; lowering
  `stt_partial_interval_ms` refreshes the display more often but does not shorten the
  acoustic window.
- **CPU cost.** A small interval with a heavy engine (GigaAM re-decodes) competes with the
  final decode and the wake ear. 300 ms is the default balance; raise it on weak machines.
- **No partials while she speaks.** Self-mute and the reply-in-progress guard intentionally
  suppress them; this is not a bug.
- **No execution from partials.** The command still runs from the final reading only, so a
  wrong partial does not act — it only looks wrong for a moment.
