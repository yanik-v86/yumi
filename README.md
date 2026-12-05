<div align="center">

# Yumi

**A sleepy pixel-art moth girl who lives at the bottom of your screen.**

She hides under the edge while you work, pops out when you need her, keeps your recent files,
runs timers, picks colors, converts files, takes your wallpaper's colors, and naps when you
are away.

<img src="docs/hero.gif" alt="Yumi popping out from the bottom of a desktop, opening her round menu, starting a timer and being petted" width="800">

English · [Русский](README.ru.md)

</div>

---

## What she can do

![Her round menu, a timer, recent files, converting a dropped file, the color picker, napping in Do Not Disturb, petting and the settings](docs/features.png)

- **Lives at the bottom edge.** While she hides, a tiny moth flutters where she sleeps. Touch it
  (or press your hotkey) and she pops out.
- **Round menu.** Click her: Recent, Shelf, Pipette, Timer, Joke, Do Not Disturb, Settings, plus buttons
  of your own. Rearrange them, switch them off or add new ones in Settings → Buttons.
- **Recent files and a shelf.** A box lands under her and your latest files spill out. Click to
  open, drag a card into any app, keep favourites on her shelf.
- **Convert and compress.** Drop files on her: PNG ↔ JPG ↔ WebP, video → MP4 / WebM / GIF / MP3,
  audio → MP3 / OGG / FLAC…, or make them smaller. Progress shows above her head.
- **Timer.** Scroll on her to set it, click the digits to type the time. A soft bell plays twice
  when it ends.
- **Color picker.** Click anywhere on the screen; the hex code is copied and kept in her history.
- **Do Not Disturb.** She naps in a blanket and switches your notification daemon to DND
  (KDE Plasma, swaync, mako, dunst).
- **Takes your wallpaper's colors** (hair, eyes, clothes, wings, her bubbles) and changes with it.
- **Feels alive.** Her eyes follow the pointer, she blushes when you pet her head (sparkles
  trail your pointer), reacts to the
  charger, Wi-Fi, downloads, screenshots and music, dozes off when you are away, and reminds you
  to drink water if you ask her to.
- **Seasonal outfits** with hats she made holes in for her antennae.
- **Several screens.** Carry her over to another one.
- **Her voice.** Her words type out with little 8-bit blips, like a game character talking
  (Settings → Sound → Voice: volume or off) — or she can speak out loud with a real offline
  voice ([Silero](https://github.com/snakers4/silero-models), see "Her real voice" below).
- **She listens and answers.** The mic button on her ring: a local offline Vosk hears your
  phrase (the microphone is picked in the settings), a local Ollama answers it (the model is
  picked in the settings), she says the answer
  out loud — see "She listens and answers" below. She also wakes to her name: say «Yumi» and
  she is listening at once. Ask «what time is it» or «what's the weather» and she answers
  herself: the clock is always at hand, and the weather is one small peek at [wttr.in](https://wttr.in)
  (with a place name she looks there instead of out of her own window). The weather comes
  for today («юми погода в ялте»), for tomorrow («юми погода на завтра в ялте») and for
  the whole week («юми погода на неделю»); tomorrow and the week she peeks at
  [Open-Meteo](https://open-meteo.com). Her own city can be written into
  `~/.config/yumi/settings.json` as `"weather_city": "Yalta"` — then «юми погода» looks
  there (the default is «Anapa», while `""` looks wherever the computer stands).
  Today she says it out in full: «weather in <city> now 7 degrees, clear. Today from +6 to +11°C.
  Rain starts at 11:00 and ends by 12:00» — the bubble keeps the digits, her voice says the
  hours as words; in Russian the same line reads «погода в <город> сейчас
  плюс 7 градусов, ясно. Сегодня от +6 до +11°C. Дождь начнется в одиннадцать часов ...».
  Tomorrow and the week stay as before («Tomorrow, Yalta: ...» / «Завтра, Ялта: ...»).
  Ask «кто играет» or «что за трек» («who plays», «what's playing») and she names the artist
  and the track that is sounding — from any MPRIS player (vlc, spotify, a browser) or her own library.
  Say «Юми, лайк» ("Yumi, like") and she adds the playing track to favorites.
  Say «включи песню …», «включи что-нибудь» or «включи исполнителя …» and she finds it and plays it:
  from Jellyfin when you are home, from her own folders when you are not.
- English and Russian, picked from your system language.
- **Browser panel** — open Yumi in your browser and manage her from any tab on your computer: settings, buttons, music, memory, notes, files, voice and more. See “The browser panel” below. <kbd>yumi --web</kbd>

<img src="docs/colors.png" alt="Yumi on teal, rose, amber and blue wallpapers, recolored to each" width="100%">

<img src="docs/outfits.png" alt="Her everyday look and the Halloween, New Year, Valentine's Day and March 8 outfits" width="100%">

## Where she lives

Yumi needs a Wayland compositor with **wlr-layer-shell**, or an X11 session with a compositor:

| Works | Not yet |
| --- | --- |
| sway, Hyprland, niri, river, Wayfire, labwc, KDE Plasma 6, COSMIC, other wlroots-based ones; X11 with compositing on (Xfce, Cinnamon, MATE, i3 / bspwm / Openbox + picom) | GNOME (Mutter has no layer-shell), Windows, macOS |

Everything except the window itself is optional: when a tool is missing she simply does not do
that one thing, and the settings say "not available yet" where it matters.

## Install

### 1. Dependencies

| Distro | Command |
| --- | --- |
| Arch, CachyOS, EndeavourOS | `sudo pacman -S --needed python-gobject python-cairo gtk4 gtk4-layer-shell` |
| Void | `sudo xbps-install -S python3-gobject python3-cairo gtk4 gtk4-layer-shell` |
| Fedora | `sudo dnf install python3-gobject python3-cairo gtk4 gtk4-layer-shell` |
| openSUSE Tumbleweed | `sudo zypper in python3-gobject python3-gobject-cairo typelib-1_0-Gtk-4_0 typelib-1_0-Gtk4LayerShell-1_0` |
| NixOS | no step needed, see below (`nix run github:lamex30/yumi`) |
| Debian 13+, Ubuntu (when the package exists) | `sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-4.0 gir1.2-gtk4layershell-1.0` |

Optional, for the extras (install what you like):

| Tool | For |
| --- | --- |
| `ffmpeg` | converting and compressing video, audio and GIFs |
| `imagemagick`, `pngquant`, `oxipng`, `jpegoptim` | converting and compressing images |
| `hyprpicker`, or `grim` + `slurp` | the color picker on wlroots compositors (KDE and COSMIC use the desktop portal) |
| `wl-clipboard` | copying picked colors (falls back to GTK's clipboard) |
| `swayidle` | dozing off when you are away |
| `playerctl` | reacting to music |
| `networkmanager` (`nmcli`) | Wi-Fi reactions |
| `swaync`, `mako` or `dunst` | Do Not Disturb (KDE Plasma needs nothing extra) |
| `pipewire` (`pw-play`), `paplay`, `aplay` or `ffplay` | the timer bell |
| `tools/tts_setup.sh` (a venv with torch, ~450 MB) | her real voice: a local Silero TTS |
| `tools/stt_setup.sh` (a small venv with vosk) | her ears: local speech recognition |
| `tools/speaker_setup.sh` (3D-Speaker inside the ears venv) | telling the participants' voices apart |
| `tools/intents_setup.sh` (a ~20 MB model off the releases page, or a venv with torch to teach one anew) | her tiny mind for the voice commands: the rephrasings the sayings miss |

### 2. Yumi herself

```sh
git clone https://github.com/lamex30/yumi
cd yumi
./install.sh          # into ~/.local; for everyone: sudo PREFIX=/usr/local ./install.sh
yumi
```

You can also run her straight from the folder: `./bin/yumi`. Packagers: `PREFIX=/usr DESTDIR="$pkgdir" ./install.sh`; there is a `PKGBUILD` and a
Void `template` in [`packaging/`](packaging).

### Remove her completely

```sh
yumi --quit                                      # stop her if she is running
./install.sh --uninstall                         # program (same PREFIX as when installing; sudo for /usr/local)
rm -rf ~/.config/yumi ~/.local/state/yumi        # settings, buttons, saved state, log
```

**NixOS:** `nix run github:lamex30/yumi` tries her out; to install, add the flake as an input and
put `inputs.yumi.packages.${system}.default` in `environment.systemPackages` (or use
`overlays.default` for `pkgs.yumi-moth`). The dependencies and gtk4-layer-shell are wired in. On an older NixOS, add
`inputs.yumi.inputs.nixpkgs.follows = "nixpkgs";` so she uses the same libraries as your system.

### 3. Start her with your session and give her a hotkey

`yumi` starts her in the background: you can close the terminal, she stays. `yumi --toggle` pops
her out, hides her, or in Do Not Disturb opens her menu. Other flags: `--pipette`, `--recent`, `--sleep` (Do Not
Disturb), `--home`, `--monitor`, `--quit`, and `--foreground` to keep her attached to the
terminal (handy for debugging). `yumi --ask "какая погода"` types a phrase into her ears
instead of the microphone: she answers with her voice and bubble as usual.

<details open>
<summary><b>sway</b> (<code>~/.config/sway/config</code>)</summary>

```
exec yumi
bindsym $mod+z exec yumi --toggle
bindsym $mod+p exec yumi --pipette
```
</details>

<details>
<summary><b>Hyprland</b> (<code>~/.config/hypr/hyprland.conf</code>)</summary>

```
exec-once = yumi
bind = SUPER, Z, exec, yumi --toggle
bind = SUPER, P, exec, yumi --pipette
```
</details>

<details>
<summary><b>niri</b> (<code>~/.config/niri/config.kdl</code>)</summary>

```kdl
spawn-at-startup "yumi"
binds {
    Mod+Z { spawn "yumi" "--toggle"; }
    Mod+P { spawn "yumi" "--pipette"; }
}
```
</details>

<details>
<summary><b>river</b> (<code>~/.config/river/init</code>)</summary>

```sh
riverctl spawn yumi
riverctl map normal Super Z spawn 'yumi --toggle'
riverctl map normal Super P spawn 'yumi --pipette'
```
</details>

<details>
<summary><b>Wayfire</b>, <b>labwc</b></summary>

Wayfire: `[autostart] yumi = yumi` and a `[command]` binding to `yumi --toggle`.
labwc: add `yumi &` to `~/.config/labwc/autostart` and a `<keybind>` running `yumi --toggle` in
`rc.xml`.
</details>

<details>
<summary><b>KDE Plasma</b>, <b>COSMIC</b></summary>

Add **Yumi** to the autostart apps in the system settings, then add a custom shortcut that runs
`yumi --toggle`.
</details>

## Using her

| Do | She does |
| --- | --- |
| Hover the moth | pops out; the moth hides behind her |
| Click her | a round menu: Recent, Shelf, Pipette, Timer, Joke, DND, Settings |
| Recent / Shelf | a box lands under her, files spill out next to it |
| Click a card / drag it out | opens it / drops it into any app |
| Drag a card onto her, or right-click it | Open, Convert, Compress, Keep on shelf |
| Drop files on her (or on the moth) | asks what to do: convert, compress, keep on the shelf |
| Scroll over her | sets a timer; it starts a moment after you stop scrolling |
| Click the timer digits | type the time: digits overwrite under the cursor, Enter applies, Esc cancels |
| Press and hold, then drag | picks her up by the scruff |
| Let go near the bottom edge | she hides there, anywhere along the edge |
| Let go anywhere else | she floats there, flapping, until you move her |
| Middle-click her (or Settings → Her → Stay out) | she stops hiding; again to let her hide |
| Double-click her | she goes back to the bottom-right corner |
| Stroke her head (move the pointer back and forth over it) | she blushes; hearts, sparkles behind the pointer |
| DND | Do Not Disturb on; she naps in a blanket and stays quiet. Hover or use her and she half-opens her eyes, DND stays on. Wake is in her menu |

Settings come in groups: **Her** (stay out, system reactions, idle chatter, facts in chatter,
napping when you are away, health breaks every 20 / 30 / 45 / 60 min: water, eyes, stretch), **Sound** (her
voice volume, the timer sound: her bell or any audio file), **Her ears** (microphone, hearing
accuracy, wake on «Yumi»), **Look** (wallpaper colors or a
color by hand, outfit, which screen she lives on) and **Language**. The first-run tour can be
replayed from there too. The ears also have a quick **Ears** toggle on her ring, a row in the
main menu and a chip in the browser panel's top bar — the same switch as «Wake on «Yumi»».

### The internal clock

Yumi has one shared time service (`yumi/clock.py`) — not to be confused with
her scroll timer: `Brain.timer` draws the digits and plays the bell, while the
clock just calls other subsystems' jobs on time. There is one tick:
`App.frame()` → `Brain.update()` → `Clock.tick()`, with no extra
`GLib.timeout_add`. The clock can `defer`, `skip`, pause and cancel jobs; repeats
never stack up, and a job more than 15 minutes late is reported as missed
instead of firing in the past. Jobs with `persist=True` survive a restart in
`~/.local/state/yumi/clock-jobs.json`.

Any consumer can attach a job without touching the core:

```python
clock.register('my_task', handler)
clock.schedule('my_task', in_s=120, owner='health', payload={'cup': 1}, persist=True)
```

The clock knows nothing about phrases or the panel: what to say and do is the
consumer handler's business. A `reminders_tick` job checks due reminders every
minute by running the command of the user intent with the same id in its own
folder (edit it on the «My phrases» page); no systemd timer is needed. Status
is in `/api/status` →
`runtime.clock` and on a read-only dashboard card; GTK shows the same as a line
in the main menu. There is no job editor in either UI — it is an internal
service. See [`docs/handoff-internal-clock.md`](docs/handoff-internal-clock.md).

## Her colors

She takes the hue of your wallpaper and changes when it changes. She finds it by herself in:

- **wallpaper daemons:** awww / swww, swaybg, hyprpaper, wpaperd;
- **configs:** waypaper, azote, KDE Plasma, COSMIC, pywal's cache;
- **a palette file** your own theming script writes: `~/.config/yumi/palette.json`, either just
  `{"hue": 0.47}` (0…1) or a full palette with `bg`, `surface`, `fg`, `accent`… for her bubbles too.
  A `~/.config/pastel-rice/palette.json` is read as well.

If nothing is found, *Wallpaper colors* says "not available yet" and you pick a color by hand in
the settings.

## Her own buttons

**Settings → Buttons** opens the editor right on her ring. Drag a button to move it. Built-in buttons
have a switch and cannot be deleted (Settings has no switch either: it can only move). Your own buttons
have a minus; click one to edit it. A hollow circle with a plus is a free place that adds a new one
(command, name, an icon from the list or your own picture).

Your buttons live in `~/.config/yumi/actions.json`, which you can also edit by hand; `icon` is a name
from the list or an absolute path to a picture:

```json
[
  {"label": "Terminal", "label_ru": "Терминал", "icon": "gear", "command": "foot"},
  {"label": "Play / pause", "label_ru": "Пауза", "icon": "play", "command": "playerctl play-pause"}
]
```

Commands run with `sh -c`.

### Voice commands

A button may carry the words that summon it by voice — no code, no mind, she answers at once:
`"phrases"` are whole sayings («открой терминал», «open terminal»), `"keywords"` are the one
words that are enough («терминал», «консоль» — any one of them), and `"speak"` is what she says
as she runs it. The ears' slips are forgiven («терминай» is still the terminal); a «не» in the
phrase («не открывай терминал») is the opposite of a wish. Toggle: **Settings → Her mind →
Voice commands**.

```json
[
  {"label": "Terminal", "label_ru": "Терминал", "icon": "gear", "command": "foot",
   "phrases": ["открой терминал", "запусти консоль", "open terminal"],
   "keywords": ["терминал", "консоль", "terminal"],
   "speak": "Открываю терминал"}
]
```

A button may also carry a `"url"` with `{query}` in it — a search: the words said beside the
trigger fill it in and the browser opens at the address («найди в интернете котиков» searches
for котиков). The verbs and the polite words («найди», «пожалуйста», «в»...) are not the
subject; the trigger said alone («найди в интернете» with nothing after) does not fire, and a
keyword-triggered search wants a search verb in the phrase — «что происходит в интернете» is
somebody talking, not a wish. `"speak"` may carry `{query}` too.

When no saying matches, a tiny local mind gets one look at the phrase: a small classifier
(`tools/intents_setup.sh` teaches it on the sayings of the corpus and of your own buttons and
puts a ~30 MB ONNX model into `~/.local/share/yumi/intents`; onnxruntime alone at
run time, the wordpiece is pure Python, no torch) answers with a button and a probability — a
sure answer (≥ 0.85, above the «just talk» chance and close enough to the class's center) runs the command, a shy one falls to the chat as before. The sayings'
rules always answer first; the mind only hears what they missed, so «открой консольку» and
«врубь музыку» work even when they are not written anywhere. Toggle: **Settings → Her mind →
Intents mind**.

```json
[
  {"label": "Search", "label_ru": "Поиск", "icon": "search",
   "command": "xdg-open https://yandex.ru", "url": "https://yandex.ru/search/?text={query}",
   "phrases": ["найди в интернете", "поищи в интернете", "search the web", "google"],
   "keywords": ["погугли", "интернет", "internet"],
   "speak": "Ищу {query}"}
]
```

### Your own intents

The **My phrases** page (`#/user-intents`) creates, edits, deletes, imports and exports your own
rules. The card's **Test** button finds the phrase and **runs** the intent exactly as if it had
been spoken — bubble, voice and command included. The separate **Match?** check only shows a
match and never executes anything. The toggle is **Settings → Her mind → My own intents**. The
rules live in `~/.config/yumi/user-intents/<id>/intent.json`, one file per rule; `index.json`
keeps `version`, `revision` and the order. Each rule has its own folder: keep scripts beside
`intent.json` — its command runs in that folder, so a relative path is enough. The old single
`user_intents.json` is moved into folders on the first read, with a copy left as
`user_intents.json.migrated`. One rule file can be edited by hand:

```json
{
  "id": "lights_on",
  "name": "Lights on",
  "enabled": true,
  "phrases": ["включи свет", "lights on"],
  "keywords": ["свет", "лампа"],
  "action": {"type": "command", "value": "python3 lights.py on"},
  "speak": "Включаю свет",
  "capture": false,
  "voice_answer": true,
  "bubble_answer": true,
  "bubble_limit": 1000,
  "priority": 10,
  "requires_confirmation": true
}
```

`action.type` is `command`, `url` (only `http://` or `https://`) or `say` (only `speak` is said;
`action.value` is used when `speak` is empty). `requires_confirmation` defaults to `true` for
commands and `false` for urls and sayings. A command with `"capture": true` runs off-thread and
answers with its stdout: `{stdout}` in `speak` is replaced by that output, and the result appears
in Yumi's bubble and in her normal voice (no output — she says there is no answer). The panel
offers this as **Use the command output** with independent **Voice separately** and **Bubble
separately** switches (`voice_answer` / `bubble_answer`, both `true` by default). `voice_text`
and `bubble_text` give each channel its own template instead of the shared `speak`: a separate
template uses `{stdout}` when it wants the output, and without the marker it is spoken literally
(e.g. a short announcement while the full news stays in the bubble). `bubble_limit` clips the
bubble to `1000` characters by default (`100..4000`); a `{stdout}` voice line gets the whole
answer up to `4000` unless a separate literal line replaces it.
With both switches off the command just runs silently. `revision` in `index.json` protects edits
made in the panel from being overwritten by an open editor or a hand edit. Rules are ordinary
`nlu` sayings — no ONNX retraining and no restart are needed for a new phrase. They are matched
**after** the built-in skills and the buttons from `actions.json`, so a button wins a contested
phrase. There is no GTK editor: Yumi only runs the rules; the panel and `intent.json` are the two
places to edit them. The desktop menu has a **Require a signature for official bundles** switch
(Settings → Browser panel) and a **My phrases in the browser** shortcut to `#/user-intents`;
the repository URL and the signing keys are text fields, so they live only on that page, like
the Jellyfin addresses.

**Import/export is a ZIP**, not a JSON document. The archive holds `manifest.json`,
`intents/index.json`, one `intents/<id>/intent.json` per rule and **every other file** beside it
(your scripts, their permission bits included). The manifest lists SHA-256 and size for each file;
import rejects a bad path, a bad hash or an unknown file before touching the live store. A local
archive is unsigned. Official bundles may carry `manifest.sig`: a detached Ed25519 signature over
the canonical manifest, verified against the public keys in **Settings → Her mind → Trusted
signature keys** (`user_intents_trusted_keys`, `key_id:base64_key` lines). Verification needs the
optional `cryptography` package; without it, signed remote bundles are refused.

For future official packs, set **Official intent repository** (`user_intents_repo_url`) to the
HTTPS address of `index.json`. The **Official bundles** block on **My phrases** lists the catalog,
checks `index.sig` and each ZIP's signature/SHA-256, then merges an explicitly installed bundle
into your rules without deleting them. **Require a signature** is on by default for remote data;
local ZIPs stay usable without keys. Nothing is downloaded until you refresh the catalog, and no
command is executed during import — rules run only on a matching spoken phrase.

#### Action journal for your intents

The block on **My phrases** writes events to a private
`~/.local/state/yumi/user-intents.log` (JSONL, mode `0600`). Levels are cumulative:
`off` (default), `error`, `result`, `action`, `match`, `trace`; the same `intents_log_level`
setting lives in **Settings → Her mind** and cycles in Yumi's GTK menu (**Action log**).
Records of one run share a `run_id`, while a command or URL is **never** stored — only its
hash and length. The heard phrase and command output go to separate fields only with the
explicit `intents_log_include_text` opt-in, and enabling it is noted in the panel audit.
The panel filters lines by rule and stage, refreshes and clears the journal (clearing needs
CSRF), and the **Intents** tab on the **Logs** page reads the same file. New lines arrive as
the `intents_log` SSE event instead of polling.

### Structured commands

A button can describe itself a little more precisely. All of these fields are optional, so an
old `actions.json` keeps working unchanged — the same fields are editable on the ring and in the
browser panel's **Buttons** page:

- `"id"` — a stable name for the log and the panel (`"intent": "open_terminal"` in `/api/status`).
  Without one she falls back to `custom:<command>`.
- `"priority"` — a small whole number (−100..100). It only breaks a tie between two equally good
  matches: a whole saying (score 1.00) still beats any keyword (0.80) no matter the priority.
- `"requires_confirmation": true` — she repeats «Run it?» and waits for your next word: «да» /
  «yes» runs it, «нет» / «no» cancels, «стоп» drops the waiting command. The browser panel has the
  same two buttons on the **Buttons** page (or `POST /api/nlu/confirm` with `{"ok": true}`).
- `"entities": {"volume": true, "time": true, "date": true}` — the values she picks out of the
  phrase: `volume` (a level — «громкость половина» → `50`, a step — «тише» → `-10`), `time`
  («утром» → `08:00`) and `date` («завтра» → tomorrow's ISO date). Their normal values, along
  with `{query}`, can be written into `"speak"` and `"url"` as `{volume}`, `{time}`, `{date}`.
  Only the reply and the address are filled this way — a command is never built from heard words.

```json
[
  {"label": "Reminder", "label_ru": "Напоминание", "icon": "clock",
   "command": "notify-send Напоминание",
   "phrases": ["напомни завтра вечером"],
   "speak": "Напомню {date} в {time}",
   "entities": {"date": true, "time": true},
   "id": "remind_tomorrow", "priority": 2, "requires_confirmation": true}
]
```

**Settings → Her mind → Command confidence line** (`nlu_confidence`, 0.5–1.0, default 0.6) is
the cut-off: a keyword or a misheard word scored below it is left to the chat instead of running
a command. At `1.0` only whole sayings fire. It applies to the tiny mind too, and it is read on
every phrase, so the browser panel changes it live.

## Outfits

Settings → Look → Outfit: **auto** follows the calendar (Halloween Oct 24 – Nov 2, New Year Dec 15 –
Jan 10, Valentine's Day Feb 12–15, March 8 Mar 6–9), or pick one, or **none**.

An outfit is a folder in `sprites/outfits/<name>/`. Any PNG with the same path and size as a
normal sprite (`body.png`, `held/held0.png`, `sit/body0.png`, `hover/n0.png`…) replaces it.
`outfit.json` adds the rest:

```json
{
  "name": "Halloween",
  "hat": {"img": "hat.png", "front": "hat_front.png", "x": 13, "y": -32},
  "overlays": [{"img": "pumpkin.png", "anchor": "foot", "side": "left", "dx": -6, "dy": 0}],
  "fliers": {"img": "bat.png", "fw": 24, "frames": 2, "count": 3},
  "keep": ["#e8792a"]
}
```

`hat` is drawn under her antennae and `front` (the lips of the antenna slits) over them; `x`, `y`
are relative to her body. `keep` lists colors that stay the same on any wallpaper (a red sweater,
unlike her hair).

## Her real voice

Besides the 8-bit blips she can speak out loud, fully offline: a local
[Silero](https://github.com/snakers4/silero-models) TTS on your own machine (Russian speakers
`kseniya`, `baya`, `xenia`…, English `en_0`…, picked by the language of the line). It needs
Python 3.10–3.13 and ~450 MB of disk, lives in its own venv and touches nothing else:

```sh
./tools/tts_setup.sh
```

Then in Yumi: **Settings → Sound → Voice type → Real**. The first line takes a moment while the
voices warm up in the background; after that she answers at once, and her lines are cached in
`~/.cache/yumi/tts`. Make her higher and cuter in `~/.config/yumi/tts.json`:

```json
{"ru_speaker": "kseniya", "en_speaker": "en_0", "pitch": 1.15}
```

The Russian voice is Silero `v5_6_ru` (it hears questions and exclamations); if it says something
you like less, write `"ru_model": "v4_ru"` into the same `tts.json` and restart the voice — both
models sit in the cache side by side, so no re-download.

`pitch` is 1.0 as recorded, 1.2 a proper squeak. After editing the file, restart the voice:
`pkill -f yumi/tts_daemon.py`. Without the setup she simply keeps her blips.

The same profile is now editable without the file: **Settings → Sound → Real voice** shows the
Russian and English speakers, the Russian model and the pitch; the browser panel has the same
controls on **Ears & voice → 3. Voice**. Changing a voice restarts the TTS daemon once (a few
seconds), and the panel's **Listen to the voice** button plays a sample even while her usual
voice is still the 8-bit blips. `tts.json` remains the source of truth: a manual edit is picked
up on the next start.

There is also an **“English as Russian sounds”** toggle: when it is on, Latin words are
transliterated to rough Russian phonetics before TTS and spoken with the Russian voice,
which helps with mixed phrases like `OpenCode` or `Good morning`.

She puts the stress on the wrong syllable? Fix it in `~/.config/yumi/stress.json`: a word and
the stressed vowel with a `+` after it. The file is re-read for every phrase, no restart needed:

```json
{"торты": "т+орты", "звонит": "звон+ит", "договора": "догов+ора"}
```

A small starter set is there out of the box — add your own words: a `+`-marked word is spoken
with your stress, and her built-in accentor leaves such words alone.

## She listens and answers

The mic button on her ring (**Listen**) makes her hear you: click it, say a phrase, click again to
stop waiting. The speech is recognized fully offline: a local
[faster-whisper](https://github.com/SYSTRAN/faster-whisper) (a small whisper on the CPU) reads the
phrase, and a local [Vosk](https://github.com/alphacep/vosk-api) tells her where the phrase ends
(and waits for her name, see "Юми, ..."). Both models download themselves on the first listens —
the small vosk one (~45 MB, Russian and English) and the small whisper one (~460 MB, it
understands far better than its size suggests).
What she hears shows in her bubble, then a local [Ollama](https://ollama.com) answers (by default
`lakomoor/vikhr-llama-3.2-1b-instruct:1b`); she repeats the answer in her bubble and with her voice
(see "Her real voice" above — with Silero she speaks Russian aloud). Her appearance, the first
words and the first sound now happen together: no empty bubble and no silent mouth while the mind
thinks and the voice is prepared. She remembers her last five turns until you quit her.
To set the ears up:

```sh
./tools/stt_setup.sh
```

vosk and faster-whisper go into their own small venv; the microphone is read with whatever the
desktop has (`parecord`, `pw-record` or `arecord`). If several microphones are around, she listens to the one you pick: **Settings → Her ears →
Microphone** — the list comes from your desktop, with «auto» keeping the desktop's own choice.
If she hears you wrong, there is a sharper ear: **Settings → Her ears → Hearing accuracy →
Sharp** — the whisper model grows to `large-v3` (~3 GB, downloaded once on the first listen)
and vosk brings its big Russian model too; both understand speech noticeably better than the
small ones, the price is memory and a longer first listen. How far the ears reach: **Settings →
Her ears → Ear range** (Close / Normal / Across the room) — it is the noise gate's threshold, it
decides whose speech counts as a voice. «Close» cuts a quiet voice from the other end
of the room (a whisper by the screen is gone too), «Across the room» lets even a quiet
one pass. The real range lives in the microphone itself: the input slider in the sound
settings and the mic's directivity matter more than any gate. The answer model is picked
in **Settings → Her mind → Answer model**, right after **Mind provider** and before
"Think before answering"; the dropdown lists only the models saved for the active
provider. GTK only switches between records that already exist. The provider list,
addresses and keys are edited in
the web panel on the **Providers** page (`#/providers`): records with the `ollama` dialect
(native `/api/tags` and `/api/chat`) and the `openai` dialect (`/models` and
`/chat/completions` with an `Authorization` header) can be added without changing code.
Keys live only in `~/.config/yumi/llm_keys.json` (mode `0600`), never in `settings.json`,
API replies or logs. The embedding address is a separate `embed_url` setting and does not
follow the chat provider. Selecting another provider resets the model to that record's
`default_model`; old addresses and keys are moved over by a one-shot migration on the
first start. The provider's model list is refreshed with "Update models" on the
**Providers** page; in Settings you can only pick from that saved list, with no extra
labels above the fields. The panel never sends the key or address back.

A **fallback model** can be picked on the same **Providers** page, from the records already
added there (`chat_fallback_provider` / `chat_fallback_model`, or just the built-in selector in
**Settings → Her mind**). Empty provider means "no fallback". The main model starts at once;
if it stays silent for **Fallback delay** (1.2 s by default), the second model joins and the
first real token wins — both for the voice and the web chat. The losing request is closed.
Optional **instant short replies** (`chat_quick`, **off by default**) answer exact
greetings/acknowledgements without a model request. Enable them in **Settings → Her mind**
(or GTK's **Her mind → Instant short replies**), and add/edit/delete the phrases on the
new **Quick replies** page — they live in SQLite (same file as the diary), not in code.
When enabled, they are spoken through the normal answer path, so no model reply follows.
The panel shows the last provider health. If the main model went silent on the last request, Yumi remembers
that for 10 s and sends the next phrase **straight to the fallback** — no extra health
probe, no waiting. Tool/command routing
(actions.json, your own intents) still happens in `brain` before any model call. A slow
memory lookup gives up after `embed_timeout` (0.6 s) and uses the light hashed recall
instead, so the diary never holds up an answer.

**Sassy 18+**
and the other mind parameters are edited both in the panel under **Settings** and in GTK
under **Settings → Her mind**; providers themselves are still created and edited only in the
panel (`#/providers`). The mode turns her into a foul-mouthed street-smart brat
(off by default): she swears, roasts dumb questions and still helps with the real ones.
The mode's lines go into her diary tagged, and so do the jokes: ask for four jokes in a
row and she snaps back with a line her mind makes up — «you're not my stand-up comic».
Switch the mode off and every line of it, jokes included, is wiped from the diary.
The system prompt and other prompts (jokes, note summaries, memory, music name normalization)
can be edited in the web panel: **Settings → Prompts** (or in `~/.config/yumi/settings.json`,
keys `prompt_*`). An empty value restores the built-in default.
When a Russian-spoken name is not in the library («рамштайн сан»), she asks her mind for the
cover spelling and searches again («Rammstein Sonne»); if the chosen provider is silent, a
local model supplies the name. The examples are appended to the prompt automatically.
**Settings → Her ears → Ears diary** — while it is on, she writes everything she hears into
`/tmp/yumi`: the sound into `ears-*.wav` files (no bigger than 10 MB and ten minutes each,
only the five freshest stay on the shelf) and the heard phrases into `recogn.txt`, one
«time - phrase» per line (the freshest thousand, the old ones fade). It runs in its own
quiet thread: the mic button and the wake word go on as usual. Mind that `/tmp` lives in
memory on many systems, and five 10 MB files are ~50 MB.

The sound is cleaned before the models: a high-pass (hum goes), a noise gate whose floor follows
the room (his fans and hiss die), and a voice detector (`webrtcvad`, installed by
`stt_setup.sh`, works without too) that hears where a phrase really ends — the tape of it goes
to whisper whole. On PipeWire or
PulseAudio there is also webrtc echo cancellation (best effort, `pactl` loads
`module-echo-cancel` over the chosen mic): her own voice played into the echo-cancel sink
is subtracted from what her ears hear, so she never hears herself. There is a second, system-free
way too (`stt_selfmute: true`, on by default): while her voice sounds, her ears simply close —
no canceller, no virtual devices, no changes to the sound system at all, she cannot hear her own
line with the plain mic either. If you would rather keep the sound system untouched, set
`stt_echo: false` in `~/.config/yumi/settings.json` and the canceller never loads.

There is also a second reader: **Nemotron 3.5 ASR Streaming 0.6b** from NVIDIA (the same model
family the Handy dictation app listens with) — a streaming transducer about 650 MB on disk, ru
and en among its 40 locales, noticeably quicker than whisper on the CPU:

```sh
./tools/nemotron_setup.sh    # sherpa-onnx + the model, both into the ears venv
```

and then `"stt_engine": "nemotron"` in `~/.config/yumi/settings.json` (also **Settings →
Her ears → Ear for phrases**). The Nemotron ear then reads the phrase after the name first,
and whisper is its fallback: it is loaded only when the streaming ear is silent or fails, and
it reads the same tape a second time. It can go entirely:
`rm -rf ~/.local/share/yumi/stt/whisper` frees ~3.4 GB, and `stt_setup.sh` stops installing
faster-whisper once the settings name the nemotron ear (vosk then stands alone if the ear ever
fails). The wake-word judge uses it too.

A third reader is **GigaAM-v4** (RNN-T, 238M params), a Russian/English model that stays much
steadier when music or noise covers the voice: in `tools/gigaam_bench.py` on synthetic noisy
speech its WER was ~0.66 vs ~1.22 for whisper small and ~1.06 for vosk, at ~0.1–0.2 s rather
than 4 s. It is exported to ONNX once, from a pinned revision (`9fe3ebf`), and Yumi's venv
never sees torch:

```sh
./tools/gigaam_setup.sh    # onnxruntime + sentencepiece and ~0.9 GB in stt/gigaam/full
```

The script can also install everything from scratch: it creates a throwaway CPU-torch venv,
downloads the model from Hugging Face and exports ONNX — see `docs/gigaam-setup.md`.
`YUMI_GIGA_EXPORT_PY` points at a Python with torch/transformers (the Recog venv next to the
project by default). Then `"stt_engine": "gigaam"` is available in **Settings → Her ears →
Ear for phrases** as well. GigaAM reads Russian only; `stt_beam`, `stt_hotwords` and
`stt_size` do not apply. The selected engine reads and verifies the tape; if it is missing or
silent, vosk rereads the same tape instead of silently substituting another big STT. To repeat
the A/B on your own recordings, run
`~/.local/share/yumi/stt/bin/python tools/gigaam_bench.py --data <dir with wav + manifest.tsv>`.

Whisper and Nemotron search with a width set by `stt_beam` (5 by default, **Settings → Her ears →
Reading width**): whisper's `beam_size` and Nemotron's `max_active_paths`. Greedy decoding is
fast but may turn a rare word into «бапушки» instead of «Пушкин». Vosk's stop ear still reads
every phrase, but **only for local commands** — music, notes, stop words and the acquaintance
command. The chat model gets one reading: the primary one. A system note listing both ears
used to go into the prompt, and the model started talking about «first/second ear» instead of
answering (old replies like that can still be found in the diary). That note and its
`stt_crosscheck` setting are gone: the answer is about your words, not about her ears.
`stt_size` only changes whisper's model: Nemotron brings its own fixed model and GigaAM
ignores the size. `stt_beam` applies to whisper and Nemotron, not to GigaAM; and
`wake_model_size` is still accepted in `settings.json` but no longer used — the trained
ear always runs its own model.

The stop ear still helps earlier, inside the decoder: its reading of the same tape is
passed to whisper as a **spelling hint** (`hotwords`), so «расскажи анекдот» no longer
comes back as «расскажи о негдот». The hint never becomes a second text in the prompt —
the model still sees one reading. Add your own rare words to `stt_hotwords`
(**Settings → Her ears → Word hints**, comma-separated); it is empty by default because
vosk already spells them from the same recording. The daemon picks the setting up on the
next phrase, without a restart.

Voice input no longer pays for STT after the listening window: `stt_early_read` (on,
**Settings → Her ears → Read the phrase on the fly**) starts reading the tape after just
250 ms of silence, while the `phrase_tail_ms` quiet is still running. By the time the
phrase ends, the words are already there, so a GigaAM answer comes about 0.3 s sooner
instead of paying for a second full read. Speech that resumes throws the early reading
away; a failed read falls back to the ordinary one. `phrase_tail_ms` itself (600 ms by
default, 300–3000 ms, **Quiet before the phrase ends**) applies on the next phrase
without restarting the ears; too small a value can cut a phrase short at a pause between
words.

With `stt_stream` (on by default, **Settings → Her ears → Words while you speak**) the
words appear in the browser panel as a "hearing" line while you are still speaking,
refreshed every `stt_partial_interval_ms` (300 ms by default, 100–1000 ms, **Partial
refresh**). On the desktop they never appear in her speech bubble: she does not repeat
after the user. The final reading still lands about 0.3 s after the silence ends. `stt_stream_engine`
(**Partial reader**) picks who produces the partials: `auto` follows the phrase ear,
`nemotron` is true streaming at a fixed 560 ms window, and `vosk` gives a cheap draft
that is always available. GigaAM's shipped ONNX model is offline, so its partials are
snapshots re-decoded every interval rather than a chunked encoder — a little behind a
true stream, but the same steady text as its final reading.

The phrase after the name is read from the tape, not from Vosk's passing stream: how many
seconds to take is `wake_read_s` (4 s by default, **Settings → Her ears → Phrase window after
the name**). A command is short, so a longer window adds latency, not words. When the chosen
ear (Nemotron, GigaAM or whisper) and its fallback read nothing and the lite ear only caught the
background, Yumi asks you to repeat instead of carrying out a random command.

The name «Yumi» is caught by the trained OpenWakeWord ear. A loud name (from
`oww_confirm_below`, 0.8) wakes her at once; a quiet one (0.5–0.8) is first checked against
the same tape the phrase ear reads for the command anyway: Nemotron (or whisper) must hear
the name itself **or** a clear command / question. If it does not, the sound was music or
someone else's video, and Yumi keeps waiting without showing a wake. A single loud frame is
not enough either: the stretch must last `oww_positive_ms` (160 ms). The knobs live in
**Settings → Her ears**: «Confirm a quiet name with the phrase ear» (`oww_confirm`),
«Confirmation line» (`oww_confirm_below`), «Name stretch length» (`oww_positive_ms`),
«Frames before the name is believed» (`oww_spike`) and «Quiet after a rejected name»
(`oww_reject_cooldown`). The panel's changes are picked up before the next wake, no restart
of Yumi needed.

When the chosen microphone is a denoised one (`effect_output.rnnoise`), loud music can make
rnnoise swallow a quiet name: the trained ear and Vosk then hear lyrics instead of «Юми».
A spare ear therefore reads short slices of the raw microphone every few seconds with the
selected STT while she waits; a name at the head of what it read plus a wish meant for her
wakes her. A «Юми, стоп» read from the raw mic stops her even when rnnoise and Vosk both
missed it. Talk that only mentions her name deep inside a sentence stays a dream. When the
trained OpenWakeWord ear is present, both the spare ear and the vosk fallback trust only the
exact name from the settings (`Юми`, `Юме`, `Юмэ`, `Захар`) — never a fuzzy learned hear-say
such as «эми», which once made the ordinary word «эти» wake Yumi in a classroom. Fuzzy
matching remains only in `wake_ear=vosk`, where vosk is the only ear. The reading
runs in its own thread, so the stop ear keeps getting sound while the selected STT thinks. The
fallback is `wake_stt_sweep` in **Settings → Her ears** («Spare ear for noisy rooms»); turn it
off if you want to spend no extra CPU while she listens.

The browser panel's **Ears & voice** page puts the two choices beside each other and can test
them without leaving the browser: **1. Activation** picks the ear that hears «Yumi» —
openWakeWord (the trained `yumi.onnx` model) or vosk — and **Test the name** holds the
microphone for a few seconds and answers «heard / silence». **2. Judge** picks who reads the
phrase after the name — Whisper, Nemotron or GigaAM-v4 — and **Test the judge** shows the text
that engine actually read. A missing openWakeWord, Nemotron or GigaAM model is shown as «missing»
with the reason, so a broken setup is not mistaken for a quiet microphone. The name-accuracy
knobs sit beside them: the tape check for a quiet name, its line, the stretch length, the
frames before the name is believed and the quiet after a rejected candidate.

**The time and the weather.** «Который час» and «what time is it» she answers by herself,
no mind involved — she just reads the clock. «Какая погода» and «what's the weather» make her
peek at [wttr.in](https://wttr.in) (this one small look needs the internet; everything else
stays offline as before); with a place in the phrase («какая погода в Москве») she looks there,
otherwise out of her own window — the city where you are, recognized from your network.
Say «расскажи анекдот» (or «tell me a joke») and she asks her neural net to make one up,
then tells it out loud. Every joke is written into her diary with its vectors and a tag —
the polite ones and the «Sassy 18+» ones apart. And «кто играет» («what's playing») she
answers by herself too:
the artist and the track of whatever is sounding right now. «Статус» (or «system status»)
is a short look at the machine: processor, memory, disk, battery, network, temperature and
uptime. She also names her mind — the provider, whether it is available now and which model
is wired in — and how long Yumi herself has been online. What matters — a low battery, full
memory, little free space, overheating, no network, an unavailable provider — is named
first, the rest follows. The same command works in the browser panel's Talk field.

**Facts, not fiction.** **Settings → Her → Facts in chatter** (`chatter_facts`) decides what
she says while idle: `mixed` (the default — facts alternate with her usual chatter, and the
first line is a fact), `only` (facts only) or `off` (as before). The facts come from a
built-in book of 24 short, checked claims with sources (NASA, Britannica, Smithsonian, NOAA
and others); the model is never asked to invent them, so there is no hallucination. The
browser panel's **Facts** page (`/#/facts`) shows the whole book, links to each source,
has **Say a fact** / **Say it** buttons and lets you attach your own JSON file:

```json
{"facts": [{"id": "my-1", "ru": "Короткий факт", "en": "A short fact",
            "source": "My notes", "url": "https://example.com"}]}
```

`url` is optional; both languages are required. `chatter_facts_file` is a path to that
JSON on the same machine: **Check and enable** validates it, and on any error Yumi falls
back to the built-in book and shows why. An edited file is re-read automatically. The
panel's **Fact** button on the Overview also speaks one at once, skipping the usual
chatter gap; while she sleeps she stays quiet.

**Notes.** Say «Юми, запиши заметку купить молоко» and she writes it down. Ask
«найди заметку про молоко» («find a note about milk») or «покажи заметки» («show my
notes») and she reads the closest note aloud, naming the count when there are several.
Ask «последняя заметка» («last note») and she retells the newest one in a short summary
made by the mind, or by the note's first sentences when the mind is away.
Notes can also be typed on the **Notes** page of the browser panel, which has search,
editing, deletion and a **Record by voice** button. Spoken and typed notes live in the
same sqlite book, `~/.local/state/yumi/yumi.db` (table `notes`), and each carries two
vectors like the talk diary: Ollama embeddings when they answer, a light hashed
bag-of-words when they do not. The search finds a note by meaning as well as by its own
words, fully offline. The voice-notes switch is **Settings → Her mind → Notes by voice**
(`notes_voice`).

**Music from the library.** Say «Юми, включи песню город золотой» and she finds the song
and plays it; «включи что-нибудь» plays a random one; «включи исполнителя аквариум» queues
several tracks by that singer; «включи альбом золото» plays the whole album. And plain
«включи музыку» — as before, her whole library, shuffled. Where she searches is her own
call: at home, while the Jellyfin server answers, out of its big library (the stream plays
locally through her mpd); when the server is away, out of her own folders. The switch lives
in **Settings → Music → Where the songs come from** (auto / Jellyfin / my folders), while
the addresses and passwords stay in `~/.config/yumi/settings.json`: `music_jellyfin` (the
address, e.g. `http://192.168.0.189:8096`), `music_jellyfin_user`,
`music_jellyfin_password` (or a `music_jellyfin_key` api key instead of the login),
`music_dirs` (extra folders, comma-separated), `music_server`
(`password@host:port` — the middle of the chain: when Jellyfin is asleep, its
library answers, the songs play on the server and are pulled home through the
httpd stream `music_stream` names, e.g. `http://192.168.0.189:8123` — without
it the sound stays on the server).
Playback wants `mpd` and `mpc` (with `ffplay` as a fallback).

«Тише» and «громче» work without addressing her — just like «стоп»: the small ear hears those
words while she waits for her name and the volume turns at once, even while she sleeps. After
«стоп», say «Юми, продолжи» and she brings back that very track instead of dealing a fresh
random hand. The same **Resume** button lives on the dashboard in the browser panel. A stop
mutes the audio stream, so resuming gives it its voice back first: she only says the song is
back when sound really came out, and honestly reports failure otherwise. «продолжим музыку»
and «продолжаем музыку» count as a resume too.

**The wake word.** Say «Yumi» and she is all ears at once, no buttons — the name may come
behind a filler word («well, Yumi») and a half-heard mush of syllables counts too, so she
catches it properly at first try more often than not. Said with a phrase
(«Yumi, what's the news today») she waits for the phrase to end and the question goes to her
whole; a pause after the name — she asks "Yes? What is it?" right away and listens on. The idle
waiting goes on while enabled (off in **Settings → Her ears → Wake on «Yumi»**, with the
**Ears** button on her ring or in the menu, and the **Ears** chip in the browser panel's top
bar) and it is not an
eavesdrop: while she is in DND, talking an answer or listening on request, her name is ignored.
The name is not taken at the first word's say-so: the trained OpenWakeWord ear catches a loud
name, while a quiet one (0.5–0.8) is checked against the tape the phrase ear reads anyway —
Nemotron (or whisper) must hear the name itself or a clear command. If it does not, a name
half-heard in a video's stream stays a dream and she keeps waiting.
If the trained ear missed the name but vosk heard the exact name from the settings and a tail,
the tail is routed again: a command («play music», «next», «previous», your own button, a note) runs, a question or
a phrase addressed to her goes to her mind, and background talk stays unanswered — she simply
keeps quiet. «Yumi, next» and «Yumi, back» skip tracks even when the trained ear misses the name.
The waiting hears nothing else: everything is computed on the spot, offline.

### Hands-free conversation

Normally you repeat her name for every question. Turn on
**Settings → Hands-free talk → Keep talking without the name** and after a *chat* answer
Yumi keeps the microphone for a few more seconds: ask a second or third question
without saying «Yumi» again. Silence or «stop» closes the talk and she goes back
to waiting for her name. The wake-word loop also owns the follow-up listener,
so «Wake on Yumi» must be enabled. The mode closes itself on DND/sleep, wake-off,
hiding and quitting, and it is not opened by local skills («volume 30») — only
by answers from her mind. It is off by default.

**Seconds of silence before she stops** (10 by default) sets the follow-up
window. Any turn from a dialogue participant is a continuation, not only a
question or a command: after an answer about Pushkin you can say “his most
popular work” without «Yumi». A TV or another voice in the room gets no answer
and does not extend the window; the talk lives until its timeout, then closes
and the name is needed again. Several people can ask one Yumi in the same talk:
a known voice joins when it addresses her, an unknown one according to **When a
new voice joins** (one addressed phrase, or two in a row). People talking to
each other («Boris, where are the keys?») and background speech stay unanswered.
A gap longer than **Minutes before a talk starts fresh** (15) drops the
old voice-chat history, while the memory diary stays. During an active dialogue
a wider window of recent messages travels with the question
(**Messages in an active talk**, 20, capped at 30).

In the browser panel all four parameters, including the on/off switch, live in
**Settings → Hands-free talk** (`/#/settings`). The **Talk** page (`/#/chat`)
only shows the live dialogue status (open, number of exchanges, seconds left);
the «waiting for follow-up» microphone state shows on **Overview** and
**Ears & voice**. It is the same mode and the same settings as in GTK.

### One thread: voice and the Talk page

By default **the voice and the Talk page are one conversation**. Say something
aloud and the question plus the answer appear in `/#/chat` with a small «voice»
badge; type in the chat and Yumi carries it into her next spoken answer. A
question to her mind through the **Text command** card lands in the journal too
(badge «command»). The message field understands commands as well: type «lights
on», «what time is it» or one of your own rules and it runs exactly as if it
were spoken. Your line and its textual answer are both written to the journal,
whether the skill answers at once or takes a while; by default the command is
silent (no voice, no bubble). The recent context is shared: **Messages in the mind** and **Messages in an
active talk** apply to both doors, and a pause longer than **Minutes before a
talk starts fresh** begins a new talk — old lines stay visible but leave the
prompt. The memory diary still gets every turn exactly once.

The switch is **Settings → Her mind → One thread: voice and chat**
(`chat_one_thread`, on by default). It exists in GTK and in the panel, and the
state shows in the «Hands-free talk» card on the Talk page. Turn it off and the
voice and the panel go back to two separate threads.

The shared `web-chat.json` keeps the last 100 lines for both doors. The journal
holds the conversational turns and mind answers to `/api/ask`; a skill command
sent through that card still answers in the bubble and voice only. A command
typed into the Talk field is journaled too: both your line and its textual answer
appear in `#/chat` and survive reload, whether the skill answers at once or takes
a while. By default these chat commands are silent — no voice and no desktop
bubble. **Settings → Her mind → Voice commands from the Talk field**
(`chat_commands_voice`, off by default) turns on voice (the usual bubble and
TTS) for them while still journaling. Local voice skills, GTK ring-menu
commands, the dashboard and other one-off answers — music, clock, weather,
notes, your own intents — still answer in the bubble and voice, not in the
journal. The GTK menu **Web panel → Open the Talk page** goes straight to
`/#/chat`.

### Who is talking

Turn on **Settings → Ears → Recognise voices in a talk** (`speaker_verify`) and install
3D-Speaker with `bash tools/speaker_setup.sh`. The model and its venv live in
`~/.local/share/yumi/stt`, outside the repository; without them Yumi behaves exactly
as before. The first wake-word records a voice automatically as «Voice 1» into
`~/.local/state/yumi/speakers.json`. In the **Ears** menu you can record/re-record a
voice, check it, rename/delete profiles in **Voice profiles**, and forget the
participants of the current talk (the profiles stay).

A known voice can keep talking without the name, including ordinary declarative
phrases — “his most popular work” is the next turn of the talk, not background noise.
A second phrase that scores just below the verify threshold is still matched to the
closest profile — the same speaker saying different words no longer gets dropped by
the gate. An invitation to keep talking («давай пообщаемся», «поговорим») also counts
as addressed. If auto-enrolment left several profiles of one voice («Голос 4» and
«Голос 9»), the follow-up recognises them as the same participant and does not close
the talk. If a known voice outside the window addresses her, it joins the same talk:
several people can ask one Yumi. If an unknown voice addresses her during the
follow-up window, Yumi enrols them and adds them to the talk; by default one addressed
phrase is enough. **When a new voice joins** can require two addressed phrases in a
row (`strict`) or disable auto-join (`off`). Conversation between participants
(«Boris, where are the keys?») and background speech never trigger a reply, while stop
words work from any voice. The speaker label goes into the chat history, not into the
memory diary.

**Clean voice needed (ms)** is the bar for creating or updating a profile, not for
recognising one. A short follow-up is identified from the rolling ring of the last
seconds of clean sound, so a large value (5000 ms, for example) does not break the
dialogue after the first phrase.

The browser panel exposes the same actions on **Ears & voice** (`/#/voice`): the
profile list, record/check/rename/delete buttons, the current speaker and the
participants; **Talk** (`/#/chat`) shows the participants too. `GET /api/speaker`
and the `POST /api/speaker/*` routes share the GTK state. Raw embeddings never
leave the app: they are absent from the API, panel, logs and the config editor,
and `speakers.json` is deliberately not editable as a normal JSON file.

On **Ears & voice**, the profile section now has an explicit profile picker,
«Old name» / «New name» fields and clear messages: **Check voice** keeps its verdict
under the button even when the status refreshes, and renaming pre-fills the current
label and confirms «old» → «new». With no profiles yet, the check and rename buttons
are disabled with a hint to record a voice first.

To enroll a voice explicitly, say “Yumi, let's get acquainted” / “remember my
voice”, use **Get acquainted** in the ears menu, or press **Get acquainted** in
the web panel. Yumi gives a short prompt (the microphone opens only after the
prompt has finished speaking), listens for a few seconds of clean speech, and
saves the voiceprint as a profile you can rename later. Saying “let's get
acquainted” no longer creates a placeholder «Voice 1» profile on its own, and
Yumi never speaks a generated label as if it were your name. If you say “my name
is John and I live in Ottawa” during the interview, she remembers the name and
city even when the selected provider has no key — those fields are read from the
phrase itself.

Short phrases like “Yumi, hi” are recognised too: the voiceprint for verification
is taken from the last ~8 seconds of audio, not just the tail after the wake word,
so a quick “hi” no longer needs a long monologue. A profile keeps several voice
samples (different phrasings produce noticeably different embeddings) and matches
against the closest one; re-enrolling and old duplicates of the same person are
folded into a single profile instead of piling up as «Voice 1», «Voice 2». A
half-match (score 0.55–0.65) is also stored as another sample of the existing
profile — otherwise Yumi would create a generic «Voice 2» and then say “we haven't
met” about her own wake word. The 3D-Speaker extractor stays loaded between checks, so a
voiceprint call takes about 0.08 s instead of 0.31 s; the call itself is still synchronous.
If you edit `speakers.json` by hand, run
`yumi --quit`, `./install.sh`, `yumi`: a restart alone keeps the old code running.

## Files

| Path | What |
| --- | --- |
| `~/.config/yumi/settings.json` | settings (a broken one is kept as `settings.json.bad`) |
| `~/.config/yumi/actions.json` | your round buttons |
| `~/.config/yumi/user-intents/<id>/intent.json` | your own voice rules, one folder per rule (panel or hand-edited) |
| `~/.config/yumi/user-intents/index.json` | revision and the order of your own rules |
| `~/.config/yumi/palette.json` | optional colors from your theming script |
| `~/.config/yumi/permissions.json` | saved ALLOW/DENY rules for buttons that ask first |
| `~/.config/yumi/model_hashes.json` | recorded model fingerprints for the integrity check |
| `~/.cache/yumi/tts/` | her real voice: the daemon's port and her cached lines |
| `~/.cache/yumi/stt/` | her ears: the daemon's port |
| `~/.local/state/yumi/state.json` | where she sits, her shelf, picked colors |
| `~/.local/state/yumi/speakers.json` | voice profiles (local only, not editable from the panel) |
| `~/.local/state/yumi/web-chat.json` | browser chat history with a revision and an op journal |
| `~/.local/state/yumi/user-intents.log` | private JSONL action journal of your own intents (`0600`) |
| `~/.local/state/yumi/yumi.log` | what she printed (errors go here when she runs in the background) |

`YUMI_SCALE=2 yumi` draws her twice as big (integer pixel scale).

## Self-check, mic state and permissions

- **`yumi --doctor`** runs one structured self-test in the terminal: engines, microphones,
  model integrity, wake word, TTS and a spoken control phrase heard back by STT. It prints
  verdicts and timings, returns a non-zero code when a check fails, and never prints tokens
  or private file contents. The same report is available in the browser on the
  **Diagnostics** page (a quick run skips the microphone checks). You can pass section names,
  for example `yumi --doctor engines models`.
- **Model integrity** is explicit: model files are not hashed on every status tick. On the
  Diagnostics page, “Record hashes” saves SHA-256 fingerprints to
  `~/.config/yumi/model_hashes.json`; “Verify models” compares them. A missing model is
  reported, but only a *changed* model is a failure. An unrecorded model is `unknown`.
- **One microphone state** is shown on Overview and Ears & voice: watching, candidate,
  listening, held for answer, paused, muted, missing, busy or off, with an owner and a
  generation number. Pause / Resume / Release from the panel parks the mic and gives it
  back to the wake loop safely. Browser tests do too: even if an old wake thread has not
  exited yet, Yumi starts a fresh name listener, so «Yumi» keeps waking her after any test.
- **Permissions for buttons with `requires_confirmation`:** the answer is now
  **Allow once / Always / Deny**. `Always` is click-only (a spoken “always” is never
  accepted) and is refused for anything that looks like a key, token or password store.
  Saved rules are listed and can be cleared on the Security page. A spoken refusal wins
  over a spoken “yes”, and closing the popup counts as a denial. The old
  `intent_confirm` / yes-no panel buttons still work.

## The browser panel

> 🌐 **The browser panel** is Yumi’s second face. Turn it on in **Settings → Browser panel**, then open `http://127.0.0.1:8765` and manage her from any tab: settings, buttons, music, memory, notes, files, voice and more. Changes apply live and are saved to the same files the desktop app uses. Run `yumi --web` to start it. It is **off by default** — no port is opened until you ask.

- **Turning it on:** Settings → Browser panel → “Browser panel”, then “Open in the browser”.
  Or run `yumi --web`. It is **off by default**; no port is opened until you ask.
- **Signing in:** Yumi prints a link with a one-time token (`http://127.0.0.1:8765/?t=…`).
  It is exchanged for an HttpOnly session. You can rotate the token on the Security page
  without signing out the tabs that are already open.
- **What is inside:** overview, talk, facts, notes, quick replies, files, music, ears and voice,
  diagnostics, buttons, providers, look, every setting, memory, config files, security and logs. Changes apply
  live and are saved to the same files the desktop Yumi uses. The chat uses a revision
  and Insert/Update/Remove/Clear ops over SSE, so two tabs stay in sync and a missed
  event triggers a full resync.
- **Hands-free talk:** the on/off switch and all parameters live in Settings →
  Hands-free talk (`/#/settings`). The Talk page (`/#/chat`) shows only
  `runtime.conversation` — whether the dialogue is open, its exchange count and the
  seconds left before silence closes it. The same status is visible in GTK.
- **Speakers:** the Ears & voice page (`/#/voice`) lists profiles and offers
  record/check/rename/delete, the current speaker and the talk participants;
  `GET /api/speaker` and `POST /api/speaker/*` use the same state as GTK, and no
  embeddings are exposed.
- **Network:** it listens on `127.0.0.1` only by default. `0.0.0.0` exposes it to the LAN;
  do that only with a strong token and a firewall. There is no HTTPS yet.
- **Data:** the token and signing secret live in `~/.config/yumi/webpanel.json` (mode
  `0600`), provider keys in `~/.config/yumi/llm_keys.json` (mode `0600`, never in
  `settings.json`), config backups in `~/.config/yumi/backups/`, and the access log in
  `~/.local/state/yumi/web-audit.log`.
- Developer handoff: [docs/handoff-web-panel.md](docs/handoff-web-panel.md).

## Web panel screenshots

| Overview | Ears & voice | Settings |
|----------|--------------|----------|
| ![Overview](docs/webpanel-overview.png) | ![Ears & voice](docs/webpanel-voice.png) | ![Settings](docs/webpanel-settings.png) |

## Troubleshooting

- **`gtk4-layer-shell is not installed`**: install it (see the table above). If it lives
  somewhere unusual, point to it: `YUMI_LAYER_SHELL_LIB=/path/to/libgtk4-layer-shell.so.0 yumi`.
- **"this desktop has no wlr-layer-shell"**: you are on GNOME; it is not supported yet.
- **"X11 without a compositor"**: turn compositing on in your desktop's settings, or run `picom`.
  gtk4-layer-shell is not needed on X11.
- **Wallpaper colors say "not available yet"**: your wallpaper tool is not one she knows. Write
  the hue to `~/.config/yumi/palette.json`, or open an issue saying which tool you use.
- **She does not appear**: run `yumi --foreground` to see what she says, or look into
  `~/.local/state/yumi/yumi.log`.
- **She does not nap when you are away**: install `swayidle`. If your compositor lacks the idle
  protocol, the setting turns into "not available yet".

## Under the hood

Python, GTK 4 and gtk4-layer-shell. One transparent overlay per screen; only what she draws
catches the pointer.

- `moth_girl.py`: the launcher (GTK flags and D-Bus actions)
- `yumi/ui/`: the overlay window; draws, forwards input, runs her requests
  (`app.py` is the application, `overlay.py` the window, `painter.py` cairo,
  `senses.py` her ears and voice, `webpanel.py`/`bridge.py` the browser panel)
- `yumi/brain.py`: all of her behaviour, pure Python (draw ops out, no GTK)
- `yumi/doctor.py`: the self-test report shared by `yumi --doctor` and Diagnostics
- `yumi/models.py`: explicit model fingerprints and the cached integrity check
- `yumi/permission.py`, `yumi/voice_state.py`: pure rules for permissions and the mic state
- `yumi/extras.py`: gaze, petting, napping, health breaks, tour, outfits, custom buttons
- `yumi/phrases.py`: her lines in English and Russian
- `yumi/voice.py`: her 8-bit voice
- `yumi/tts.py`, `yumi/tts_daemon.py`: her real voice, a local Silero TTS
- `yumi/jobs.py`: convert / compress commands and the job queue
- `yumi/files.py`: recent files, downloads, screenshots
- `yumi/system.py`: power, Wi-Fi, Do Not Disturb, music, idle, color picker
- `yumi/wallpaper.py`: finding the wallpaper and its color
- `yumi/sprites.py`: sprite metadata, outfits, the wallpaper recolor
- `sprites/`: the pixel art (body rig, poses, faces, the moth, outfits)

## License

[MIT](LICENSE)
