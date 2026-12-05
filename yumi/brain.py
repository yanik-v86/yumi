"""Yumi's behaviour as a pure state machine (no GTK): input events in, a list of draw ops out.

The GTK window (yumi/ui/overlay.py and yumi/ui/app.py) forwards pointer/drag events and the
clock, draws the ops with cairo and carries out `requests` (open a file, run a job, toggle
Do Not Disturb...). The same
ops can be drawn with PIL, which is how this file is tested without a desktop.

Screen coordinates are pixels of the fullscreen overlay. Sprites are drawn at integer `scale`.
Her position is her "foot": bottom-centre of the current frame image.
"""
import math
import random
import time
import urllib.parse
import uuid
from pathlib import Path

from . import jobs as J
from . import addressing
from . import chat
from . import conversation as dialogue
from . import entities
from . import nlu
from . import notes
from . import intent_log
from . import llm
from . import user_intents
from . import permission as permissions
from .config import RING_SLOTS, UI, tr
from .extras import Extras
from .sprites import ARCHIVES, DOCS, KIND_COLOR, SWATCHES, swatch_hex

SEQ = [0, 1, 2, 3, 4, 3, 2, 1]
LONG_PRESS = 0.22           # s held on her before she is picked up
DRAG_START = 6              # px moved while pressed that also picks her up
DOUBLE = 0.26               # s to wait for a second click
HIDE_DELAY = 0.35
CLOSE_DELAY = 1.6           # pile/menu close after the pointer has been away this long
DOCK_SNAP = 40              # px from the bottom edge that counts as "she can hide here"
EDGE_MARGIN = 24
UI_PX = 2                   # one interface pixel = 2 sprite pixels: chunky, like 16-bit menus
CARD_W, CARD_H, CARD_GAP = 132, 26, 3     # in interface pixels: big, easy to grab
MAX_CARDS = 6
ROW_H = 13                  # menu row, interface pixels
SIT_SEAT = 120              # row of the sit sprite that rests on the box top
BOX_TOP = 4                 # first row of the box sprite's lid
MAX_CAPTURED_ANSWER = 4000  # a captured intent answer cannot fill the bubble forever
CHAT_COMMAND_TTL = 300.0   # a Talk-field command waits this long for a slow answer


class Spring:
    def __init__(self, x):
        self.x = float(x)
        self.v = 0.0
        self.t = float(x)
        self.w, self.z = 16.0, 0.62

    def to(self, t, w=16.0, z=0.62):
        self.t, self.w, self.z = float(t), w, z

    def snap(self, x):
        self.x = self.t = float(x)
        self.v = 0.0

    def step(self, dt):
        if abs(self.t - self.x) < 0.3 and abs(self.v) < 3:
            self.x, self.v = self.t, 0.0
            return False
        n = int(dt * 240) + 1
        h = dt / n
        k, c = self.w * self.w, 2 * self.z * self.w
        for _ in range(n):
            self.v += (k * (self.t - self.x) - c * self.v) * h
            self.x += self.v * h
        return True


def file_kind(path):
    k = J.kind_of(path)
    if k:
        return k
    e = J.ext_of(path)
    return 'doc' if e in DOCS else 'archive' if e in ARCHIVES else 'other'


def inside(r, x, y):
    return r is not None and r[0] <= x < r[0] + r[2] and r[1] <= y < r[1] + r[3]


def grow(r, d):
    return (r[0] - d, r[1] - d, r[2] + 2 * d, r[3] + 2 * d)


TYPE_CPS = 28                # letters per second while her words type out


def reveal_times(text, start=0.0):
    """(when each letter of `text` appears, s after she starts; the time it is all out):
    a little pause after commas, a longer one after a sentence, like someone talking.
    `start` continues timing after text that was already timed (for streaming)"""
    t, out = float(start), []
    for i, ch in enumerate(text):
        out.append(t)
        t += 1.0 / TYPE_CPS
        nxt = text[i + 1] if i + 1 < len(text) else ' '
        if ch in '.!?…' and nxt == ' ':
            t += 0.26
        elif ch in ',;:—' and nxt == ' ':
            t += 0.12
    return out, (out[-1] if out else start) + 0.05


class Moth:
    """the tiny moth that marks where Yumi hides"""

    def __init__(self, brain):
        self.b = brain
        self.state = 'wander'
        self.x = self.y = 0.0
        self.tm = random.random() * 10
        self.land_at = 20 + random.random() * 20
        self.land_until = 0.0
        self.startle_until = 0.0
        self.placed = False
        self.under = False

    def size(self):
        S = self.b.S
        return self.b.meta.moth['w'] * S, self.b.meta.moth['h'] * S

    def rect(self):
        w, h = self.size()
        return (self.x - w / 2, self.y - h / 2, w, h)

    def home(self):
        b = self.b
        return b.dock_x, b.H - 52 * b.S

    def update(self, dt, now):
        b = self.b
        S = b.S
        hx, hy = self.home()
        if not self.placed:
            self.x, self.y, self.placed = hx, hy, True
        want = self.state
        # the moth marks where she hides, so it is only there while she is all the way under
        # the edge: as soon as any of her shows (peeking, out, asleep in her blanket, held,
        # flying, pinned) it flies back into her and is gone
        hidden = (b.mode == 'docked' and not b.out and not b.pile and not b.visible()
                  and not b.settings.get('pinned'))
        if not hidden:
            want = 'hide' if self.state not in ('gone',) else 'gone'
        elif self.state in ('gone', 'hide', 'head', 'sleep'):
            want = 'emerge'
        if want != self.state:
            if want == 'emerge':
                cx, cy = b.chest()
                self.x, self.y = cx, cy
            self.state = want
        speed = 1.0
        if b.pointer:
            d = math.hypot(b.pointer[0] - self.x, b.pointer[1] - self.y)
            speed = 0.3 + 0.7 * min(1.0, d / (160 * S))
        if b.busy or b.beat > 0.05:
            speed *= 1.6
        self.tm += dt * speed
        self.under = False
        if self.state == 'wander' or self.state == 'emerge':
            if self.state == 'wander' and now > self.land_at and not b.busy:
                self.state = 'land'
                self.land_until = now + 6 + random.random() * 6
            t = self.tm
            tx = hx + S * (34 * math.sin(0.9 * t) + 12 * math.sin(2.3 * t))
            ty = hy - S * (14 * math.sin(1.3 * t) + 8 * math.cos(0.7 * t))
            k = min(1.0, dt * (2.5 if self.state == 'wander' else 3.5))
            self.x += (tx - self.x) * k
            self.y += (ty - self.y) * k
            if self.state == 'emerge' and math.hypot(tx - self.x, ty - self.y) < 6 * S:
                self.state = 'wander'
            self.under = self.state == 'emerge'
        elif self.state == 'land':
            tx, ty = hx + 26 * S, b.H - self.size()[1] / 2 + 3 * S
            k = min(1.0, dt * 3)
            self.x += (tx - self.x) * k
            self.y += (ty - self.y) * k
            if now > self.land_until:
                self.state = 'wander'
                self.land_at = now + 25 + random.random() * 25
        elif self.state == 'hide':
            cx, cy = b.chest()
            k = min(1.0, dt * 6)
            self.x += (cx - self.x) * k
            self.y += (cy - self.y) * k
            self.under = True
            if math.hypot(cx - self.x, cy - self.y) < 8 * S:
                self.state = 'gone'
        elif self.state == 'head':
            hx2, hy2 = b.head_top()
            k = min(1.0, dt * 8)
            self.x += (hx2 - self.x) * k
            self.y += (hy2 - self.size()[1] * 0.3 - self.y) * k
        elif self.state == 'sleep':
            tx, ty = hx - 70 * S, b.H - self.size()[1] / 2 + 3 * S
            k = min(1.0, dt * 3)
            self.x += (tx - self.x) * k
            self.y += (ty - self.y) * k

    def visible(self):
        return self.state != 'gone'

    def frame(self, now):
        names = self.b.meta.moth['frames']
        if now < self.startle_until:
            return names.index('startle')
        if self.state in ('land', 'head', 'sleep'):
            per = 1.4 if self.state == 'sleep' else 0.6
            return names.index('rest0') + int(now / per) % 2
        fps = 16 if (self.b.busy or self.b.beat > 0.05) else 10
        return [0, 1, 2, 1][int(now * fps) % 4]


class Brain(Extras):
    def __init__(self, meta, settings, state, speech, measure, scale=1, now=0.0,
                 recent=lambda n: [], exists=lambda p: Path(p).exists()):
        self.meta = meta
        self.settings = settings
        self.state = state
        self.speech = speech
        self.measure = measure
        self.recent = recent
        self.exists = exists
        self.S = max(1, int(scale))
        self.P = UI_PX * self.S          # one interface pixel on screen
        self.swing = Spring(0)          # held: legs trail behind the motion, then swing back
        self.pile_cx = 0.0
        self.W, self.H = 1920, 1080
        self.now = now
        self.requests = []
        self.mode = state.get('mode') if state.get('mode') in ('docked', 'air') else 'docked'
        self.dock_x = 0.0
        self.x = Spring(0)
        self.y = Spring(0)
        self.yoff = Spring(0)           # docked: how far she has sunk below the edge
        self.out = False
        self.stay = False
        self.sleeping = False
        self.music = False              # a player says 'Playing'; only decides whether cava listens
        self.beat = 0.0                 # bass level from cava, 0..1: all of her dance follows it
        self.busy = False
        self.progress = None            # (fraction, label)
        self.pile = None                # 'recent' / 'shelf'
        self.pile_t = Spring(0)
        self.pull = {}                  # card -> 1 while hovered (target)
        self.pull_v = {}                # card -> eased slide-out 0..1
        self.info = {}                  # card -> file size, read once per opening
        self.menu = None                # dict(kind, rows, x, y, w, h, data)
        self.bubble = None              # dict(text, until, face, x, y, w, h)
        self.hearing = {'text': '', 'final': True, 'engine': '', 'source': ''}
        self.hearing_at = 0.0           # when the ears last gave a partial phrase
        self.face = None
        self.face_until = 0.0
        self.talk_until = 0.0
        self._reveal_bid = None         # the answer whose first sound brings her out
        self._stream_started = False    # the first chunk already made a bubble
        self._stream_spoke_first = False  # the first, short piece went to the voice
        self.bubble_n = 0
        self.blink_until = 0.0
        self.next_blink = now + 3
        self.pointer = None
        self.press = None
        self.click_at = None
        self.click_on = None
        self.hide_at = None
        self.away_since = None
        self.file_drag = False
        self.dnd_over = False
        self.pipette = False
        self.unavailable = set()        # settings this desktop cannot do (shown as not available yet)
        self.held_v = 0.0
        self.last_ptr = None
        self.drops = []
        self.next_chatter_check = now + 30
        self._chatter_fact_next = True  # the first idle line in "mixed" mode is a fact
        self.last_hour = int(time.localtime().tm_hour)  # the hour she last chimed, so she does not repeat
        self.moth = Moth(self)
        self.chat_history = []          # what you asked and what she answered, the last few turns
        self._hear_source = 'voice'     # 'voice' or 'ask': where the next phrase came from
        self._chat_command = None       # a command typed in the browser Talk field, waiting for its answer
        self._chat_answer = None        # the marker of the reply method currently running
        self.last_chat_exchange_at = 0.0  # monotonic time of the last voice-chat exchange
        self.conversation = dialogue.Conversation(
            timeout=self.settings.get('conversation_timeout_s', 10))
        self._pending_speaker = None    # the wake word's voice, before the window opens
        self._speaker_current = None    # the last voice's public card, for the panel
        self._speaker_last_event = ''   # 'joined' / 'recognized' / 'ignored'
        self.listening = False          # the mic button was pressed: she is waiting for a phrase
        self.thinking = False           # the question is away at the mind provider
        self.chat_streaming = False     # the mind is answering in a stream right now
        self.note_pending = False       # she asked «what should I write down?»: the next phrase is a note
        self.pending_permission = None  # a command with requires_confirmation waits for an answer
        self._permission_id = 0
        self.last_intent = ''           # the last voice command's id, for the browser panel
        self.last_confidence = 0.0      # and how sure the match was
        self.last_user_intent_run_id = ''  # the last own-intent run, for the panel journal
        self.chat_models = []           # models the current mind provider offers
        self.chat_models_provider = ''  # id of the provider that answered last
        self.chat_models_error = ''     # why the list is empty, for the panel
        self.mics = []                  # microphones her ears can hear, for the settings row
        self.radial = False             # the ring of round buttons around her
        self.radial_t = Spring(0)
        self.timer = None               # see timer_* below
        self.kb_hover = False           # pointer over the timer: keyboard goes to her
        self.bubble_under = False       # the bubble had to go under the ring buttons
        self.ring_left = True           # which side of her the ring opened on
        self.hits = {}                   # name -> rect, refreshed every scene()
        self.cards = []
        self.buttons = []                # (rect, action, arg)
        self.extras_init(now)
        self.resize(self.W, self.H, first=True)

    # ------------------------------------------------------------------ geometry
    def resize(self, w, h, first=False):
        self.W, self.H = int(w), int(h)
        S = self.S
        default_x = self.W - EDGE_MARGIN * S - self.meta.bw * S / 2
        dx = self.state.get('dock_x')
        self.dock_x = float(dx) if isinstance(dx, (int, float)) else default_x
        self.dock_x = self.clamp_x(self.dock_x)
        if first:
            if self.mode == 'air' and self.state.get('air'):
                ax, ay = self.state['air']
                self.x.snap(self.clamp_x(ax))
                self.y.snap(min(max(ay, 260 * S), self.H - DOCK_SNAP * S - 1))
            else:
                self.mode = 'docked'
                self.x.snap(self.dock_x)
                self.y.snap(self.H)
            self.yoff.snap(self.hidden_off())
        elif self.mode == 'docked':
            self.x.to(self.dock_x)
            self.y.to(self.H)

    def clamp_x(self, x):
        half = self.meta.bw * self.S / 2 + 8 * self.S
        return min(max(x, half), self.W - half)

    def hidden_off(self):
        if self.sleeping:
            return self.meta.size['sleep:0'][1] * self.S * 0.5
        return (self.meta.bh + 34) * self.S

    def pose(self):
        """(pose, frame index) for now; 'stand' is the rig"""
        t = self.now
        if self.mode == 'held':
            # frame 0 has her legs to the viewer's left, frame 2 to the right. Dragged to the
            # right, her legs lag behind (left); let go of the motion and she swings back past
            # the middle a few times, like a pendulum.
            s = self.swing.x
            return 'held', 0 if s < -0.3 else 2 if s > 0.3 else 1
        if self.pile and not self.sleeping:
            return 'sit', [0, 1, 2, 1][int(t * 4) % 4]
        if self.sleeping and self.mode == 'docked':
            if self.peek:
                return 'sleep', 1                # half-open eyes, she stays in Do Not Disturb
            return 'sleep', min(2, int(max(0.0, t - self.sleep_since) / 1.2))
        if self.mode == 'air':
            p = 'hover' if self.menu else 'shy'
            return p, [0, 1, 2, 1][int(t * 4) % 4]
        return 'stand', 0

    def frame_geom(self, pose, i):
        if pose == 'stand':
            return 'body', 0, 0, self.meta.bw, self.meta.bh
        return self.meta.frame(pose, i)

    def foot(self):
        """screen position of her foot for the current pose"""
        x, y = self.x.x, self.y.x
        if self.mode == 'docked':
            y += self.yoff.x
        if self.mode == 'air' and self.pose()[0] in ('hover', 'shy'):
            y += round(2 * math.sin(self.now * 2.4)) * self.S
        if self.beat > 0.05 and self.mode == 'docked' and not self.sleeping:
            x += round(2 * self.beat * math.sin(self.now * 2 * math.pi * 0.9)) * self.S
            y -= round(4 * self.beat ** 2) * self.S
        return x, y

    def origin(self):
        """(pose, frame, key, image x, image y, body-origin x, body-origin y, w, h)"""
        S = self.S
        pose, i = self.pose()
        key, dx, dy, w, h = self.frame_geom(pose, i)
        if pose == 'held':
            px, py = self.held_ptr
            cx, cy = self.meta.crown
            bx, by = px - cx * S, py - cy * S + 3 * S
        else:
            fx, fy = self.foot()
            bx = fx - S * (-dx + w / 2.0)
            by = fy - S * (-dy + h)
        bx, by = round(bx), round(by)
        return pose, i, key, bx - dx * S, by - dy * S, bx, by, w, h

    def her_rect(self):
        _p, _i, _k, ix, iy, _bx, _by, w, h = self.origin()
        return (ix, iy, w * self.S, h * self.S)

    def chest(self):
        _p, _i, _k, _ix, _iy, bx, by, _w, _h = self.origin()
        return bx + self.meta.bw * self.S / 2, by + 110 * self.S

    def head_top(self):
        _p, _i, _k, _ix, _iy, bx, by, _w, _h = self.origin()
        return bx + self.meta.bw * self.S / 2 + 6 * self.S, by + 2 * self.S

    def visible(self):
        if self.sleeping:
            return True                      # peeks out of the bottom edge in her blanket
        return self.mode != 'docked' or self.out or self.yoff.x < self.hidden_off() - 2

    # ------------------------------------------------------------------ speech & faces
    def _chat_command_live(self):
        """the Talk-field command still waiting for its answer, or None"""
        ctx = getattr(self, '_chat_command', None)
        if not isinstance(ctx, dict):
            return None
        try:
            age = time.monotonic() - float(ctx.get('at') or 0.0)
        except (TypeError, ValueError):
            age = CHAT_COMMAND_TTL + 1.0
        if age > CHAT_COMMAND_TTL:
            self._chat_command = None
            return None
        return ctx

    def _chat_line_taken(self):
        """True when this say/say_text belongs to the pending Talk-field command"""
        ctx = self._chat_command_live()
        if not ctx:
            return False
        if not ctx.get('async'):
            return True                      # a synchronous command's answer
        marker = self._chat_answer
        return bool(marker) and marker in (ctx.get('reply_kinds') or ())

    def chat_reply(self, marker, fn):
        """run a slow skill's reply method under the Talk-field command's marker"""
        ctx = self._chat_command_live()
        if not (isinstance(ctx, dict) and ctx.get('async')
                and marker in (ctx.get('reply_kinds') or ())):
            return fn()                      # voice/GTK path: normal bubble + voice
        prev = self._chat_answer
        self._chat_answer = marker
        try:
            return fn()
        finally:
            self._chat_answer = prev
            if getattr(self, '_chat_command', None) is ctx:
                self._chat_command = None

    def _chat_command_note(self, ctx, text):
        """journal one reply for the Talk-field command; True if it was taken"""
        sink = ctx.get('sink') if isinstance(ctx, dict) else None
        if not callable(sink):
            return False
        try:
            op = sink(text)
        except Exception:
            op = None
        if op:
            ctx.setdefault('ops', []).append(op)
        ctx.setdefault('texts', []).append(text)
        if ctx.get('async') and not self.thinking:
            ctx['done'] = True
            if not ctx.get('done_requested'):
                ctx['done_requested'] = True
                self.requests.append(('chat_command_done', ctx))
        return True

    def say(self, event, force=False, **fmt):
        if not force and self._chat_line_taken():
            force = True
        line = self.speech.say(event, out=self.visible(), asleep=self.sleeping, force=force, **fmt)
        if not line:
            return False
        return self.say_text(line[0], face=line[1])

    def say_text(self, text, face=None, voice=True, spoken=None, appear=True, reveal=False,
                 bubble=True):
        """her own words (a chat reply too) in the usual bubble, typed out and voiced;
        `spoken` is what the real voice says when the written words are too compact
        (the weather signs, «+5°C», that a voice reads poorly).  `appear=False` keeps
        her hidden until the sound is ready; `reveal=True` makes that first sound the
        moment she comes out and starts moving her mouth.  `bubble=False` voices a
        line without showing it: a hidden bubble keeps the sound path in sync."""
        text = ' '.join(str(text).split())
        if not text:
            return False
        ctx = self._chat_command_live()
        if ctx and self._chat_line_taken():
            self._chat_command_note(ctx, text)
            if not ctx.get('voice'):
                return True
        times, typed = reveal_times(text)
        dur = typed + 2.2 + 0.04 * len(text)
        # No mouth movement here: talk_until is set when the WAV actually starts
        # playing (see SensesMixin._voice_started), so she never talks to silence.
        vol = self.settings.get('voice_vol', 50)
        sounding = bool(voice and vol and not self.sleeping)
        self.bubble_n += 1
        if bubble:
            self.bubble = {'text': text, 'until': self.now + dur, 'start': self.now,
                           'times': times, 'id': self.bubble_n}
        elif sounding:
            self.bubble = {'text': '', 'until': self.now + dur + 30, 'start': self.now,
                           'times': [], 'id': self.bubble_n, 'hidden': True}
        if sounding:
            blips = [t for t, ch in zip(times, text) if ch.isalnum()]
            self.requests.append(('voice', blips, self.bubble_n,
                                  1 if text.rstrip().endswith('?') else 0, vol / 100.0,
                                  spoken if spoken is not None else text))
        if reveal:
            self._reveal_bid = self.bubble_n
            if not sounding:
                self.reveal_answer(self.bubble_n)   # no sound will come: show her now
        if face:
            self.set_face(face, dur)
        if appear and self.mode == 'docked' and not self.out and not self.sleeping:
            self.pop(True, temporary=True)
        return True

    def hearing_partial(self, text, final=False, engine='', source=''):
        """the ears are reading the phrase: keep the half-made words as state for
        the browser panel only.  Her desktop bubble never shows the user's words —
        she does not repeat after the user — so a partial neither creates nor
        changes it.  `final` just marks the same phrase done."""
        text = ' '.join(str(text or '').split())
        self.hearing = {'text': text, 'final': bool(final),
                        'engine': str(engine or ''), 'source': str(source or '')}
        self.hearing_at = self.now
        return bool(text or final)

    def hearing_clear(self, keep_text=False):
        """the phrase was handed over: clear the panel's live hearing.  `keep_text`
        leaves the last words for the panel, so the browser still shows what was
        heard.  A leftover 'hearing' bubble from older state is dropped for safety,
        though partials no longer create bubbles at all."""
        if self.bubble and self.bubble.get('kind') == 'hearing':
            self.bubble = None
        if not keep_text:
            self.hearing = {'text': '', 'final': True, 'engine': '', 'source': ''}

    def reveal_answer(self, bid, secs=0.0):
        """this bubble's first sound is ready: she comes out with the words, and her
        mouth moves exactly as long as the sound lasts.  Called from the GTK thread
        by SensesMixin as the WAV goes to the player."""
        if getattr(self, '_reveal_bid', None) != bid:
            return False
        self._reveal_bid = None
        if self.bubble and self.bubble.get('id') == bid:
            if self.bubble.get('hidden') and secs <= 0:
                self.bubble = None      # voice failed: leave no invisible bubble behind
            else:
                # the text types out together with the voice, not seconds before it
                self.bubble['start'] = self.now
                self.bubble['until'] = max(self.bubble['until'], self.now + secs + 2.0)
        self.talk_until = self.now + secs
        self.thinking = False           # the answer is out: the ears may listen again
        if self.mode == 'docked' and not self.out and not self.sleeping:
            self.pop(True, temporary=True)
        return True

    def say_sample(self):
        """a few words in her voice, so the volume can be heard while it is changed"""
        self.bubble = None
        if not self.say('voice_test'):
            self.say('hello')

    def set_face(self, face, dur=2.0):
        self.face = face
        self.face_until = self.now + dur

    def current_face(self):
        if self.now < self.talk_until:
            return ['talkA', 'talkO', None, 'talkA'][int(self.now * 8) % 4]
        if self.face and self.now < self.face_until:
            return self.face
        if self.now < self.blink_until:
            return 'blink'
        return None

    # ------------------------------------------------------------------ showing / hiding
    def pop(self, out, temporary=False):
        if self.mode != 'docked' or self.sleeping:   # asleep, tick() decides how far she peeks out
            return
        if out:
            self.hide_at = None
            if not self.out:
                self.out = True
                self.yoff.to(0, 16.0, 0.62)
            if not temporary:
                pass
        else:
            self.out = False
            self.stay = False
            self.yoff.to(self.hidden_off(), 22.0, 1.0)

    def in_use(self):
        return bool(self.pile or self.menu or self.radial or self.file_drag or self.dnd_over
                    or self.pipette or self.kb_hover or self.timer and self.timer.get('pending'))

    def peeks(self):
        """asleep, but you are using her"""
        return self.in_use() or (self.pointer is not None and inside(self.hits.get('her'), *self.pointer))

    def wants_out(self):
        if self.mode != 'docked':
            return True
        if self.in_use() or self.stay or self.settings.get('pinned') or self.tour:
            return True
        if self.bubble and self.now < self.bubble['until']:
            return True
        if self.press:
            return True
        return self.pointer is not None and self.over_anything(*self.pointer)

    def over_anything(self, x, y):
        return any(inside(r, x, y) for r in self.hits.values())

    def toggle(self):
        """Super+Z"""
        if self.nap:
            self.requests.append(('dnd', False))
            return
        if self.sleeping:
            self.toggle_radial()
            return
        if self.mode != 'docked':
            self.go_home()
            return
        if self.out:
            self.close_all()
            if self.settings.get('pinned'):        # the hotkey also lets go of the pin
                self.settings['pinned'] = False
                self.requests.append(('save_settings',))
            self.pop(False)
        else:
            self.pop(True)
            self.stay = True

    monitors = 1                      # how many screens there are (set by the app)

    def cycles(self):
        """settings that step through a short list when clicked"""
        return {'ui_lang': ['en', 'ru'], 'speech_lang': ['en', 'ru'],
                'chatter_facts': ['off', 'mixed', 'only'],
                'breaks': [0, 20, 30, 45, 60], 'outfit': ['auto', 'off'] + self.outfit_names,
                'voice_vol': [0, 25, 50, 75, 100], 'voice_kind': ['blips', 'tts'],
                'tts_ru_speaker': ['kseniya', 'baya', 'xenia', 'aidar', 'eugene'],
                'tts_en_speaker': ['en_0', 'en_10', 'en_21', 'en_50', 'en_99', 'en_117'],
                'voice_en_ru': [True, False],
                'tts_ru_model': ['v5_6_ru', 'v4_ru'],
                'tts_pitch': [1.0, 1.12, 1.25, 1.4],
                'stt_engine': ['whisper', 'nemotron', 'gigaam'],
                'stt_size': ['small', 'big'],
                'stt_mic': [None] + [m['name'] for m in self.mics],
                'stt_echo': [True, False],
                'stt_early_read': [True, False],
                'stt_stream': [True, False],
                'stt_stream_engine': ['auto', 'nemotron', 'gigaam', 'vosk'],
                'stt_partial_interval_ms': [200, 300, 400, 600],
                'phrase_tail_ms': [500, 600, 800, 1200],
                'wake_sensitivity': ['normal', 'strict'],
                'wake_confirm': [True, False],
                'wake_model_size': ['small', 'big'],
                'wake_ear': ['auto', 'oww', 'vosk'],
                'wake_judge_log': [True, False],
                'chat_provider': ([r['id'] for r in llm.providers(self.settings)
                                   if r['enabled'] or r['id'] == self.settings.get('chat_provider')]
                                  or [self.settings.get('chat_provider') or 'local']),
                'chat_model': (llm.model_choices(self.settings)
                               or [self.settings.get('chat_model') or llm.LOCAL_MODEL]),
                'chat_fallback_provider':
                    [''] + [r['id'] for r in llm.providers(self.settings) if r['enabled']],
                'chat_fallback_model':
                    ([''] + llm.model_choices(self.settings, self.settings.get('chat_fallback_provider'))
                     if self.settings.get('chat_fallback_provider') else ['']),
                'chat_quick': [False, True],
                'chat_history_n': [2, 4, 6, 10, 16, 24],
                'conversation_timeout_s': [5, 8, 10, 15, 20],
                'conversation_gap_reset_min': [5, 15, 30, 60],
                'conversation_history_n': [4, 10, 16, 20, 30],
                'speaker_threshold': [0.5, 0.65, 0.8, 0.9],
                'speaker_min_ms': [800, 1200, 2000, 3000],
                'speaker_join_policy': ['addressed', 'strict', 'off'],
                'music_source': ['auto', 'jellyfin', 'local'],
                'intents_log_level': list(intent_log.LEVELS),
                'user_intents_require_signature': [True, False]}

    outfit_names = []                 # outfit folders found in sprites/outfits (set by the app)

    def cycle_text(self, arg, val):
        t = lambda k: tr(self.settings, k)
        if arg in ('ui_lang', 'speech_lang'):
            return (val or 'en').upper()
        if arg == 'chatter_facts':
            return t('cf_' + str(val)) if f'cf_{val}' in UI['en'] else str(val)
        if arg == 'breaks':
            return t('off') if not val else f'{val} {t("min")}'
        if arg == 'voice_vol':
            return t('off') if not val else f'{val}%'
        if arg == 'voice_kind':
            return t('v_' + str(val)) if f'v_{val}' in UI['en'] else str(val)
        if arg == 'voice_en_ru':
            return t('on') if val else t('off')
        if arg == 'tts_pitch':
            return f'{float(val):.2f}×' if val is not None else t('n_a')
        if arg in ('tts_ru_speaker', 'tts_en_speaker', 'tts_ru_model'):
            return str(val)
        if arg == 'stt_size':
            return t('e_' + str(val)) if f'e_{val}' in UI['en'] else str(val)
        if arg == 'stt_engine':
            return t('eng_' + str(val)) if f'eng_{val}' in UI['en'] else str(val)
        if arg == 'stt_echo':
            return t('on') if val else t('off')
        if arg == 'stt_early_read':
            return t('on') if val else t('off')
        if arg == 'stt_stream':
            return t('on') if val else t('off')
        if arg == 'stt_stream_engine':
            return t('se_' + str(val)) if f'se_{val}' in UI['en'] else str(val)
        if arg == 'stt_partial_interval_ms':
            return f'{val} {t("ms")}' if val is not None else t('n_a')
        if arg == 'phrase_tail_ms':
            return f'{val} {t("ms")}' if val is not None else t('n_a')
        if arg == 'wake_sensitivity':
            return t('wake_sensitivity_' + str(val)) if f'wake_sensitivity_{val}' in UI['en'] else str(val)
        if arg == 'wake_confirm':
            return t('on') if val else t('off')
        if arg == 'wake_model_size':
            return t('w_' + str(val)) if f'w_{val}' in UI['en'] else str(val)
        if arg == 'wake_ear':
            return t('we_' + str(val)) if f'we_{val}' in UI['en'] else str(val)
        if arg == 'wake_judge_log':
            return t('on') if val else t('off')
        if arg == 'speaker_threshold':
            return f'{float(val):.2f}' if val is not None else t('n_a')
        if arg == 'speaker_min_ms':
            return f'{val} {t("ms")}' if val is not None else t('n_a')
        if arg == 'speaker_join_policy':
            return t('sp_' + str(val)) if f'sp_{val}' in UI['en'] else str(val)
        if arg == 'music_source':
            return t('m_' + str(val)) if f'm_{val}' in UI['en'] else str(val)
        if arg == 'intents_log_level':
            return t('il_' + str(val)) if f'il_{val}' in UI['en'] else str(val)
        if arg == 'user_intents_require_signature':
            return t('on') if val else t('off')
        if arg == 'stt_mic':
            if not val:
                return t('mic_auto')
            for m in self.mics:
                if m.get('name') == val:
                    return m.get('label') or val
            return str(val)
        if arg == 'outfit':
            return t('o_' + str(val)) if f'o_{val}' in UI['en'] else str(val).title()
        if arg == 'chat_model':
            name = str(val or '').split('/')[-1].split(':')[0]   # the short, human part
            return name or t('n_a')
        if arg == 'chat_provider':
            rec = llm.get(self.settings, val) or {}
            return str(rec.get('name') or val or t('n_a'))
        if arg == 'chat_fallback_provider':
            rec = llm.get(self.settings, val) or {}
            return str(rec.get('name') or val or t('off'))
        if arg == 'chat_fallback_model':
            return str(val).split('/')[-1].split(':')[0] or t('n_a')
        if arg == 'chat_quick':
            return t('on') if val else t('off')
        return str(val)

    def toggle_pin(self):
        """middle click on her: stay out / hide again (also a row in the settings)"""
        if self.sleeping:
            return
        on = not self.settings.get('pinned')
        self.settings['pinned'] = on
        self.requests.append(('save_settings',))
        if on:
            self.stay = False
            self.pop(True)
        self.say('pin_on' if on else 'pin_off')

    def go_home(self):
        self.close_all()
        self.mode = 'docked'
        self.state['mode'] = 'docked'
        self.dock_x = self.clamp_x(self.W - EDGE_MARGIN * self.S - self.meta.bw * self.S / 2)
        self.state['dock_x'] = None
        self.x.to(self.dock_x, 9.0, 0.8)
        self.y.to(self.H, 9.0, 0.8)
        self.yoff.snap(0)
        self.out = True
        self.stay = False
        self.requests.append(('save',))
        self.say('home')

    def close_all(self):
        if self.pending_permission:          # closing the popup is a refusal
            self.answer_permission('deny', 'voice')
        if self.pile:
            self.leave_box()
        self.pile = None
        self.menu = None
        self.close_radial()
        self.pile_t.to(0, 18.0, 1.0)
        self.conversation_close('hidden')   # no dangling dialogue behind the UI

    def leave_box(self):
        """she hops off the box back to where she was"""
        self.pile = None
        self.pile_t.to(0, 18.0, 1.0)
        if self.mode == 'docked':
            self.x.to(self.dock_x, 12.0, 0.75)
            self.y.to(self.H, 12.0, 0.75)
        elif self.mode == 'air' and self.state.get('air'):
            ax, ay = self.state['air']
            self.x.to(ax, 10.0, 0.7)
            self.y.to(ay, 10.0, 0.7)

    # ------------------------------------------------------------------ sleep / world
    def set_sleep(self, on, nap=False):
        """on: asleep (Do Not Disturb) or, with nap=True, just dozing because you are away"""
        if on and not nap and self.nap:
            self.nap = False                  # Do Not Disturb takes over from the nap
        if not on and not nap and self.nap:
            return                            # a stale DND-off must not wake a napping Yumi
        if on == self.sleeping:
            return
        if on:
            self.conversation_close('sleep')
            self.close_all()
            if self.mode != 'docked':
                self.mode = 'docked'
                self.x.to(self.dock_x, 9.0, 0.8)
                self.y.to(self.H, 9.0, 0.8)
            self.say('nap' if nap else 'sleep')
            self.sleeping = True
            self.sleep_since = self.now
            self.out = False
            self.yoff.to(self.hidden_off(), 10.0, 1.0)
        else:
            self.sleeping = False
            self.yoff.to(0, 16.0, 0.62)
            self.out = True
            self.say('nap_wake' if nap else 'wake')

    sleep_since = 0.0
    peek = False

    def world(self, event, **kw):
        """system events: charger_on/off, battery_low, wifi_on/off, download, screenshot (music: no words, only her dance)"""
        if event == 'beat':
            self.beat = max(kw['level'], self.beat * 0.8)     # up at once, down over a few frames
            return
        if event == 'music':
            self.beat = 0.0
            self.music = kw.get('playing', False)
            return
        self.say(event, **kw)

    # ------------------------------------------------------------------ pointer
    def motion(self, x, y):
        self.pointer = (x, y)
        if self.ring_drag:
            self.ring_drag_to(x, y)
            return
        if self.mode == 'held':
            if self.last_ptr:
                dt = max(1e-3, self.now - self.last_ptr[2])
                v = (x - self.last_ptr[0]) / dt
                self.held_v = self.held_v * 0.7 + v * 0.3
            self.last_ptr = (x, y, self.now)
            self.held_ptr = (x, y)
            return
        if self.press and self.press['on'] == 'her' and not self.press.get('moved'):
            if math.hypot(x - self.press['x'], y - self.press['y']) > DRAG_START * self.S:
                self.pick_up()
                return
        if self.mode == 'docked' and not self.out and not self.sleeping:
            if inside(self.hits.get('moth'), x, y):
                self.moth.startle_until = self.now + 0.35
                self.pop(True)
        if self.sleeping and inside(self.hits.get('her'), x, y):
            self.yoff.to(0, 12.0, 0.8)
        self.hover_cards(x, y)
        self.timer_hover(x, y)
        self.extras_motion(x, y)

    def leave(self):
        self.pointer = None
        self.hover_cards(-1, -1)
        self.timer_hover(-1e9, -1e9)

    def press_at(self, button, x, y, n=1):
        self.pointer = (x, y)
        tm = self.timer
        if tm and tm.get('edit') and not inside(self.hits.get('timer'), x, y):
            self.timer_apply()
            self.kb_hover = False
        on = self.what_at(x, y)
        if self.form and not (on and on.startswith('btn:')):
            on = None                                 # the form is modal: she stays put under it
        self.ring_grab(on, button)
        if n >= 2 and on == 'her' and button == 1:
            self.click_at = None
            self.press = None
            if self.sleeping:
                return
            self.go_home()
            return
        self.press = {'button': button, 'x': x, 'y': y, 't': self.now, 'on': on}

    def release_at(self, button, x, y):
        p, self.press = self.press, None
        if self.mode == 'held':
            self.drop_her(x, y)
            return
        if self.ring_drag:
            self.ring_drop()
            return
        if not p:
            return
        on = p['on']
        if on == 'her':
            if button == 3:
                self.toggle_radial()
            elif button == 2:
                self.toggle_pin()
            elif button == 1:
                self.click_at = self.now + DOUBLE
                self.click_on = 'her'
            return
        if on == 'moth':
            self.pop(True)
            return
        if on and on.startswith('btn:'):
            idx = int(on[4:])
            if idx < len(self.buttons):
                _r, action, arg = self.buttons[idx]
                self.do(action, arg)
            return
        if on and on.startswith('card:'):
            i = int(on[5:])
            if i < len(self.cards) and self.cards[i]['path']:
                path = self.cards[i]['path']
                if button == 3:
                    self.open_card_menu(path)
                else:
                    self.requests.append(('open', path))
                    self.say('open', file=Path(path).name)

    def what_at(self, x, y):
        for i, (r, _a, _g) in enumerate(self.buttons):
            if inside(r, x, y):
                return f'btn:{i}'
        for i, c in enumerate(self.cards):
            if inside(c['rect'], x, y):
                return f'card:{i}'
        if inside(self.hits.get('her'), x, y):
            return 'her'
        if inside(self.hits.get('moth'), x, y):
            return 'moth'
        return None

    def pick_up(self):
        if self.sleeping:
            return
        self.close_all()
        self.click_at = None
        self.mode = 'held'
        self.out = True
        self.yoff.snap(0)
        self.held_ptr = self.pointer or (self.x.x, self.y.x)
        self.held_v = 0.0
        self.swing.snap(0)
        self.last_ptr = None
        if self.press:
            self.press['moved'] = True
        self.say('pickup')

    def drop_her(self, x, y):
        S = self.S
        # where her feet would be standing with the scruff at the pointer
        cx, cy = self.meta.crown
        foot_y = y - cy * S + 3 * S + self.meta.bh * S
        fx = self.clamp_x(x)
        if self.H - foot_y < DOCK_SNAP * S:
            self.mode = 'docked'
            self.dock_x = fx
            self.state['mode'] = 'docked'
            self.state['dock_x'] = fx
            self.x.snap(fx)
            self.y.snap(min(foot_y, self.H))
            self.y.to(self.H, 14.0, 0.7)
            self.yoff.snap(0)
            self.out = True
            self.say('dock')
        else:
            pose_h = self.meta.size['shy:0'][1] * S
            fy = min(max(foot_y, pose_h + 4 * S), self.H - DOCK_SNAP * S - 1)
            self.mode = 'air'
            self.state['mode'] = 'air'
            self.state['air'] = [fx, fy]
            self.x.snap(fx)
            self.y.snap(fy)
            self.say('air')
        self.requests.append(('save',))

    # ------------------------------------------------------------------ pile of files
    def pile_items(self):
        if self.pile == 'shelf':
            items = [p for p in self.state.get('shelf', []) if self.exists(p)]
        else:
            items = [str(p) for p in self.recent(MAX_CARDS)]
        return items[:MAX_CARDS]

    def toggle_pile(self, which='recent'):
        if self.pile == which:
            self.close_all()
            return
        self.menu = None
        if self.mode == 'docked' and not self.out:
            self.pop(True)
        if not self.pile:
            # the box lands under her; the spilled files go to the roomier side
            S, P = self.S, self.P
            bw = self.meta.size['prop:box'][0] * S
            side = 'left' if self.x.x > self.W / 2 else 'right'
            room = CARD_W * P + 12 * P
            lo = bw / 2 + (room if side == 'left' else 0) + 8 * S
            hi = self.W - bw / 2 - (room if side == 'right' else 0) - 8 * S
            cx = self.x.x
            if self.sleeping:          # she sleeps on: the box lands beside her, not under her
                gap = (self.meta.size['sleep:0'][0] * S + bw) / 2
                cx += -gap if side == 'left' else gap
            self.pile_cx = min(max(cx, lo), max(lo, hi))
            self.pile_side = side
        self.pile = which
        self.pull.clear()
        self.info = {}
        self.pile_t.to(1, 12.0, 0.75)
        self.away_since = None
        if not self.pile_items() and which == 'recent':
            self.say('pile_empty')

    pile_side = 'left'

    def box_geom(self):
        """(image x, image y, w, h) of the box; it rises from below the edge"""
        S = self.S
        bw, bh = self.meta.size['prop:box']
        t = min(max(self.pile_t.x, 0.0), 1.2)
        return self.pile_cx - bw * S / 2, self.H - bh * S * t, bw * S, bh * S

    def seat(self):
        """where her foot goes when she sits on the box (box fully up)"""
        S = self.S
        bw, bh = self.meta.size['prop:box']
        top = self.H - bh * S + BOX_TOP * S
        h = self.meta.size['sit:0'][1]
        return self.pile_cx, top + (h - SIT_SEAT) * S

    def hover_cards(self, x, y):
        for i, c in enumerate(self.cards):
            self.pull[c['path'] or i] = 1.0 if inside(grow(c['rect'], 2), x, y) else 0.0

    def open_card_menu(self, path):
        self.menu_for_files([path], anchor='card')

    # ------------------------------------------------------------------ menus
    def toggle_menu(self):
        self.toggle_radial()

    def open_menu(self, kind, data=None):
        t = lambda k, **kw: tr(self.settings, k, **kw)
        rows = []
        title = None
        if kind == 'main':
            rows = [('pile', 'recent', t('recent')), ('pile', 'shelf', t('shelf')),
                    ('pipette', None, t('pipette'))]
            if self.state.get('colors'):
                rows.append(('chips', None, ''))
            rows.append(('wake', None, t('wake')) if self.sleeping else ('sleep', None, t('sleep')))
            rows.append(('set', 'wake_ears', t('ears')))
            rows.append(('clock_status', None, self.clock_status_text()))
            rows.append(('menu', 'settings', t('settings')))
            if self.mode != 'docked' or abs(self.dock_x - self.clamp_x(
                    self.W - EDGE_MARGIN * self.S - self.meta.bw * self.S / 2)) > 4:
                rows.append(('home', None, t('home')))
            rows.append(('quit', None, t('quit')))
        elif kind == 'settings':
            # the settings come in a few small groups
            rows = [('menu', 'set_her', t('cat_her')), ('menu', 'set_sound', t('cat_sound')),
                    ('menu', 'set_music', t('cat_music')),
                    ('menu', 'set_ears', t('cat_ears')), ('menu', 'set_look', t('cat_look')),
                    ('menu', 'set_lang', t('cat_lang')), ('menu', 'set_chat', t('cat_chat')),
                    ('menu', 'set_web', t('cat_web')),
                    ('ring_edit', None, t('cat_ring')),
                    ('tour_again', None, t('tour_again')), ('restart', None, t('restart'))]
            home_x = self.clamp_x(self.W - EDGE_MARGIN * self.S - self.meta.bw * self.S / 2)
            if self.mode != 'docked' or abs(self.dock_x - home_x) > 4:
                rows.append(('home', None, t('home')))
            rows.append(('quit', None, t('quit')))
            rows.append(('menu', 'main', t('back')))
        elif kind == 'set_her':
            rows = [('set', 'pinned', t('pinned')), ('set', 'reactions', t('reactions')),
                    ('set', 'chatter', t('chatter')), ('set', 'chatter_facts', t('chatter_facts')),
                    ('set', 'hourly_chimes', t('hourly_chimes')),
                    ('set', 'idle_nap', t('idle_nap')), ('set', 'breaks', t('breaks')),
                    ('menu', 'settings', t('back'))]
        elif kind == 'set_sound':
            s = self.settings
            rows = [('set', 'voice_kind', t('voice_kind')), ('set', 'voice_vol', t('voice'))]
            if (s.get('voice_kind') or 'blips') == 'tts':
                rows += [('set', 'tts_ru_speaker', t('tts_ru_speaker')),
                         ('set', 'tts_en_speaker', t('tts_en_speaker')),
                         ('set', 'voice_en_ru', t('voice_en_ru')),
                         ('set', 'tts_pitch', t('tts_pitch')),
                         ('set', 'tts_ru_model', t('tts_ru_model'))]
            rows.append(('sound_pick', None, t('timer_sound')))
            if s.get('timer_sound'):
                rows.append(('sound_reset', None, t('sound_reset')))
            rows += [('sound_test', None, t('sound_test')), ('menu', 'settings', t('back'))]
        elif kind == 'set_music':
            # the addresses and passwords live in ~/.config/yumi/settings.json
            # (music_jellyfin, music_jellyfin_user, music_jellyfin_password,
            # music_jellyfin_key, music_dirs, music_server) — like weather_city
            rows = [('set', 'music_source', t('music_source')),
                    ('set', 'music_skill', t('music_skill')),
                    ('menu', 'settings', t('back'))]
        elif kind == 'set_ears':
            # the mic list is fetched once: «Find the microphone» looks again after it changed
            if not self.mics and 'stt_mic' not in self.unavailable:
                self.requests.append(('mics',))
            rows = [('set', 'wake_ears', t('wake_ears')),
                    ('set', 'speaker_verify', t('speaker_verify')),
                    ('set', 'name_duck', t('name_duck')),
                    ('set', 'stt_engine', t('stt_engine'))]
            if (self.settings.get('stt_engine') or 'whisper') == 'whisper':
                # the whisper ear's size: with the nemotron ear named, this row does nothing
                rows.append(('set', 'stt_size', t('stt_size')))
            rows += [('set', 'stt_mic', t('stt_mic')), ('set', 'stt_echo', t('stt_echo')),
                    ('set', 'stt_early_read', t('stt_early_read')),
                    ('set', 'stt_stream', t('stt_stream')),
                    ('set', 'phrase_tail_ms', t('phrase_tail_ms')),
                    ('set', 'tap_ears', t('tap_ears')), ('set', 'wake_sensitivity', t('wake_sensitivity')),
                    ('set', 'wake_confirm', t('wake_confirm')), ('set', 'wake_ear', t('wake_ear')),
                    ('set', 'wake_model_size', t('wake_model_size')),
                    ('set', 'wake_judge_log', t('wake_judge_log'))]
            if self.settings.get('stt_stream'):
                rows += [('set', 'stt_stream_engine', t('stt_stream_engine')),
                         ('set', 'stt_partial_interval_ms', t('stt_partial_interval_ms'))]
            rows.append(('acquaintance', None, t('acquaintance')))
            if self.settings.get('speaker_verify'):
                rows += [('set', 'speaker_threshold', t('speaker_threshold')),
                         ('set', 'speaker_min_ms', t('speaker_min_ms')),
                         ('set', 'speaker_join_policy', t('speaker_join_policy')),
                         ('speaker_enroll', None, t('speaker_enroll')),
                         ('speaker_test', None, t('speaker_test')),
                         ('speaker_show_list', None, t('speaker_list')),
                         ('speaker_clear', None, t('speaker_clear'))]
            if self.mics:
                rows.append(('mic_refresh', None, t('mic_refresh')))
            rows.append(('menu', 'settings', t('back')))
        elif kind == 'speaker_list':
            title = t('speaker_list')
            for p in self.speaker_snapshot().get('profiles') or ():
                pid = str(p.get('id') or '')
                label = p.get('label') or pid
                if not pid:
                    continue
                rows.append(('speaker_rename', pid, f"{t('speaker_rename')}: {label}"))
                rows.append(('speaker_delete', pid, f"{t('speaker_delete')}: {label}"))
            if not rows:
                rows.append(('speaker_enroll', None, t('speaker_enroll')))
            rows.append(('menu', 'set_ears', t('back')))
        elif kind == 'set_look':
            s = self.settings
            rows = [('set', 'recolor', t('follow'))]
            if not s.get('recolor', True) or 'recolor' in self.unavailable:
                rows.append(('swatches', None, ''))
            rows.append(('set', 'outfit', t('outfit')))
            if self.monitors > 1:
                rows.append(('monitor', None, t('monitor')))
            rows.append(('menu', 'settings', t('back')))
        elif kind == 'set_lang':
            rows = [('set', 'ui_lang', t('ui_lang')), ('set', 'speech_lang', t('speech_lang')),
                    ('menu', 'settings', t('back'))]
        elif kind == 'set_chat':
            # GTK only switches the provider and the model of an existing record;
            # creating and editing providers lives in the web panel
            if not self.chat_models and 'chat_model' not in self.unavailable:
                self.requests.append(('chat_models',))
            rows = [('set', 'chat_provider', t('chat_provider')),
                    ('set', 'chat_model', t('chat_model')),
                    ('set', 'chat_fallback_provider', t('chat_fallback_provider')),
                    ('set', 'chat_fallback_model', t('chat_fallback_model')),
                    ('hint', None, t('fallback_hint')),
                    ('set', 'sassy', t('sassy')),
                    ('set', 'chat_think', t('chat_think')),
                    ('set', 'chat_stream', t('chat_stream')),
                    ('set', 'chat_history_n', t('chat_history_n')),
                    ('set', 'chat_memory', t('chat_memory')),
                    ('set', 'chat_one_thread', t('chat_one_thread')),
                    ('set', 'chat_commands_voice', t('chat_commands_voice')),
                    ('set', 'conversation_mode', t('conversation_mode')),
                    ('set', 'conversation_timeout_s', t('conversation_timeout_s')),
                    ('set', 'conversation_gap_reset_min', t('conversation_gap_reset_min')),
                    ('set', 'conversation_history_n', t('conversation_history_n')),
                    ('set', 'nlu', t('nlu')),
                    ('set', 'intents', t('intents')),
                    ('set', 'intents_log_level', t('intents_log_level')),
                    ('set', 'chat_quick', t('chat_quick')),
                    ('hint', None, t('providers_hint'))]
            if self.chat_models:        # the list may have grown stale: a way to look again
                rows.append(('chat_refresh', None, t('chat_refresh')))
            rows.append(('menu', 'settings', t('back')))
        elif kind == 'set_web':
            # the repository URL and signing keys are long text: they are edited on the
            # browser panel's «my phrases» page, which the shortcut below opens
            rows = [('set', 'web_panel', t('web_panel')),
                    ('set', 'user_intents_require_signature',
                     t('user_intents_require_signature'))]
            if self.settings.get('web_panel'):
                rows.append(('web_open', None, t('web_open')))
                rows.append(('web_chat', None, t('web_chat')))
                rows.append(('web_intents', None, t('web_intents')))
                rows.append(('web_copy', None, t('web_copy')))
                rows.append(('web_rotate', None, t('web_rotate')))
            rows.append(('menu', 'settings', t('back')))
        elif kind == 'files':
            paths = data['paths']
            kinds = {J.kind_of(p) for p in paths}
            media = len(kinds) == 1 and None not in kinds
            if media:
                rows.append(('menu', 'convert', t('convert')))
                rows.append(('menu', 'compress', t('compress')))
            shelf = self.state.get('shelf', [])
            if all(p in shelf for p in paths):
                rows.append(('unshelf', None, t('unkeep')))
            else:
                rows.append(('shelf', None, t('keep')))
            if len(paths) == 1:
                rows.insert(0, ('open', None, t('open')))
            rows.append(('close', None, t('cancel')))
            title = Path(paths[0]).name if len(paths) == 1 else t('files', n=len(paths))
        elif kind == 'convert':
            paths = data['paths']
            common = None
            for p in paths:
                ts = J.targets_for(p)
                common = ts if common is None else [x for x in common if x in ts]
            for fmt in common or []:
                rows.append(('job', ('convert', fmt), fmt.upper()))
            rows.append(('menu', 'files', t('back')))
            title = t('convert_to')
        elif kind == 'compress':
            paths = data['paths']
            for key in J.presets_for(paths[0]):
                rows.append(('job', ('compress', key), t(key)))
            rows.append(('menu', 'files', t('back')))
            title = t('compress_how')
        self.menu = {'kind': kind, 'rows': rows, 'title': title,
                     'data': data or (self.menu or {}).get('data')}
        self.away_since = None

    def menu_for_files(self, paths, anchor='her'):
        if self.pile:
            self.leave_box()
        if self.mode == 'docked' and not self.out:
            self.pop(True)
        self.open_menu('files', {'paths': list(paths)})

    def do(self, action, arg):
        data = (self.menu or {}).get('data') or {}
        if self.extras_do(action, arg):
            return
        if action == 'pile':
            self.menu = None
            self.close_radial()
            self.toggle_pile(arg)
        elif action == 'menu':
            if arg == 'main':
                self.menu = None
                self.open_radial()
            else:
                self.close_radial()
                self.open_menu(arg, data)
        elif action == 'pipette':
            self.menu = None
            self.close_radial()
            self.start_pipette()
        elif action == 'clock':
            self.close_radial()
            self.menu = None
            if self.visible() and not self.sleeping and not self.bubble:
                self.hourly()
        elif action == 'joke':
            self.close_radial()
            self.menu = None
            if self.visible() and not self.sleeping and not self.bubble and not self.thinking:
                lang = self.settings.get('speech_lang', 'en')
                self.thinking = True
                self.requests.append(('joke_ask',
                                      {'lang': lang,
                                       'text': 'анекдот' if str(lang) == 'ru' else 'a joke'}))
        elif action == 'timer':
            self.close_radial()
            self.timer_new()
        elif action == 'timer_toggle':
            self.timer_toggle()
        elif action == 'timer_stop':
            self.timer = None
            self.kb_hover = False
            self.requests.append(('sound_stop',))
        elif action == 'timer_edit':
            self.timer_edit()
        elif action == 'timer_reset':
            self.timer = None
            self.kb_hover = False
        elif action == 'chip':
            self.requests.append(('copy', arg))
            self.say('copied', hex=arg)
        elif action == 'listen':
            self.menu = None
            self.close_radial()
            if self.listening:          # one more click: she stops waiting for the phrase
                self.listening = False
                self.requests.append(('listen_stop',))
            elif self.say('listening'):
                self.listening = True
                self.requests.append(('listen', 15))
        elif action == 'music_control':
            self.music_control(arg)
            self.menu = None
            self.close_radial()
        elif action == 'sleep':
            self.menu = None
            self.close_radial()
            self.requests.append(('dnd', True))
        elif action == 'wake':
            self.menu = None
            self.close_radial()
            self.requests.append(('dnd', False))
        elif action == 'home':
            self.go_home()
        elif action == 'quit':
            self.requests.append(('quit',))
        elif action == 'restart':
            self.requests.append(('restart',))
        elif action == 'ears':
            # one click on the ring (or the menu row) closes or opens the ears:
            # the setting and the live wake loop always move together
            on = not bool(self.settings.get('wake_ears', True))
            self.settings['wake_ears'] = on
            self.requests.append(('save_settings',))
            self.requests.append(('wake_set', on))
            if not on:
                self.conversation_close('wake off')
            self.menu = None
            self.close_radial()
            self.say('ears_on' if on else 'ears_off')
        elif action == 'set':
            s = self.settings
            if arg in self.unavailable:
                return
            if arg in self.cycles():
                opts = self.cycles()[arg]
                cur = s.get(arg)
                s[arg] = opts[(opts.index(cur) + 1) % len(opts)] if cur in opts else opts[0]
                if arg == 'outfit':
                    self.requests.append(('outfit',))
            else:
                s[arg] = not s.get(arg, arg != 'pinned')
                if arg == 'pinned' and s[arg]:
                    self.pop(True)
            self.requests.append(('save_settings',))
            if arg == 'sassy':
                self.say('sassy_on' if s[arg] else 'sassy_off')
                if not s[arg]:
                    # the mode is off: its talks and jokes leave the diary together,
                    # and the mind stops carrying the brat's last turns
                    self.chat_history = []
                    self.requests.append(('memory_clear_sassy',))
            if arg == 'recolor':
                self.requests.append(('recolor',))
            if arg == 'wake_ears':
                self.requests.append(('wake_set', s[arg]))
                if not s[arg]:
                    self.conversation_close('wake off')
            if arg == 'conversation_mode':
                # turning the mode off must not leave a follow-up window hanging
                if not s[arg]:
                    self.conversation_close('setting')
                else:
                    self.conversation.timeout = float(s.get('conversation_timeout_s', 10))
            if arg == 'conversation_timeout_s':
                self.conversation.timeout = float(s[arg])
            if arg == 'tap_ears':
                self.requests.append(('tap_set', s[arg]))
            if arg == 'speaker_verify':
                if s[arg]:
                    self.say('speaker_on')
                else:
                    self.conversation.clear_participants()
                    self._pending_speaker = None
                    self._speaker_current = None
                    self._speaker_last_event = ''
                    self.say('speaker_off')
            if arg in ('voice_vol', 'voice_kind') and s[arg]:
                self.say_sample()
            if arg.startswith('tts_') and (s.get('voice_kind') or 'blips') == 'tts':
                self.say_sample()
            if arg == 'chat_provider':
                try:
                    llm.select(self.settings, s[arg])   # same selection as the panel
                except ValueError:
                    pass
                self.chat_models = []       # refetch for the new provider
                self.requests.append(('chat_models',))
            if arg == 'chat_fallback_provider':
                s['chat_fallback_model'] = ''   # like the main provider
            self.open_menu(self.menu['kind'] if self.menu else 'settings', data)
        elif action == 'monitor':
            self.requests.append(('monitor_next',))
        elif action == 'sound_pick':
            self.requests.append(('pick_sound',))
        elif action == 'sound_reset':
            self.settings['timer_sound'] = None
            self.requests.append(('save_settings',))
            self.requests.append(('sound', 'timer'))
            self.open_menu('set_sound', data)
        elif action == 'sound_test':
            self.requests.append(('sound', 'timer'))
        elif action == 'chat_refresh':
            self.requests.append(('chat_models',))
        elif action == 'web_open':
            self.menu = None
            self.requests.append(('web_open',))
        elif action == 'web_chat':
            self.menu = None
            self.close_radial()
            self.requests.append(('web_chat',))
        elif action == 'web_intents':
            self.menu = None
            self.close_radial()
            self.requests.append(('web_intents',))
        elif action == 'web_copy':
            self.requests.append(('web_copy',))
        elif action == 'web_rotate':
            self.requests.append(('web_rotate',))
        elif action == 'speaker_show_list':
            self.open_menu('speaker_list')
        elif action == 'acquaintance':
            self.menu = None
            self.close_radial()
            self.acquaintance_begin()
        elif action in ('speaker_enroll', 'speaker_test', 'speaker_clear',
                        'speaker_delete', 'speaker_rename'):
            self.menu = None
            self.close_radial()
            self.requests.append((action, data.get('id')
                                  if action in ('speaker_delete', 'speaker_rename') else None))
        elif action == 'mic_refresh':
            self.unavailable.discard('stt_mic')     # a new look, whatever the last one found
            self.requests.append(('mics',))
        elif action == 'hue':
            self.settings['hue'] = arg
            self.requests.append(('save_settings',))
            self.requests.append(('recolor',))
        elif action == 'open':
            for p in data.get('paths', []):
                self.requests.append(('open', p))
            self.menu = None
        elif action == 'shelf':
            shelf = self.state.setdefault('shelf', [])
            for p in data.get('paths', []):
                if p not in shelf:
                    shelf.insert(0, p)
            del shelf[40:]
            self.requests.append(('save',))
            names = data.get('paths', [])
            self.say('shelf_add', file=Path(names[0]).name if names else '')
            self.menu = None
        elif action == 'unshelf':
            shelf = self.state.setdefault('shelf', [])
            for p in data.get('paths', []):
                if p in shelf:
                    shelf.remove(p)
            self.requests.append(('save',))
            names = data.get('paths', [])
            self.say('shelf_remove', file=Path(names[0]).name if names else '')
            self.menu = None
        elif action == 'job':
            op, a = arg
            for p in data.get('paths', []):
                self.requests.append(('job', op, p, a))
            self.say('job_start')
            self.menu = None
        elif action == 'card_btn':
            what, path = arg
            if what == 'star':
                shelf = self.state.setdefault('shelf', [])
                if path in shelf:
                    shelf.remove(path)
                    self.say('shelf_remove', file=Path(path).name)
                else:
                    shelf.insert(0, path)
                    self.say('shelf_add', file=Path(path).name)
                self.requests.append(('save',))
            else:
                self.menu_for_files([path])
                self.open_menu(what, {'paths': [path]})
        elif action == 'tab':
            self.pile = arg
            self.pull.clear()
        elif action == 'close':
            self.menu = None

    # ------------------------------------------------------------------ pipette, drops, jobs
    def start_pipette(self):
        self.pipette = True
        self.say('pipette_start')
        self.requests.append(('pipette',))

    # ------------------------------------------------------------------ conversation mode
    def conversation_enabled(self):
        # the follow-up listener lives inside the wake loop, so there must be a
        # loop to own the microphone; a dialogue cannot run with wake switched off
        return (bool(self.settings.get('conversation_mode', False))
                and bool(self.settings.get('wake_ears', False))
                and not self.sleeping)

    def conversation_begin(self, source='chat'):
        """a chat answer is on its way: keep the door open for a follow-up.

        Only chat answers open a dialogue — «громкость 30» must not leave her
        waiting for a phrase nobody is going to say (hand-off §3.4).
        """
        if not self.conversation_enabled():
            return False
        opened = self.conversation.begin(
            self.now, source,
            timeout=self.settings.get('conversation_timeout_s', 10))
        pid = getattr(self, '_pending_speaker', None)
        if opened and pid:
            self.conversation.add_participant(pid)
            self._pending_speaker = None
        return opened

    def conversation_extend(self, source='chat'):
        """a phrase arrived inside the window: the dialogue stays open"""
        return self.conversation.extend(self.now, source)

    def conversation_close(self, reason=''):
        """close the window and tell the app to release the microphone"""
        if not self.conversation.close(reason):
            return False
        self.requests.append(('conversation_stop',))
        return True

    def conversation_due(self):
        return self.conversation.due(self.now)

    def conversation_snapshot(self):
        return self.conversation.snapshot(self.now)

    # ------------------------------------------------------------------ who is speaking
    def _voice_label(self, pid):
        """a profile's label for the chat history; a missing one stays an id"""
        if not pid:
            return None
        try:
            from . import speaker as voices
            labels = {str(p.get('id')): p.get('label')
                      for p in (voices.snapshot(reload=True).get('profiles') or [])}
            return labels.get(str(pid)) or str(pid)
        except Exception:                   # noqa: BLE001 - never break a chat over a label
            return str(pid)

    def _speaker_card(self, pid, status='known', score=0.0):
        """the public card of a voice: an id and a label, never an embedding"""
        try:
            score = round(float(score or 0.0), 3)
        except (TypeError, ValueError):
            score = 0.0
        return {'id': str(pid), 'label': self._voice_label(pid),
                'status': str(status), 'score': score}

    def _speaker_remember(self, spk):
        """the wake word always belongs in the current dialogue: remember its
        voice now, before her answer opens the follow-up window"""
        if not self.settings.get('speaker_verify', False) or not isinstance(spk, dict):
            return
        pid = spk.get('joined_id') or (spk.get('id') if spk.get('status') == 'known' else None)
        if not pid:
            return
        self._pending_speaker = str(pid)
        self._speaker_current = self._speaker_card(
            pid, 'known' if spk.get('status') == 'known' else 'joined', spk.get('score'))
        self._speaker_last_event = 'joined' if spk.get('joined_id') else 'recognized'
        if self.conversation.active:
            self.conversation.add_participant(str(pid))

    def speaker_snapshot(self):
        """what the panel may see: profiles, participants, the last voice, no vectors"""
        try:
            from . import speaker as voices
            profiles = []
            for p in (voices.snapshot(reload=True).get('profiles') or []):
                row = {'id': str(p.get('id') or ''), 'label': str(p.get('label') or '')}
                info = p.get('info')
                if isinstance(info, dict) and info:
                    row['info'] = {k: str(v)[:256] for k, v in info.items() if isinstance(v, str) and v}
                profiles.append(row)
        except Exception:                   # noqa: BLE001 - a status call must never throw
            profiles = []
        conv = self.conversation.snapshot(self.now)
        return {
            'enabled': bool(self.settings.get('speaker_verify', False)),
            'profiles': profiles,
            'participants': list(conv.get('participants') or []),
            'current': getattr(self, '_speaker_current', None),
            'last_event': getattr(self, '_speaker_last_event', ''),
            'policy': str(self.settings.get('speaker_join_policy', 'addressed')),
        }

    def _same_dialogue_voice(self, pid):
        """the participant profile that is really the same voice as ``pid``.

        Wake auto-enrolment can leave several profiles of one person («Голос 4»
        and «Голос 9»).  A follow-up then matches a twin and the gate used to
        treat the owner as an outsider, closing the dialogue after one phrase.
        Profiles are compared by their own samples, not by the phrase score.
        """
        if not pid:
            return None
        try:
            from . import speaker as voices
            return voices.same_voice(pid, self.conversation.participants)
        except Exception:                   # noqa: BLE001 - a gate must never throw
            return None

    def _speaker_gate(self, text, raw, spk, join, wake=False):
        """'pass' — her words, 'join' — a newcomer, 'ignore' — somebody else's talk.

        Stop words are handled before this; a disabled feature or an old daemon
        with no speaker field takes the old path.  A voice already in the window
        may continue with any phrase, including a declarative one («самое
        популярное произведение автора»), because that is what a dialogue is.
        A known voice from outside the window joins when it addresses her; a
        newcomer needs the daemon's fresh profile, which the join policy
        controls.  A remark said to another person stays theirs.
        ``raw`` keeps the case and commas that ``drop_name()`` normalises away:
        «Борис, где ключи?» is an address to a person, not a question for her.
        """
        conv = self.conversation
        self.user_intents_check()
        hints = addressing.hints_from(getattr(self, 'custom', None),
                                      self.user_intents_phrases())
        route = addressing.route(text, hints)
        labels = [self._voice_label(pid) for pid in conv.participants]
        spoken = strip_wake_raw(raw, self.settings.get('wake_word') or 'юми')
        who = addressing.addressee(spoken, labels)
        conv.last_route = who if who == 'other' else route
        pid = spk.get('joined_id') or spk.get('id')
        self._speaker_current = (self._speaker_card(pid, spk.get('status', 'unknown'),
                                                    spk.get('score')) if pid else None)
        if who == 'other':
            # «Борис, где ключи?» is said to a person, not to her
            self._speaker_last_event = 'ignored'
            return 'ignore'
        status = spk.get('status')
        if status not in ('known', 'unknown'):
            # a disabled gate or an old daemon with no speaker verdict: the
            # pre-voice-print path still answers
            return 'pass'
        known_id = str(spk.get('id') or '')
        if status == 'known':
            if known_id in conv.participants:
                conv.participant_seen(known_id)
                self._speaker_last_event = 'recognized'
                return 'pass'          # a participant may continue with any phrase
            twin = self._same_dialogue_voice(known_id)
            if twin:
                # The same person was enrolled twice; the phrase landed on the
                # twin («Голос 9») instead of the profile that opened the
                # window («Голос 4»).  Answer as the participant, not as a
                # stranger, or the second phrase of every dialogue is lost.
                spk['id'] = twin
                conv.participant_seen(twin)
                self._speaker_last_event = 'recognized'
                return 'pass'
            if known_id and route != 'ignore':
                # A known voice from outside this dialogue asked her something:
                # several people may talk to one Yumi.  A declarative remark
                # is still somebody else's talk and does not join.
                conv.add_participant(known_id)
                conv.participant_seen(known_id)
                self._speaker_last_event = 'joined'
                return 'join'
            self._speaker_last_event = 'ignored'
            return 'ignore'
        # an unknown voice may join only after the daemon has enrolled it (the
        # join policy decides whether one addressed phrase or two are needed)
        policy = self.settings.get('speaker_join_policy', 'addressed')
        if (status == 'unknown' and join and spk.get('quality')
                and spk.get('joined_id') and policy != 'off'
                and route != 'ignore'):
            self._speaker_last_event = 'joined'
            return 'join'
        # an outsider cannot keep an open dialogue alive, wake word or no wake word
        self._speaker_last_event = 'ignored'
        return 'ignore'

    @staticmethod
    def _name_question(text):
        low = ' '.join(str(text or '').lower().split())
        if not low:
            return False
        pats = (
            'как меня зовут', 'как мое имя', 'как моё имя', 'моё имя', 'мое имя',
            'кто я', 'как меня звать', 'напомни как меня зовут',
            'what is my name', "what's my name", 'whats my name',
            'who am i', 'what am i called', 'my name',
        )
        if any(p in low for p in pats):
            # avoid "как меня зовут в игре/..." unlikely but cheap guard
            return True
        return False

    def acquaintance_begin(self, again=False):
        """A guided voice registration: Yumi explains, then records a voiceprint."""
        if self.listening:
            self.listening = False
            self.requests.append(('listen_stop',))
        self.note_pending = False
        self.menu = None
        self.close_radial()
        cur = getattr(self, '_speaker_current', None)
        if isinstance(cur, dict) and cur.get('id') and cur.get('status') == 'known':
            label = named_voice_label(cur.get('label') or self._voice_label(cur.get('id')))
            if label:
                self.say('acquaintance_already', label=label)
                return
            # A placeholder profile («Голос 1» from a wake word) is not an
            # acquaintance: let the guided interview learn the real name.
        self.say('acquaintance_again' if again else 'acquaintance_intro')
        self.requests.append(('speaker_acquaintance', None))

    # ------------------------------------------------------------------ her ears and her chat
    def heard(self, text, alt=None, followup=False):
        """the microphone gave its best: text is the phrase, '' for silence, None for no
        ears; alt is what vosk read while whisper read the tape — two ears, one phrase"""
        self.hearing_clear(keep_text=True)
        if not self.listening:
            return
        self.listening = False
        self.heard_text(text, wake=True, alt=alt, followup=followup)

    def wake_form(self, appear=True):
        """her name passed by («юми»): the moth that marks where she hides becomes
        the girl — asleep she rises from the blanket, hidden she comes out of the
        edge, right now: the transformation is the first thing the name does.
        A voice question waits for its answer: `appear=False` wakes her but keeps
        her at the edge until the first words and the first sound are ready."""
        if self.sleeping:
            nap = self.nap
            self.nap = False                # she was woken: the stale-DND guard
                                             # must not swallow it (moth_girl:768)
            self.set_sleep(False, nap=nap)  # yoff springs her up: the moth is the girl
        elif appear and self.mode == 'docked' and not self.out:
            self.pop(True)                  # the moth by the edge: she comes out

    def wake_up(self, text, alt=None, fallback=False, speaker=None):
        """her name was heard («юми»): text is what was said after it, '' when it was said alone;
        alt is what vosk read while whisper read the tape — two ears, one phrase;
        fallback says the name came from vosk rather than the trained ear,
        so a phrase that is not meant for her must stay out of the mind;
        speaker is the optional voice profile verdict from the ears daemon"""
        self.hearing_clear(keep_text=True)
        if self.listening:
            return                          # the mic is lent to a click-listen: not her name
        if self.thinking:
            return                          # an answer is in flight: the word is spent
        self.wake_form(appear=False)        # awake, but the reveal waits for words + sound
        self._speaker_remember(speaker)
        if text:
            self.heard_text(text, wake=True, alt=alt, fallback=fallback,
                            speaker=speaker)   # the question is whole
            return
        self._hear_source = 'voice'         # nothing was said: the next phrase is voice
        if self.say('woke_ask'):            # the name alone: she asks right away what you wanted
            self.listening = True
            self.requests.append(('listen', 15))

    def music_send(self, music_cmd, lang='en'):
        """the music wish leaves this thread: the libraries' pair goes to the
        search away from her main thread (a search walks the network and her
        folders), the plain words to her own player at once"""
        if isinstance(music_cmd, tuple):   # the libraries: a song to find
            kind, query = music_cmd
            _mind_log(f'music {kind} {query!r}')
            self.thinking = True
            self.requests.append(('music_search',
                                  {'kind': kind, 'query': query,
                                   'lang': lang}))
        else:
            _mind_log(f'music {music_cmd}')
            self.music_control(music_cmd)

    def heard_text(self, text, wake=False, alt=None, fallback=False, followup=False,
                   speaker=None, join=False):
        """into her mind, whatever the ears' way was; wake is True when the phrase
        came right after her name («юми ...») or after she asked what you wanted;
        followup marks a phrase heard in conversation mode — no name was said,
        the window is simply still open; alt is the other reading (vosk's) when
        the first one was whisper's; fallback marks a phrase the trained ear did
        not hear the name of — such a text is only answered when it is clearly
        meant for her (yumi/addressing.py). speaker is the optional voice verdict
        of the ears daemon; join says a follow-up may add a new participant."""
        if text is None:                # the ears are not set up (tools/stt_setup.sh)
            self.note_pending = False
            self.say('ears_fail')
            return
        text = ' '.join(str(text or '').split())
        raw = text                      # the unnormalised phrase, for addressee()
        alt = ' '.join(str(alt or '').split()) if alt else ''
        # the ears sometimes keep her name in the phrase («Юми, время!», «юмию»
        # for «юми»): a first word that is her name goes, the rest is the question
        name = ' '.join(str(self.settings.get('wake_word') or 'юми').split()).lower()
        text, alt = drop_name(text, name), drop_name(alt, name)
        _mind_log(f'heard {text!r} (vosk: {alt!r}, wake: {wake}, fallback: {fallback})')
        if not text:
            self.note_pending = False
            if followup:
                self.conversation_close('silence')   # quiet in the window: no scolding
            else:
                self.say('heard_nothing')
            return
        ctx = getattr(self, '_chat_command', None)
        if isinstance(ctx, dict):
            if ctx.get('fresh'):
                ctx['fresh'] = False
            elif not ctx.get('async') or ctx.get('done'):
                self._chat_command = None   # a new phrase means the previous command is over
        # «стоп» overrides everything, even her own voice. drop_name() has taken
        # the head off, but the hear-say spellings still count for a joined shout.
        if stop_command(text, _wake_spellings(self.settings.get('wake_word'))):
            self.stop_all()
            return
        gate_active = (followup and isinstance(speaker, dict)
                       and bool(self.settings.get('speaker_verify', False)))
        if gate_active:
            verdict = self._speaker_gate(text, raw, speaker, join, wake=wake)
            if verdict == 'ignore':
                # Another voice or the room: no answer, no bubble, no voice, and
                # no extension of the dialogue.  Keep the window itself open for
                # its remaining time so a nearby TV cannot end a real
                # conversation.  followup_listen() had set waiting_answer before
                # handing the phrase here; it must be cleared or the wake loop
                # would park until something else closed the dialogue.
                _mind_log('speaker gate: not for me '
                          f'(status={speaker.get("status")}, '
                          f'id={speaker.get("id")}, score={speaker.get("score")}, '
                          f'quality={speaker.get("quality")}, '
                          f'in_dialogue={sorted(str(p) for p in self.conversation.participants)})')
                self.conversation.waiting_answer = False
                return
            if verdict == 'join':
                pid = str(speaker.get('joined_id') or speaker.get('id') or '')
                if pid and self.conversation.add_participant(pid) \
                        and speaker.get('joined_id'):
                    self.say('speaker_joined')   # one hint, the first time we hear them
        if followup:
            # a real phrase in the window: the dialogue stays open a little longer
            self.conversation_extend('voice')
        if self.pending_permission:       # the next word answers «Run it?»
            said = set(nlu.normalize(text))
            decisions = []
            if said & CONFIRM_NO:
                decisions.append('deny')
            if said & CONFIRM_YES:
                decisions.append('once')
            extra = permissions.spoken_answer(text)
            if extra:
                decisions.append(extra)
            decision = permissions.negative_wins(decisions)
            if decision:
                self.answer_permission(decision, 'voice')
                return
            self.pending_permission = None  # an unrelated phrase: ask it anew below
        if self.note_pending:              # she just asked what to write down
            self.note_pending = False
            if self.settings.get('notes_voice', True):
                self.thinking = True
                self.requests.append(('note_voice', {'action': 'add', 'text': text}))
                return
        lang = self.settings.get('speech_lang', 'en')
        # Music first: «включи музыку» is her own library, «пауза» quiets what
        # plays — the built-in skill owns the sayings before any custom button,
        # whose «playerctl play-pause» would only toggle a stranger's player
        # (and that is a lie in a quiet room: nothing to pause, nothing to resume)
        if self.settings.get('music_skill', True):
            music_cmd = music_control_text(text, lang)
            if not music_cmd and alt and alt != text:
                music_cmd = music_control_text(alt, lang)   # the other ear's reading
            if not music_cmd and wake:      # only the number made it through the ears:
                n = bare_volume(text) or (bare_volume(alt) if alt else None)
                music_cmd = f'volume {n}' if n else None
            if music_cmd:
                self.music_send(music_cmd, lang)
                return
        if self.voice_intent(text, alt):   # the user's own commands, no mind needed
            return
        if self.settings.get('music_skill', True):
            # neither a music word in the phrase nor a custom command on it:
            # «включи рамштайн» — a bare name beside her verb, she looks for it
            # in the library. A phrase the buttons claim never comes here
            # («включи свет» is theirs), so a guess is free of their cares
            pair = music_control_text(text, lang, guess=True)
            if not pair and alt and alt != text:
                pair = music_control_text(alt, lang, guess=True)
            if pair:
                self.music_send(pair, lang)
                return
        if self.settings.get('notes_voice', True):
            wish = notes.voice_intent(text)
            if not wish and alt and alt != text:
                wish = notes.voice_intent(alt)
            if wish:
                if wish.get('action') == 'add' and not wish.get('text'):
                    self.note_pending = True
                    self.say('note_what')
                    self.listening = True
                    self.requests.append(('listen', 15))
                    return
                self.thinking = True
                self.requests.append(('note_voice', wish))
                return
        if chat.time_question(text):       # the clock she reads herself, no mind needed
            self.say('chat_time', time=chat.the_time(lang))
            return
        if chat.status_question(text) or (alt and alt != text
                                          and chat.status_question(alt)):
            line, spoken = self.status_report(lang)
            self.say_text(line, spoken=spoken)
            return
        where = chat.weather_question(text)
        if where is not None:              # the weather is worth one little peek outside
            if not where:                  # no place named: her city from the settings,
                where = str(self.settings.get('weather_city') or '').strip()   # or her own window
            self.thinking = True
            self.requests.append(('weather_ask',
                                  {'where': where, 'when': chat.weather_when(text)}))
            return
        if chat.joke_question(text):       # a joke: her mind makes one up fresh, not from the chat
            self.thinking = True
            self.requests.append(('joke_ask', {'lang': lang, 'text': text}))
            return
        if chat.params_question(text):     # «юми, твои параметры»: she names herself
            self.say_text(self.params_report(lang))
            return
        if acquaintance_command(text) or (alt and alt != text and acquaintance_command(alt)):
            self.acquaintance_begin()
            return
        name_q = self._name_question(text) or (self._name_question(alt) if alt and alt != text else None)
        if name_q:
            cur = getattr(self, '_speaker_current', None)
            label = ''
            if isinstance(cur, dict) and cur.get('id'):
                label = str(cur.get('label') or self._voice_label(cur.get('id')) or '').strip()
            if not label:
                # try first profile if any
                try:
                    from . import speaker as voices
                    profs = voices.snapshot(reload=False).get('profiles') or []
                    if len(profs) == 1:
                        label = str(profs[0].get('label') or '').strip()
                except Exception:
                    pass
            label = named_voice_label(label)
            if label:
                if lang == 'ru':
                    self.say_text(f'Тебя зовут {label}.', voice=True)
                else:
                    self.say_text(f'Your name is {label}.', voice=True)
            else:
                if lang == 'ru':
                    self.say_text('Мы ещё не знакомы. Скажи «Юми, давай познакомимся», и я запомню твоё имя.', voice=True)
                else:
                    self.say_text("We haven't met yet. Say “Yumi, let's get acquainted” and I'll remember your name.", voice=True)
            return
        # your own rules come last among the commands: they never steal a
        # built-in skill, a ring button or the ONNX fallback above
        if self.voice_user_intent(text, alt):
            return
        if fallback:
            # the name came from the small ear: a command above already ran, and a
            # phrase that is not addressed to her must not wake the mind for nothing
            hints = addressing.hints_from(self.custom, self.user_intents_phrases())
            kind = addressing.route(text, hints)
            if kind == 'ignore' and alt and alt != text:
                kind = addressing.route(alt, hints)
            if kind == 'ignore':
                _mind_log('fallback: not addressed, silent')
                return
            # it is for her: the answer below brings her out alone — her bubble
            # never repeats the user's phrase
        _mind_log('chat')
        # A long silence means a new dialogue: last week's voice chat must not
        # dominate this question.  The diary still recalls relevant old lines
        # (yumi/memory.py), so forgetting the thread here loses no memory.
        limit, fresh = dialogue.context_window(
            self.now, self.last_chat_exchange_at, self.conversation.active,
            self.settings.get('chat_history_n', 10),
            self.settings.get('conversation_history_n', 20),
            float(self.settings.get('conversation_gap_reset_min', 15)) * 60.0)
        if fresh:
            self.chat_history = []
        self.last_chat_exchange_at = self.now
        entry = {'role': 'user', 'content': text}
        if gate_active or (isinstance(speaker, dict)
                           and self.settings.get('speaker_verify', False)):
            pid = str(speaker.get('id') or speaker.get('joined_id') or '')
            if pid:
                entry['speaker'] = pid
                entry['speaker_label'] = self._voice_label(pid)
        source = str(getattr(self, '_hear_source', 'voice') or 'voice')
        self._hear_source = 'voice'          # one phrase, one source
        self.chat_history.append(entry)
        del self.chat_history[:-limit]  # the recent turn goes along; in an active
                                        # dialogue the window is a little wider
        # The mind gets a signed line, the panel and the diary keep the plain
        # words: an extra JSON key in a provider message is not portable.
        history = []
        for item in self.chat_history:
            msg = {'role': item['role'], 'content': item.get('content', '')}
            label = item.get('speaker_label') if item['role'] == 'user' else None
            if label:
                msg['content'] = f'{label}: {msg["content"]}'
            history.append(msg)
        # The second ear helps the local command matcher above, but it never
        # goes into the chat prompt.  A system note with both readings made the
        # mind discuss «первое/второе ухо» instead of answering the question —
        # the phrase that reached her was enough, and the other reading stays
        # a local hint only (never a line the model has to arbitrate).
        meta = {'text': text, 'source': source}
        if entry.get('speaker'):
            meta['speaker'] = str(entry['speaker'])
        if entry.get('speaker_label'):
            meta['speaker_label'] = str(entry['speaker_label'])
        self.thinking = True
        self.conversation.waiting_answer = True   # hold the ears until this answer lands
        self.requests.append(('chat_ask', history, meta))

    def status_mind(self):
        """the provider that answers for her, whether it is reachable now and the
        model wired into her mind — the same record the panel's Providers page sees"""
        s = self.settings
        pid = str(s.get('chat_provider') or '')
        rec = llm.get(s, pid)
        model = str(s.get('chat_model') or (rec or {}).get('default_model') or '')
        if not rec:
            return {'provider': pid or '', 'model': model,
                    'available': False, 'enabled': False}
        enabled = bool(rec.get('enabled', True))
        available = False
        if enabled:
            try:
                available = bool(chat.alive(s, timeout=0.8))
            except Exception:               # noqa: BLE001 - a pulse must never crash
                available = False
        return {'provider': str(rec.get('name') or pid), 'model': model,
                'available': available, 'enabled': enabled}

    def status_report(self, lang='en'):
        """the machine at a glance: warnings first, then the quiet facts.  The
        panel's Talk field runs the same command through command_kind()"""
        from . import sysinfo
        try:
            snap = sysinfo.snapshot()
            snap['mind'] = self.status_mind()
            started = getattr(self, 'started', None)
            if started:
                snap['yumi_uptime'] = max(0, int(time.time() - started))
            line = sysinfo.report(snap, lang)
        except Exception:                   # noqa: BLE001 - a status must never crash
            line = {}
        text = str(line.get('text') or '').strip()
        if not text:
            text = 'Статус недоступен' if str(lang) == 'ru' else 'Status unavailable'
        return text, str(line.get('spoken') or text)

    def params_report(self, lang='en'):
        """what she is made of right now, in one breath: her ears, her name ear,
        her voice and her mind — the answer to «юми, твои параметры»; speech words,
        not menu words (a «45 МБ» label reads badly, so sizes live in words here)"""
        s = self.settings
        ru = str(lang) == 'ru'
        provider = llm.get(s, s.get('chat_provider')) or {}
        who = str(provider.get('name') or s.get('chat_provider') or llm.DEFAULT_PROVIDERS[0]['name'])
        model = str(s.get('chat_model') or provider.get('default_model') or llm.LOCAL_MODEL)
        intents = s.get('intents', True) and s.get('nlu', True)
        if ru:
            ear = 'точная' if s.get('stt_size') == 'big' else 'лёгкая'
            reader = ('немотрон 0.6b' if s.get('stt_engine') == 'nemotron'
                      else 'GigaAM-v4 (русский)' if s.get('stt_engine') == 'gigaam'
                      else 'whisper ' + ear)
            wsize = 'точная' if s.get('wake_model_size') == 'big' else 'лёгкая'
            mic = ('микрофон ' + (s.get('stt_mic') or 'авто')) if s.get('stt_mic') else 'микрофон авто'
            wake = ('Имя «Юми» слушаю' if s.get('wake_ears', True) else 'имя «Юми» не слушаю')
            judge = ('пробуждения перепроверяю по фразе, модель ' + wsize
                     if s.get('wake_confirm', True) else 'пробуждения не перепроверяю')
            mind = 'мозги: ' + who + ', модель ' + model
            voice = 'говорю своим голосом' if s.get('voice_kind') != 'blips' else 'говорю звуками'
            return (f'Мои ушки: {reader} читает фразы, vosk {wsize} слушает имя, '
                    f'{mic}. {wake}, {judge}. '
                    f'{mind}. Команды по переформулировкам '
                    f'{"понимаю" if intents else "выключены"}. {voice}.')
        ear = 'sharp' if s.get('stt_size') == 'big' else 'lite'
        reader = ('nemotron 0.6b' if s.get('stt_engine') == 'nemotron'
                  else 'GigaAM-v4 (Russian)' if s.get('stt_engine') == 'gigaam'
                  else 'whisper ' + ear)
        wsize = 'sharp' if s.get('wake_model_size') == 'big' else 'lite'
        mic = 'mic auto' if not s.get('stt_mic') else 'mic ' + (s.get('stt_mic') or '')
        wake = ('I listen for the name Yumi' if s.get('wake_ears', True) else 'I do not listen for my name')
        judge = ('wakes are double-checked from the phrase tape, the ' + wsize + ' model'
                 if s.get('wake_confirm', True) else 'wakes are not double-checked')
        mind = 'mind: ' + who + ', model ' + model
        voice = 'I speak with my voice' if s.get('voice_kind') != 'blips' else 'I speak in sounds'
        return (f'My ears: {reader} reads the phrases, vosk {wsize} listens for the name, '
                f'{mic}. {wake}, {judge}. '
                f'{mind}. Rephrased voice commands '
                f'{"are on" if intents else "are off"}. {voice}.')

    def _voice_slots(self, hit):
        """the words and entities a button's {query} / {volume} / {time} need"""
        slots = dict(hit.slots or {})
        for key, ent in (hit.entities or {}).items():
            if isinstance(ent, dict) and ent.get('value') is not None:
                slots.setdefault(key, ent['value'])
        return slots

    def _voice_run(self, action, slots):
        """a button's last mile: a url opens (the slots quoted), a command runs,
        and «speak» is said. Commands themselves are never built from heard
        words — only the address and the reply are."""
        speak = str(action.get('speak') or '')
        url = str(action.get('url') or '')
        for key, value in slots.items():
            if not isinstance(value, (str, int, float)) or str(key) == 'stdout':
                continue
            marker = '{' + str(key) + '}'
            speak = speak.replace(marker, str(value))
            if marker in url:
                url = url.replace(marker, urllib.parse.quote(str(value), safe=''))
        capture = bool(action.get('capture')) and bool(action.get('command'))
        run_id = str(action.get('_run_id') or '')
        source = str(action.get('_source') or 'voice')
        intent_id = str(action.get('id') or '')
        cwd = str(action.get('_cwd') or '')   # a custom rule's own folder
        if run_id:
            intent_log.emit(
                self.settings, 'start', run_id=run_id, source=source,
                intent_id=intent_id, heard_text=action.get('_heard_text') or '',
                action_type=('url' if url else
                             ('say' if action.get('_user_intent_say') else 'command')),
                action_value=url or str(action.get('command') or ''),
                details={'voice': bool(action.get('voice_answer', True)),
                         'bubble': bool(action.get('bubble_answer', True)),
                         'capture': capture})
        if action.get('_user_intent_say'):
            # a "say" rule has no shell command: its only effect is the line
            if speak:
                self.say_text(speak)
            if run_id:
                intent_log.emit(self.settings, 'result', run_id=run_id,
                                source=source, intent_id=intent_id, status='ok')
            return
        extra_env = None
        heard = str(action.get('_heard_text') or '').strip()
        if heard:
            # Only an explicitly captured command gets the heard phrase: shell
            # commands are static, and this is the one narrow channel for rules
            # like «напомни завтра в 10 позвонить».
            extra_env = {'YUMI_INTENT_TEXT': heard}
        if url:
            self.requests.append(('url', url))
        elif capture:
            # the answer is not known yet: wait for the GTK side to run the
            # command off-thread, then user_intent_answer() shows and voices it
            try:
                limit = int(action.get('bubble_limit')
                            or user_intents.DEFAULT_BUBBLE_LIMIT)
            except (TypeError, ValueError):
                limit = user_intents.DEFAULT_BUBBLE_LIMIT
            options = {
                'voice': bool(action.get('voice_answer', True)),
                'bubble': bool(action.get('bubble_answer', True)),
                'bubble_limit': max(user_intents.MIN_BUBBLE_LIMIT,
                                    min(user_intents.MAX_BUBBLE_LIMIT, limit)),
                'voice_text': str(action.get('voice_text') or ''),
                'bubble_text': str(action.get('bubble_text') or ''),
                'run_id': run_id, 'source': source, 'started_at': time.monotonic(),
            }
            self.thinking = True
            self.requests.append(('run_capture', action['command'],
                                  str(action.get('id') or ''), speak, options,
                                  extra_env, cwd))
        elif cwd:
            # a custom rule keeps its own files in that folder: run from there
            self.requests.append(('run_in', action['command'], cwd))
        else:
            self.requests.append(('run', action['command']))
        if speak and not capture:
            self.say_text(speak)
        if run_id and not capture:
            # a url or a plain command is already over: no stdout is coming
            intent_log.emit(self.settings, 'result', run_id=run_id, source=source,
                            intent_id=intent_id, status='ok')

    @staticmethod
    def _clip_captured(text, cap):
        """cut a long command answer on a word boundary, never in the middle"""
        if len(text) <= cap:
            return text
        head = text[:cap].rstrip()
        words = head.rsplit(' ', 1)[0] if ' ' in head else ''
        return (words or head) + '…'

    def _captured_line(self, template, answer, failed, literal=False):
        """one channel of a captured answer: ``{stdout}`` is its command output.
        The shared ``speak`` prefixes an answer that has no marker (the old
        behaviour); a separate voice/bubble template is used literally, so a
        short announcement can hide a long output from that channel."""
        template = ' '.join(str(template or '').split())
        if not answer:
            if failed:
                return tr(self.settings, 'intent_no_answer')
            # no output at all: a plain line still makes sense, a {stdout} one does not
            return template if template and (literal or '{stdout}' not in template) else ''
        if '{stdout}' in template:
            return template.replace('{stdout}', answer)
        if literal:
            return template
        return f'{template} {answer}'.strip() if template else answer

    def user_intent_answer(self, output, intent_id='', speak='', failed=False, options=None):
        """a captured user-intent command answered.  Voice and bubble have
        independent switches and may use different templates; the bubble is
        clipped to its own limit while the voice keeps the whole answer."""
        self.thinking = False
        opts = options if isinstance(options, dict) else {}
        voice_on = bool(opts.get('voice', True))
        bubble_on = bool(opts.get('bubble', True))
        try:
            limit = int(opts.get('bubble_limit') or user_intents.DEFAULT_BUBBLE_LIMIT)
        except (TypeError, ValueError):
            limit = user_intents.DEFAULT_BUBBLE_LIMIT
        limit = max(user_intents.MIN_BUBBLE_LIMIT,
                    min(user_intents.MAX_BUBBLE_LIMIT, limit))

        run_id = str(opts.get('run_id') or '')
        if run_id:
            started = opts.get('started_at')
            try:
                duration = int(max(0.0, time.monotonic() - float(started)) * 1000)
            except (TypeError, ValueError):
                duration = 0
            intent_log.emit(
                self.settings, 'result', run_id=run_id,
                source=str(opts.get('source') or 'voice'), intent_id=str(intent_id or ''),
                status='fail' if failed else 'ok', duration_ms=duration,
                stdout_preview=output, stdout_len=len(str(output or '')),
                details={'voice': voice_on, 'bubble': bubble_on, 'limit': limit})

        text = '' if failed else self._clip_captured(
            ' '.join(str(output or '').split()), MAX_CAPTURED_ANSWER)
        voice_text = ' '.join(str(opts.get('voice_text') or '').split())
        bubble_text = ' '.join(str(opts.get('bubble_text') or '').split())
        shared = ' '.join(str(speak or '').split())
        voice_line = self._captured_line(voice_text or shared, text, failed,
                                         literal=bool(voice_text))
        # cap the whole bubble line, not just its {stdout} part: a long template
        # must not silently push the visible answer past the intent's limit
        bubble_line = self._clip_captured(
            self._captured_line(bubble_text or shared, text, failed,
                                literal=bool(bubble_text)), limit)
        if failed:
            _mind_log(f'user intent answer {intent_id}: no output')
        else:
            _mind_log(f'user intent answer {intent_id}')
        if not voice_on and not bubble_on:
            if self._chat_command_live():
                return self.say_text(bubble_line or voice_line, voice=False, bubble=False,
                                     appear=False)
            return False
        if not bubble_line or not bubble_on:
            # no visible words: a hidden bubble still owns the sound until it starts
            return self.say_text(voice_line, bubble=False) if voice_on else False
        speak_it = voice_on and bool(voice_line)
        spoken = voice_line if speak_it and voice_line != bubble_line else None
        return self.say_text(bubble_line, voice=speak_it, spoken=spoken)

    # ---- permissions: ALLOW once / ALWAYS (click only) / DENY ----------------
    @property
    def intent_confirm(self):
        """the old {'action', 'slots', 'text'} view, for older callers"""
        p = self.pending_permission
        if not p:
            return None
        return {'action': p.get('action'), 'slots': p.get('slots'), 'text': p.get('text')}

    @intent_confirm.setter
    def intent_confirm(self, value):
        if value is None:
            self.pending_permission = None
        elif isinstance(value, dict) and 'action' in value:
            self.permission_ask(value['action'], value.get('slots') or {},
                                value.get('text') or '')

    def permission_ask(self, action, slots, text, origin='voice'):
        """open one question.  A secret target never offers the ALWAYS option."""
        target = str(action.get('url') or action.get('command') or text or '')[:300]
        kind = 'url' if action.get('url') else 'button'
        secret = permissions.is_secret(target)
        run_id = str(action.get('_run_id') or '')
        source = str(action.get('_source') or origin)
        self._permission_id += 1
        self.pending_permission = {
            'id': self._permission_id, 'kind': kind, 'target': target,
            'origin': origin, 'text': str(text or '')[:200],
            'options': ['once', 'deny'] if secret else ['once', 'always', 'deny'],
            'created': time.time(), 'secret': secret,
            'action': action, 'slots': slots,
            '_run_id': run_id, '_source': source,
        }
        if run_id:
            # The target is deliberately absent: it may be a command or a URL.
            intent_log.emit(self.settings, 'decision', run_id=run_id, source=source,
                            intent_id=str(action.get('id') or ''), status='pending',
                            details={'decision': 'asked', 'origin': origin,
                                     'secret': secret})
        return self.pending_permission

    def permission_snapshot(self):
        """the public view for /api/status — never the raw action or its slots"""
        p = self.pending_permission
        if not p:
            return None
        return {k: p.get(k) for k in ('id', 'kind', 'target', 'origin', 'text',
                                      'options', 'created', 'secret')}

    def answer_permission(self, decision, origin='panel'):
        """decide the open question.  ALWAYS needs a deliberate click and a safe
        target; a spoken 'always' is never accepted.  True when something changed."""
        p = self.pending_permission
        run_id = str(p.get('_run_id') or '') if p else ''
        source = str(p.get('_source') or origin) if p else origin
        intent_id = str((p.get('action') or {}).get('id') or '') if p else ''

        def skip(reason):
            if run_id:
                intent_log.emit(self.settings, 'skip', run_id=run_id, source=source,
                                intent_id=intent_id,
                                details={'reason': reason, 'decision': decision})

        def decided(choice, status, reason=''):
            if run_id:
                intent_log.emit(self.settings, 'decision', run_id=run_id, source=source,
                                intent_id=intent_id, status=status,
                                details={'decision': choice, 'origin': origin,
                                         'reason': reason})

        if not p:
            skip('nothing-pending')
            return {'decided': False, 'reason': 'nothing pending'}
        if decision not in ('once', 'always', 'deny'):
            skip('unknown-decision')
            return {'decided': False, 'reason': 'unknown decision'}
        if decision == 'always' and (origin != 'panel'
                                     or 'always' not in (p.get('options') or [])
                                     or p.get('secret')):
            skip('always-needs-click')
            return {'decided': False, 'reason': 'always needs a click and a safe target'}
        self.pending_permission = None
        if decision == 'always':
            permissions.remember(p['target'], 'allow')
        if decision == 'deny':
            decided('deny', 'skipped')
            self.say_text(tr(self.settings, 'confirm_no'))
            return {'decided': True, 'decision': 'deny'}
        decided(decision, 'ok')
        self._voice_run(p['action'], p['slots'])
        if decision == 'once' and origin == 'panel':
            # the spoken path keeps the action's own «speak» line as its bubble
            self.say_text(tr(self.settings, 'confirm_yes'))
        return {'decided': True, 'decision': decision}

    def _voice_confirm_web(self, ok):
        """the old browser button: once / deny on the pending command"""
        return bool(self.answer_permission('once' if ok else 'deny', 'panel')['decided'])

    def command_kind(self, text, alt=''):
        """What would a typed phrase run if it came through her ears?

        A pure check for the Talk field: it mirrors the order of heard_text()
        (stop, a pending answer, music, buttons, notes, the skills that answer
        without the mind, the user's own rules) but executes nothing and writes
        nothing.  '' means the phrase belongs to the mind.
        """
        text = ' '.join(str(text or '').split())
        alt = ' '.join(str(alt or '').split()) if alt else ''
        if not text:
            return ''
        s = self.settings
        lang = s.get('speech_lang', 'en')
        try:
            line = max(0.0, min(1.0, float(s.get('nlu_confidence', 0.6))))
        except (TypeError, ValueError):
            line = 0.6
        if stop_command(text, _wake_spellings(s.get('wake_word'))):
            return 'stop'
        if getattr(self, 'pending_permission', None):
            return 'permission'
        if getattr(self, 'note_pending', False):
            return 'note'
        if s.get('music_skill', True):
            if (music_control_text(text, lang)
                    or (alt and alt != text and music_control_text(alt, lang))):
                return 'music'
        if s.get('nlu', True):
            try:
                self.actions_check()
            except Exception:
                pass
            custom = getattr(self, 'custom', None) or []
            if custom:
                use_mind = bool(s.get('intents', True))
                hit = nlu.recognize(text, custom, use_intents=use_mind,
                                    min_confidence=line)
                if not hit and alt and alt != text:
                    hit = nlu.recognize(alt, custom, use_intents=use_mind,
                                        min_confidence=line)
                if hit:
                    return 'button'
        if s.get('music_skill', True):
            # only after the buttons: «включи свет» is theirs, «включи рамштайн» is hers
            if (music_control_text(text, lang, guess=True)
                    or (alt and alt != text
                        and music_control_text(alt, lang, guess=True))):
                return 'music'
        if s.get('notes_voice', True):
            if notes.voice_intent(text) or (alt and alt != text
                                            and notes.voice_intent(alt)):
                return 'note'
        if chat.time_question(text):
            return 'time'
        if chat.status_question(text) or (alt and alt != text
                                          and chat.status_question(alt)):
            return 'status'
        if chat.weather_question(text) is not None:
            return 'weather'
        if chat.joke_question(text):
            return 'joke'
        if chat.params_question(text):
            return 'params'
        if acquaintance_command(text) or (alt and alt != text
                                          and acquaintance_command(alt)):
            return 'acquaintance'
        if self._name_question(text) or (alt and alt != text
                                         and self._name_question(alt)):
            return 'name'
        if s.get('user_intents', True):
            try:
                data = self.user_intents_check()
            except Exception:
                data = {}
            intents = data.get('intents') or []
            if intents:
                hit = user_intents.match(text, intents, min_confidence=line)
                if not hit and alt and alt != text:
                    hit = user_intents.match(alt, intents, min_confidence=line)
                if hit:
                    return 'intent'
        return ''

    def voice_intent(self, text, alt=''):
        """the user's own voice commands: the «phrases» and «keywords» written
        into actions.json (see nlu.py), matched on the words alone, no mind
        needed — a button's command runs (or its url opens in the browser, the
        {query} filled with the words said beside the trigger) and, when
        «speak» is written, she says so; True when one fired. `alt` is the
        other ear's reading of the phrase. A button marked
        requires_confirmation asks first and waits for the next phrase."""
        if not self.settings.get('nlu', True):
            return False
        self.actions_check()            # actions.json edited by hand: no restart needed
        if not self.custom:
            return False
        try:
            line = max(0.0, min(1.0, float(self.settings.get('nlu_confidence', 0.6))))
        except (TypeError, ValueError):
            line = 0.6
        use_mind = bool(self.settings.get('intents', True))
        hit = nlu.recognize(text, self.custom, use_intents=use_mind, min_confidence=line)
        if not hit and alt and alt != text:
            hit = nlu.recognize(alt, self.custom, use_intents=use_mind, min_confidence=line)
        if not hit:
            return False
        action = hit.action
        self.last_intent, self.last_confidence = hit.intent, hit.confidence
        _mind_log(f'intent {hit.intent} '
                  f'{action.get("url") or action.get("command")!r} '
                  f'(score {hit.confidence:.2f})')
        self.set_face('happy', 1.5)
        slots = self._voice_slots(hit)
        if action.get('requires_confirmation') and not self.pending_permission:
            target = str(action.get('url') or action.get('command') or text or '')
            if permissions.allowed(target):    # a saved ALWAYS: no need to ask again
                self._voice_run(action, slots)
                return True
            self.permission_ask(action, slots, text)
            self.say_text(tr(self.settings, 'confirm_ask'))
            self.listening = True
            self.requests.append(('listen', 15))
            return True
        self._voice_run(action, slots)
        return True

    def user_intents_phrases(self):
        """the enabled custom sayings, for the ears' fallback router too"""
        out = []
        for item in (getattr(self, 'user_intents_data', None) or {}).get('intents') or []:
            if not isinstance(item, dict) or not item.get('enabled', True):
                continue
            for key in ('phrases', 'keywords'):
                out.extend(str(x) for x in (item.get(key) or ()) if str(x).strip())
        return out[:64]

    def voice_user_intent(self, text, alt='', source='voice', run_id=None):
        """your own rules from user-intents/<id>/intent.json, after the built-in skills and
        the buttons from actions.json.  A whole phrase (1.00), a keyword (0.80)
        or an ears' slip (0.60) fires; a command may ask first, a url opens and
        a "say" rule only speaks.  A command with ``capture`` answers with its
        stdout in the bubble and out loud.  No restart and no ONNX training needed.
        ``source`` and ``run_id`` let a panel check share one journal run."""
        run_id = str(run_id or uuid.uuid4().hex[:8])
        source = str(source or 'voice')[:32]
        self.last_user_intent_run_id = run_id
        intent_log.emit(self.settings, 'heard', run_id=run_id, source=source,
                        heard_text=text)
        if not self.settings.get('user_intents', True):
            intent_log.emit(self.settings, 'skip', run_id=run_id, source=source,
                            details={'reason': 'disabled'})
            return False
        data = self.user_intents_check()
        intents = data.get('intents') or []
        if not intents:
            intent_log.emit(self.settings, 'skip', run_id=run_id, source=source,
                            details={'reason': 'no-intents'})
            return False
        try:
            line = max(0.0, min(1.0, float(self.settings.get('nlu_confidence', 0.6))))
        except (TypeError, ValueError):
            line = 0.6
        hit = user_intents.match(text, intents, min_confidence=line)
        if not hit and alt and alt != text:
            hit = user_intents.match(alt, intents, min_confidence=line)
        if not hit:
            intent_log.emit(self.settings, 'skip', run_id=run_id, source=source,
                            details={'reason': 'no-match'})
            return False
        intent_log.emit(self.settings, 'match', run_id=run_id, source=source,
                        intent_id=str(hit.intent or ''),
                        details={'score': round(float(hit.confidence), 3),
                                 'winner': str(hit.intent or '')})
        item = next((i for i in intents if str(i.get('id') or '') == hit.intent), None)
        if not item:                    # the file changed between match and lookup
            intent_log.emit(self.settings, 'skip', run_id=run_id, source=source,
                            intent_id=str(hit.intent or ''),
                            details={'reason': 'stale-item'})
            return False
        action = item.get('action') or {}
        kind = str(action.get('type') or '')
        value = str(action.get('value') or '')
        speak = str(item.get('speak') or '')
        if kind == 'say' and not speak:
            speak = value
        self.last_intent, self.last_confidence = hit.intent, hit.confidence
        _mind_log(f'user intent {hit.intent} (score {hit.confidence:.2f})')
        self.set_face('happy', 1.5)
        slots = self._voice_slots(hit)
        capture = kind == 'command' and bool(item.get('capture'))
        root = getattr(self, 'user_intents_path', None) or user_intents.INTENTS_DIR
        try:
            cwd = str(user_intents.intent_dir(str(item.get('id') or ''), root))
        except ValueError:
            cwd = ''
        run = {'id': hit.intent, 'speak': speak,
               'command': value if kind == 'command' else '',
               'url': value if kind == 'url' else '',
               'capture': capture,
               'voice_answer': item.get('voice_answer', True),
               'bubble_answer': item.get('bubble_answer', True),
               'bubble_limit': item.get('bubble_limit'),
               'voice_text': item.get('voice_text', ''),
               'bubble_text': item.get('bubble_text', ''),
               '_heard_text': text, '_run_id': run_id, '_source': source,
                '_cwd': cwd}
        if kind == 'say':
            run['_user_intent_say'] = True
        if item.get('requires_confirmation'):
            if self.pending_permission:
                intent_log.emit(self.settings, 'skip', run_id=run_id, source=source,
                                intent_id=str(hit.intent or ''),
                                details={'reason': 'permission-pending'})
                return True
            target = speak if kind == 'say' else value
            if permissions.allowed(target):
                intent_log.emit(self.settings, 'decision', run_id=run_id, source=source,
                                intent_id=str(hit.intent or ''), status='ok',
                                details={'decision': 'remembered', 'origin': source})
                self._voice_run(run, slots)
                return True
            self.permission_ask(run, slots, text, origin=source)
            self.say_text(tr(self.settings, 'confirm_ask'))
            self.listening = True
            self.requests.append(('listen', 15))
            return True
        self._voice_run(run, slots)
        return True

    def said_now_playing(self, playing):
        """the player answered the «кто играет» question: she names the artist and
        the track (playing is (artist, title), or None when the room is quiet);
        what the ears hear matches what the bubble shows"""
        self.thinking = False
        if not playing:
            self.say('music_who_none')
            return
        artist, title = playing
        if artist and title:
            self.say('music_who', artist=artist, title=title)
        elif title:
            self.say('music_who_title', title=title)
        else:
            self.say('music_who_artist', artist=artist)

    def said_music_liked(self, report):
        """the current track was (or was not) added to favorites; she says what happened"""
        self.thinking = False
        report = report or {}
        track = report.get('track') or ('', '')
        artist, title = (track + ('', ''))[:2]
        if report.get('ok'):
            if artist and title:
                self.say('music_like', artist=artist, title=title)
            elif title:
                self.say('music_like_title', title=title)
            else:
                self.say('music_like', artist=artist or '', title=title or '?')
            return
        if report.get('reason') == 'nothing':
            self.say('music_like_none')
        else:
            self.say('music_like_fail')

    def said_music_found(self, report):
        """the library answered the search: she names what she found and plays,
        or misses the name kindly (report is the dict play_query came back with)
        """
        self.thinking = False
        if not report.get('ok'):
            # nothing found is not a broken player: say so plainly
            query = str(report.get('query') or '').strip()
            count = int(report.get('count') or 0)
            track = report.get('track') or ('', '')
            if count <= 0 and not any(track) and report.get('kind') in ('song', 'artist', 'album', 'random', 'play'):
                if query:
                    self.say('music_not_found', query=query)
                else:
                    self.say('music_empty')
                return
            self.say('music_no_way')
            return
        track = report.get('track') or ('', '')
        artist, title = track
        if report.get('kind') in ('artist', 'album') and report.get('count', 0) > 1:
            self.say('music_found_many', artist=artist)
            return
        if artist and title:
            self.say('music_found', artist=artist, title=title)
        elif title:
            self.say('music_found_title', title=title)
        elif artist:
            self.say('music_found_artist', artist=artist)
        elif not report.get('query'):
            self.say('music_play')
            return
        else:
            self.say('music_not_found', query=report.get('query') or '')
            return
        if report.get('source') == 'local' \
                and str(self.settings.get('music_jellyfin') or '').strip():
            self.say('music_local')

    def said_music_resumed(self, ok):
        """the player tried to bring the stopped song back: only now she speaks,
        and only the truth — a muted stream is not music, whatever mpd reports"""
        self.thinking = False
        self.say('music_resume' if ok else 'music_resume_fail')

    def note_saved(self, report):
        """her ears or the panel wrote a note: she names what went into the book"""
        self.thinking = False
        self.set_face('happy', 1.5)
        self.say('note_saved', title=str((report or {}).get('title') or ''))

    def note_found(self, payload):
        """the notes answered a spoken search: the closest one is read back,
        with how many more there are; an empty book says so gently"""
        self.thinking = False
        action = str((payload or {}).get('action') or 'search')
        items = list((payload or {}).get('items') or [])
        if action == 'last':
            if not items:
                self.say('notes_empty')
                return
            first = items[0]
            title = str(first.get('title') or '').strip()
            text = ' '.join(str(first.get('summary') or first.get('text') or '').split())
            if not text:
                self.say('notes_empty')
                return
            if len(text) > 360:
                text = text[:357].rstrip() + '…'
            raw = ' '.join(str(first.get('text') or '').split())
            if title and not raw.startswith(title):
                self.say('note_last', title=title, text=text)
            else:
                self.say('note_last_plain', text=text)
            return
        if action == 'list':
            if not items:
                self.say('notes_empty')
            else:
                self.say('note_list', n=len(items),
                         title=str(items[0].get('title') or ''))
            return
        if not items:
            self.say('note_not_found')
            return
        first = items[0]
        text = ' '.join(str(first.get('text') or '').split())
        if len(text) > 180:
            text = text[:177].rstrip() + '…'
        if len(items) == 1:
            self.say('note_found_one', title=str(first.get('title') or ''), text=text)
        else:
            self.say('note_found_many', n=len(items),
                     title=str(first.get('title') or ''), text=text)

    def note_failed(self, reason=''):
        """the note could not be written (the book or the disk let her down)"""
        self.thinking = False
        self.say('job_fail')

    def said_weather(self, report):
        """the clouds answered through wttr.in / Open-Meteo (report is '' when the net was away);
        the bubble keeps «+5°C», the ears hear «плюс 5 градусов»"""
        self.thinking = False
        if report:
            spoken = chat.weather_speak(report, self.settings.get('speech_lang', 'en'))
            self.say_text(report, spoken=spoken)
        else:
            self.say('weather_fail')

    def hourly(self):
        """each hour: she says the time, with a funny line from her mind when it is reachable"""
        lang = self.settings.get('speech_lang', 'en')
        now = time.localtime()
        t = time.strftime('%H:%M', now) if str(lang) == 'ru' else time.strftime('%I:%M %p', now).lstrip('0').lower()
        hour = now.tm_hour
        self.thinking = True
        self.requests.append(('hourly_ask', {'hour': hour, 'lang': lang, 'time': t}))

    def joked(self, reply, tired=False):
        """the mind answered with a joke (reply is '' when it did not work out);
        tired is the «Дерзкая 18+» brush-off after too many jokes in a row"""
        self.thinking = False
        reply = ' '.join(str(reply or '').split())
        if reply:
            self.say_text(reply)
        elif tired:
            self.say('joke_tired')
        else:
            self.say('joke_fail')

    def reply_stream_begin(self):
        """the mind is thinking: only prepare the stream state.  No empty bubble,
        no mouth and no appearance until the first words and the first sound exist."""
        self.thinking = True
        self.chat_streaming = True
        self._stream_typed = 0.0        # the typing cursor: new letters follow the old ones
        self._stream_spoken = ''        # the text not yet sent to the voice
        self._stream_full = ''          # everything the mind said so far
        self._stream_started = False
        self._stream_spoke_first = False
        self._stream_voice_sent = False
        self._reveal_bid = None

    def reply_stream_chunk(self, chunk):
        """a piece of the mind's answer arrived: it grows in the bubble right away"""
        if not self.chat_streaming:
            return
        # still busy until the first sound: the wake loop must not take the mic
        # back while the answer is being written and synthesized
        chunk = str(chunk or '').replace('\r', '')
        if not chunk:
            return
        # keep the text readable: collapse runs of whitespace, but let a trailing
        # space through (the next token may finish the word it belongs to)
        prev = self.bubble['text'] if (self._stream_started and self.bubble) else ''
        add = chunk
        if prev:
            if prev[-1].isspace() and add[:1].isspace():
                add = add.lstrip()
            elif not prev[-1].isspace() and add[:1] in '\n\t':
                add = ' ' + add.lstrip()
        else:
            add = add.lstrip()
        add = add.replace('\n', ' ')
        if not add:
            return
        if not self._stream_started:
            # the first real word makes the bubble — not the thought before it
            self._stream_started = True
            self.bubble_n += 1
            self.bubble = {'text': '', 'until': self.now + 30, 'start': self.now, 'times': [],
                           'id': self.bubble_n, 'stream': True}
            self._reveal_bid = self.bubble_n
        self.bubble['text'] += add
        self._stream_full += add
        self._stream_spoken += add
        times, typed = reveal_times(add, self._stream_typed)
        self.bubble['times'].extend(times)
        self._stream_typed = typed
        self.bubble['until'] = self.now + typed + 30
        # talk_until stays quiet: the WAV's start sets it, so the mouth follows sound
        self._reply_stream_flush(force=False)

    def _reply_stream_flush(self, force=False):
        """send a finished piece of the answer to her voice (a sentence or a clause),
        so she speaks while the rest is still coming"""
        if not (self.chat_streaming and self.bubble and self.bubble.get('stream')):
            return
        buf = self._stream_spoken
        if not buf.strip():
            self._stream_spoken = ''
            return
        vol = self.settings.get('voice_vol', 50)
        if not vol or self.sleeping:
            self._stream_spoken = ''
            self.reveal_answer(self.bubble['id'])  # nobody will speak: show the words now
            return
        cut = -1
        # speak whole sentences as soon as they are complete
        for i, ch in enumerate(buf):
            if ch in '.!?…' and (i + 1 >= len(buf) or buf[i + 1].isspace()):
                cut = i + 1
        # a long clause can be spoken too, so she does not wait for the period
        if cut < 0 and (force or len(buf) >= 90):
            for sep in ',;:—':
                j = buf.rfind(sep)
                if j > 24 and j > cut:
                    cut = j + 1
        if cut < 0 and (force or len(buf) >= 140):
            j = buf.rfind(' ')
            if j > 24:
                cut = j
        if cut < 0 and not self._stream_spoke_first:
            # the very first piece goes out early: waiting for a whole sentence
            # (or 90 characters) kept her hidden in silence for seconds.
            # Cut after a real word, never after a lone preposition.
            for j in range(len(buf) - 1, 11, -1):
                if buf[j] == ' ' and j - (buf.rfind(' ', 0, j) + 1) >= 3:
                    cut = j
                    break
        if cut < 0 and force:
            cut = len(buf)
        if cut < 0:
            return
        seg = buf[:cut].strip()
        self._stream_spoken = buf[cut:]
        self._stream_spoke_first = True
        if not seg:
            return
        self._stream_voice_sent = True
        real = self.settings.get('voice_kind') == 'tts'
        if real:
            self.requests.append(('voice_stream', seg, self.bubble['id'], vol / 100.0))
        else:
            times, _ = reveal_times(seg)
            blips = [t for t, ch in zip(times, seg) if ch.isalnum()]
            end_pitch = 1 if seg.rstrip().endswith('?') else 0
            self.requests.append(('voice_stream_blip', blips, self.bubble['id'], end_pitch, vol / 100.0))

    def reply_stream_end(self):
        """the mind finished: the last words are spoken and the answer is remembered"""
        was = getattr(self, 'chat_streaming', False)
        self.chat_streaming = False
        if not was:
            return
        self._reply_stream_flush(force=True)
        if getattr(self, '_reveal_bid', None) and not self._stream_voice_sent:
            self.reveal_answer(self._reveal_bid)   # no voice was queued: show the words
        self.thinking = bool(getattr(self, '_reveal_bid', None))
        self.requests.append(('voice_stream_done', self.bubble['id'] if self.bubble else None))
        reply = ' '.join(getattr(self, '_stream_full', '').split())
        if self.bubble and self.bubble.get('stream'):
            self.bubble['text'] = reply or self.bubble['text']
            self.bubble.pop('stream', None)
            # let her finish speaking and keep the line on screen a little;
            # TTS is prepared and played asynchronously, so keep the bubble alive
            # well past the typing time or the last segment can be dropped
            typed = self._stream_typed
            self.bubble['until'] = max(self.now + typed + 2.2 + 0.04 * len(reply),
                                       self.now + 60)
            # the WAV's start owns talk_until: the mouth must not outlast the sound
        if not reply:
            self.chat_history.pop()     # the question got no answer: do not confuse her later
            self.conversation_close('chat fail')
            self.say('chat_fail')
            return
        self.chat_history.append({'role': 'assistant', 'content': reply})
        self.last_chat_exchange_at = self.now
        self.conversation_begin('chat')
        if self.face and self.now < self.face_until:
            pass
        self.requests.append(('chat_reply_done', reply))

    def reply_stream_fail(self):
        """the stream broke off: keep whatever was said, or admit she could not answer"""
        if not getattr(self, 'chat_streaming', False):
            return
        self.chat_streaming = False
        reply = ' '.join(getattr(self, '_stream_full', '').split())
        self._reply_stream_flush(force=True)
        if getattr(self, '_reveal_bid', None) and not self._stream_voice_sent:
            self.reveal_answer(self._reveal_bid)
        self.thinking = bool(getattr(self, '_reveal_bid', None))
        self.requests.append(('voice_stream_done', self.bubble['id'] if self.bubble else None))
        if self.bubble and self.bubble.get('stream'):
            self.bubble.pop('stream', None)
        if reply:
            self.chat_history.append({'role': 'assistant', 'content': reply})
            self.last_chat_exchange_at = self.now
            self.conversation_begin('chat')
            if self.bubble:
                typed = self._stream_typed
                self.bubble['until'] = max(self.now + typed + 2.2 + 0.04 * len(reply),
                                           self.now + 60)
            self.requests.append(('chat_reply_done', reply))
        else:
            self.chat_history.pop()
            self.conversation_close('chat fail')
            self.say('chat_fail')

    def replied(self, reply):
        """the mind answered (reply is '' when it did not work out)"""
        self.thinking = False
        reply = ' '.join(str(reply or '').split())
        if not reply:
            self.chat_history.pop()     # the question got no answer: do not confuse her later
            self.conversation_close('chat fail')
            self.say('chat_fail')
            return
        self.chat_history.append({'role': 'assistant', 'content': reply})
        self.last_chat_exchange_at = self.now
        self.conversation_begin('chat')
        self.say_text(reply, appear=False, reveal=True)

    def hour_joked(self, payload):
        """the mind answered with a joke for the hour; she speaks the time + the joke"""
        self.thinking = False
        lang = self.settings.get('speech_lang', 'en')
        t = time.strftime('%H:%M', time.localtime()) if str(lang) == 'ru' else time.strftime('%I:%M %p', time.localtime()).lstrip('0').lower()
        joke = ' '.join(str(payload.get('joke') or '').split())
        if joke:
            self.say_text('{time} — {joke}'.format(time=t, joke=joke))
        else:
            self.say('hourly', time=t)

    def chat_models_loaded(self, names, provider=None, error=''):
        """models from the mind provider, for the menu and the browser panel"""
        # a fetch that was still in flight when the provider changed is stale
        if provider and str(provider) != str(self.settings.get('chat_provider') or llm.resolve(self.settings)['provider']):
            return
        self.chat_models = [str(n) for n in names or [] if n]
        self.chat_models_provider = str(provider or '')
        self.chat_models_error = str(error or '')
        if self.chat_models:
            self.unavailable.discard('chat_model')
        else:
            self.unavailable.add('chat_model')
        if (self.menu or {}).get('kind') == 'set_chat':
            self.open_menu('set_chat', self.menu.get('data'))

    def mics_loaded(self, mics):
        """the microphones her ears can hear, for the settings row; empty when there is none"""
        self.mics = [m for m in mics or [] if isinstance(m, dict) and m.get('name')]
        if self.mics:
            self.unavailable.discard('stt_mic')
        else:
            self.unavailable.add('stt_mic')
            if self.settings.get('stt_mic'):    # the chosen one is gone: back to auto
                self.settings['stt_mic'] = None
                self.requests.append(('save_settings',))
        if (self.menu or {}).get('kind') == 'set_ears':
            self.open_menu('set_ears', self.menu.get('data'))

    def start_pipette(self):
        self.pipette = True
        self.say('pipette_start')
        self.requests.append(('pipette',))

    def pipette_done(self, hexc):
        self.pipette = False
        if not hexc:
            return
        colors = self.state.setdefault('colors', [])
        if hexc in colors:
            colors.remove(hexc)
        colors.insert(0, hexc)
        del colors[8:]
        self.requests.append(('copy', hexc))
        self.requests.append(('save',))
        self.say('pipette_done', hex=hexc)

    def stop_all(self):
        """«стоп»: everything she was busy with stops now — her line mid-word, her
        waiting for a phrase, her thinking, the music and the timer's chime"""
        _mind_log('stop_all')
        self.bubble = None
        self.talk_until = self.now
        self.thinking = False
        self.chat_streaming = False
        self._stream_full = ''
        self._stream_spoken = ''
        self._stream_started = False
        self._stream_spoke_first = False
        self._stream_voice_sent = False
        self._reveal_bid = None
        self.listening = False
        self.note_pending = False
        self.pending_permission = None
        self.timer = None
        self.kb_hover = False
        self.requests.clear()              # nothing queued may keep running past the stop
        self.conversation_close('stop')
        self.requests.append(('stop_all',))
        ctx = getattr(self, '_chat_command', None)
        if isinstance(ctx, dict) and ctx.get('async'):
            self._chat_command = None
        self.say('stop_all')

    def music_control(self, cmd):
        """Handle music and system-volume commands.

        Args:
            cmd: One of 'play', 'pause', 'play_pause', 'next', 'previous',
                 'stop', 'resume' (продолжи: the track «стоп» cut off),
                 'who' (кто играет: she names the artist and the track),
                 'like' (лайк: adds the current track to favorites),
                 'volume_up', 'volume_down', 'volume N' (10..100)
        """
        if cmd == 'who':               # the player is asked away from her main thread
            self.thinking = True
            self.requests.append(('music_who',))
            return
        if cmd == 'like':              # the favorite is marked away from her main thread
            self.thinking = True
            self.requests.append(('music_like',))
            return
        if cmd == 'play':              # «включи музыку»: the library that is awake —
            self.thinking = True       # Jellyfin when home, her folders away from it
            self.requests.append(('music_search', {'kind': 'play', 'query': ''}))
            return

        if cmd == 'resume':            # «продолжи»: the very track that was stopped.
            self.thinking = True       # the player answers first: she says what really happened
            self.requests.append(('music_resume',))
            return

        phrases = {'play_pause': 'music_toggle',
                   'pause': 'music_pause', 'next': 'music_next',
                   'previous': 'music_previous', 'stop': 'music_stop',
                   'volume_up': 'volume_up', 'volume_down': 'volume_down'}
        if cmd in phrases:
            self.say(phrases[cmd])
            self.requests.append(('music_control', cmd))
        elif cmd.startswith('volume '):    # «громкость 50»: she names the level
            try:
                pct = int(cmd.split()[1])
            except (ValueError, IndexError):
                return
            self.say('volume_set', pct=pct)
            self.requests.append(('music_control', cmd))

    def dnd_motion(self, x, y):
        """an outside drag hovers: True when she would take it"""
        self.dnd_over = True
        if self.mode == 'docked' and not self.out and not self.sleeping:
            if inside(grow(self.hits.get('moth') or (0, 0, 0, 0), 20 * self.S), x, y):
                self.pop(True)
        return inside(self.hits.get('her'), x, y) or inside(self.hits.get('moth'), x, y)

    def dnd_leave(self):
        self.dnd_over = False

    def dnd_drop(self, paths, x, y):
        self.dnd_over = False
        paths = [str(p) for p in paths if p]
        if not paths:
            return False
        if self.nap:
            self.requests.append(('dnd', False))
        self.menu_for_files(paths)
        if len(paths) == 1:
            self.say('drop', file=Path(paths[0]).name)
        else:
            self.say('drop_many', n=len(paths))
        return True

    def job_progress(self, fraction, label):
        self.busy = True
        self.progress = (fraction, label)

    def job_done(self, ok, kind, out=None, saved=None, fmt=None, msg=''):
        self.busy = False
        self.progress = None
        if not ok:
            if msg.startswith('missing:'):
                self.say('missing', fmt=msg.split(':', 1)[1])
            else:
                self.say('job_fail')
            return
        if kind == 'compress':
            if saved:
                self.say('compress_done', saved=saved)
            else:
                self.say('compress_none')
        else:
            self.say('convert_done', file=Path(out).name if out else '', fmt=(fmt or '').upper())

    # ------------------------------------------------------------------ time
    def update(self, now):
        dt = min(max(now - self.now, 0.0), 0.1)
        self.now = now
        moving = False
        if self.mode == 'held':
            # the drag speed decays when the pointer stops; her legs are pushed the other way
            self.held_v *= math.exp(-dt * 9)
            self.swing.to(max(-1.0, min(1.0, -self.held_v / 500.0)), 7.0, 0.1)
            moving |= self.swing.step(dt)
        if self.pile and not self.sleeping:
            sx, sy = self.seat()
            if abs(self.x.t - sx) > 0.5 or abs(self.y.t - sy) > 0.5:
                self.x.to(sx, 11.0, 0.75)
                self.y.to(sy, 11.0, 0.75)
        for sp in (self.x, self.y, self.yoff, self.pile_t, self.radial_t):
            moving |= sp.step(dt)
        self.timer_update(now)
        clock = getattr(self, 'clock', None)     # one tick per frame, no second timer
        if clock is not None:
            clock.tick(time.time(), now)
        self.extras_update(dt, now)
        # single click waits for a possible double click
        if self.click_at and now >= self.click_at:
            self.click_at = None
            if self.nap:
                self.requests.append(('dnd', False))
            else:
                self.toggle_radial()
        # long press picks her up
        p = self.press
        if p and p['on'] == 'her' and p['button'] == 1 and self.mode != 'held' \
                and now - p['t'] >= LONG_PRESS and not p.get('moved'):
            self.pick_up()
        # blink
        if now >= self.next_blink:
            self.blink_until = now + 0.14
            self.next_blink = now + random.uniform(2.0, 6.0)
        if self.bubble and now > self.bubble['until']:
            self.bubble = None
        # pile / menu close when the pointer has been away a while
        if (self.pile or self.menu or self.radial) and not self.file_drag and not self.ring_edit:
            ptr_in = self.pointer is not None and self.over_anything(*self.pointer)
            if ptr_in:
                self.away_since = None
            elif self.away_since is None:
                self.away_since = now
            elif now - self.away_since > CLOSE_DELAY:
                self.close_all()
        # pinned: she is simply out (at start, after sleep, after the hotkey)
        if self.settings.get('pinned') and self.mode == 'docked' and not self.out and not self.sleeping:
            self.pop(True)
        # docked: hide when nothing needs her
        if self.mode == 'docked' and self.out and not self.sleeping:
            if self.wants_out():
                self.hide_at = None
            elif self.hide_at is None:
                self.hide_at = now + HIDE_DELAY
            elif now >= self.hide_at:
                self.hide_at = None
                self.pop(False)
        if self.sleeping and self.mode == 'docked':
            self.peek = self.peeks()             # here: scene() clears the hits pose() would need
            target = 0 if self.peek else self.hidden_off()
            if abs(self.yoff.t - target) > 0.5:
                self.yoff.to(target, 10.0, 1.0)
        # small talk: every other line is a vetted fact in the "mixed" mode
        if now >= self.next_chatter_check:
            self.next_chatter_check = now + 30
            if self.visible() and not self.sleeping and not self.bubble:
                mode = str(self.settings.get('chatter_facts') or 'off')
                use_fact = mode == 'only' or (mode == 'mixed' and self._chatter_fact_next)
                spoke = self.say('fact' if use_fact else 'chatter')
                if spoke and mode == 'mixed':
                    self._chatter_fact_next = not self._chatter_fact_next
        # the hour strikes: she speaks the time with a joke
        hour = int(time.localtime().tm_hour)
        if self.settings.get('hourly_chimes', True) and self.last_hour != hour:
            self.last_hour = hour
            if self.visible() and not self.sleeping and not self.bubble:
                self.hourly()
        for k, target in self.pull.items():
            v = self.pull_v.get(k, 0.0)
            self.pull_v[k] = v + (target - v) * min(1.0, dt * 18)
        self.moth.update(dt, now)
        return moving

    def fps(self):
        if self.mode == 'held' or self.x.v or self.y.v or self.yoff.v or self.pile_t.v or self.radial_t.v \
                or self.pile and any(0.01 < v < 0.99 for v in self.pull_v.values()):
            return 60
        if self.beat > 0.05 or self.music:
            # she dances only when she is out; a hidden girl leaves just her moth,
            # whose own animation runs at 10 fps (16 with the bass)
            return 24 if self.visible() or self.mode != 'docked' else 16
        if self.moth.visible() and self.moth.state in ('wander', 'emerge', 'hide'):
            return 16                               # her moth's own animation runs at 10 fps
        return 12

    # ------------------------------------------------------------------ drawing
    def scene(self):
        """draw ops; also refreshes the hit rects used for input"""
        S = self.S
        ops = []
        self.hits = {}
        self.cards = []
        self.buttons = []
        pose, i, key, ix, iy, bx, by, w, h = self.origin()
        shown = self.visible() or self.mode != 'docked'
        if shown:
            self.hits['her'] = (ix, iy, w * S, h * S)
        if self.moth.visible() and self.moth.under:
            ops += self.moth_ops()
        if self.pile_t.x > 0.02 and self.pile_cx:
            ops += self.box_ops()
        if shown:
            ops += self.yumi_ops(pose, i, key, ix, iy, bx, by)
            ops += self.extras_ops(pose, ix, iy, bx, by)
        if self.pile and self.pile_t.x > 0.02:
            ops += self.pile_ops()
        if self.moth.visible() and not self.moth.under:
            ops += self.moth_ops()
        if self.moth.visible():
            self.hits['moth'] = grow(self.moth.rect(), 6 * S)
        rops = self.radial_ops() if self.radial_t.x > 0.02 and shown else []
        if self.timer:
            ops += self.timer_ops(shown)
        if self.menu and shown:
            ops += self.menu_ops()
        if self.tour and shown:
            ops += self.tour_ops()
        bops = (self.bubble_ops()
                if self.bubble and not self.bubble.get('hidden') and shown else [])
        # a line never covers the ring: it moved above it in bubble_ops; if there was no room
        # up there, the ring is drawn on top of the bubble instead
        ops += bops + rops if self.bubble_under else rops + bops
        if self.progress:
            ops += self.progress_ops()
        if self.form and shown:
            ops += self.form_ops()
        return ops

    def rig_part(self, name, frame, bx, by, angle=0.0):
        S = self.S
        x, y, _w, _h, piv = self.meta.part(name)
        return ('spr', name, frame, bx + x * S, by + y * S, 1.0, angle, piv[0], piv[1])

    def yumi_ops(self, pose, i, key, ix, iy, bx, by):
        S = self.S
        t = self.now
        ops = []
        cfg = self.meta.poses.get(pose, {})
        wings = 'rest' if pose == 'stand' else cfg.get('wings', 'none')
        if self.beat > 0.15 and wings == 'rest':
            wings = 'flutter'
        wf = {'flap': SEQ[int(t * 16) % 8], 'flutter': SEQ[int(t * 8) % 8],
              'rest': SEQ[int(t * 8 / 2.5) % 8]}.get(wings)
        if wf is not None:
            for n in ('wing_left', 'wing_right'):
                ops.append(self.rig_part(n, wf, bx, by))
        ops.append(('spr', key, 0, ix, iy, 1.0, 0.0, 0, 0))
        face = self.current_face()
        if pose == 'stand':
            if face == 'blink':
                ops.append(('spr', 'eyes', 0, bx, by, 1.0, 0.0, 0, 0))
            elif face and f'face:{face}' in self.meta.names:
                ops.append(('spr', f'face:{face}', 0, bx, by, 1.0, 0.0, 0, 0))
            elif not face:
                ops += self.gaze_overlay(bx, by)
        elif pose == 'sit':
            head = None
            if face in ('surprised', 'talkA', 'talkO', 'worried'):
                head = 'oh'
            elif face in ('blink', 'sleeping', 'happy', 'wink'):
                head = 'closed'
            elif int(t / 17) % 3 == 2 and (t % 17) < 1.4:
                head = 'yawn'              # a yawn once in a while, not every other breath
            if head:
                ops.append(('spr', f'sit:head:{head}', 0, ix, iy, 1.0, 0.0, 0, 0))
        if self.pipette and pose in ('stand', 'hover'):
            # held in the sleeve on the viewer's left, tip down and a little outwards
            ops.append(('spr', 'prop:eyedropper', 0, bx - 2 * S, by + 108 * S, 1.0, 0.3, 11, 50))
        ops += self.hat_ops('hat', bx, by)
        ant = cfg.get('antennae', 'normal') if pose != 'stand' else 'normal'
        speed = 2 if self.beat > 0.05 else 4
        af = SEQ[int(t * 8 / speed) % 8]
        for n, droop in (('antenna_left', 0.5), ('antenna_right', -0.5)):
            if ant == 'droop':
                ops.append(self.rig_part(n, 2, bx, by, droop))
            else:
                ops.append(self.rig_part(n, af, bx, by))
        ops += self.hat_ops('hat:front', bx, by)      # the lips of the slits, over her antennae
        return ops

    def moth_ops(self):
        w, h = self.moth.size()
        return [('spr', 'moth', self.moth.frame(self.now), round(self.moth.x - w / 2),
                 round(self.moth.y - h / 2), 1.0, 0.0, 0, 0)]

    def text_size(self, text, bold=False):
        return self.measure(text, bold)

    # ---- the box and the files spilled out of it
    def box_ops(self):
        x, y, w, h = self.box_geom()
        self.hits['box'] = (x, y, w, h)
        return [('spr', 'prop:box', 0, round(x), round(y), 1.0, 0.0, 0, 0)]

    def file_line(self, path):
        """second line of a card: 'PNG · 1,2 MB'"""
        info = self.info.get(path)
        if info is None:
            try:
                size = Path(path).stat().st_size
            except OSError:
                size = None
            info = self.info[path] = size
        ext = J.ext_of(path).upper() or '—'
        if info is None:
            return ext
        t = lambda k: tr(self.settings, k)
        for unit, div in (('GB', 1 << 30), ('MB', 1 << 20), ('KB', 1 << 10)):
            if info >= div:
                num = f'{info / div:.1f}'.rstrip('0').rstrip('.')
                if self.settings.get('ui_lang') == 'ru':
                    num = num.replace('.', ',')
                return f'{ext} · {num} {t(unit)}'
        return f'{ext} · {info} {t("B")}'

    def pile_ops(self):
        """big cards spilled next to the box: click opens, drag takes the file away.
        Doing something with a file = dropping it on Yumi (or right-click on the card)."""
        S, P = self.S, self.P
        ops = []
        items = self.pile_items()
        bx, by, bw, bh = self.box_geom()
        cw, ch = CARD_W * P, CARD_H * P
        left = self.pile_side == 'left'
        col_x = bx + 6 * S - cw if left else bx + bw - 6 * S
        t = self.pile_t.x
        n = len(items)
        top_y = self.H - max(1, n) * (ch + CARD_GAP * P) - 2 * P
        if not items:
            label = tr(self.settings, 'empty_recent' if self.pile == 'recent' else 'empty_shelf')
            lines = self.wrap(label, cw - 12 * P)
            r = (col_x, self.H - ch - 2 * P + (1 - t) * 3 * ch, cw, ch)
            ops.append(('panel', *r, 'card'))
            lh = self.text_size('Ag')[1]
            y0 = r[1] + (ch - P - lh * len(lines)) / 2
            for m, l in enumerate(lines):
                ops.append(('text', r[0] + 6 * P, y0 + m * lh, l, 'muted'))
            self.cards.append({'rect': r, 'path': None})
            top_y = r[1]
        ease = lambda u: 1 - (1 - u) ** 3
        for k, path in enumerate(items):
            j = n - 1 - k                        # slot from the bottom; newest card on top
            slot_x = col_x + ((k * 37) % 5 - 2) * P
            slot_y = self.H - (j + 1) * (ch + CARD_GAP * P) - 2 * P
            u = ease(min(1.0, max(0.0, t * 1.6 - j * 0.09)))
            ox, oy = bx + bw / 2 - cw / 2, self.H - ch / 2
            pull = self.pull_v.get(path, 0.0)
            x = ox + (slot_x - ox) * u + (-1 if left else 1) * pull * 6 * P
            y = oy + (slot_y - oy) * u
            kind = file_kind(path)
            r = (x, y, cw, ch)
            hot = self.pull.get(path, 0) > 0
            ops.append(('panel', *r, 'card_hot' if hot else 'card'))
            # preview square: the picture itself, or a big type icon
            sq = (x + 3 * P, y + 3 * P, 19 * P, 19 * P)
            ops.append(('panel', *sq, 'inset'))
            if kind == 'image':
                ops.append(('thumb', path, sq[0] + P, sq[1] + P, sq[2] - 2 * P, sq[3] - 2 * P))
            else:
                ops.append(('icon', kind, sq[0] + 2.5 * P, sq[1] + 2.5 * P, KIND_COLOR.get(kind, 'muted'), 2))
            tx = x + 25 * P
            room = cw - 29 * P
            name = self.ellipsize(Path(path).name, room)
            ops.append(('text', tx, y + 3 * P, name, 'fg'))
            ops.append(('text', tx, y + 12 * P, self.file_line(path), 'muted'))
            self.cards.append({'rect': r, 'path': path, 'kind': kind})
        # tabs above the column
        tabs = [('recent', tr(self.settings, 'recent')), ('shelf', tr(self.settings, 'shelf'))]
        tab_w = (cw - 2 * P) / 2
        tab_h = 13 * P
        ty = min(top_y, self.H - ch) - tab_h - 2 * P + (1 - t) * 30 * P
        for k, (name, lbl) in enumerate(tabs):
            r = (col_x + k * (tab_w + 2 * P), ty, tab_w, tab_h)
            on = self.pile == name
            ops.append(('panel', *r, 'tab_on' if on else 'tab'))
            lbl = self.ellipsize(lbl, tab_w - 8 * P)
            tw, th = self.text_size(lbl)
            ops.append(('text', r[0] + (tab_w - tw) / 2, r[1] + (tab_h - th) / 2, lbl, 'fg' if on else 'muted'))
            self.buttons.append((r, 'tab', name))
        xs = [c['rect'][0] for c in self.cards] + [col_x, bx]
        xe = [c['rect'][0] + c['rect'][2] for c in self.cards] + [col_x + cw, bx + bw]
        self.hits['pile'] = (min(xs) - 10 * P, ty - 4 * P, max(xe) - min(xs) + 20 * P, self.H - ty + 4 * P)
        return ops

    def ellipsize(self, text, width):
        if self.text_size(text)[0] <= width:
            return text
        stem, dot, ext = text.rpartition('.')
        tail = ('.' + ext) if dot and len(ext) <= 5 else ''
        base = stem if tail else text
        while base and self.text_size(base + '…' + tail)[0] > width:
            base = base[:-1]
        return base + '…' + tail

    # ---- menus
    ICON_FOR = {'pipette': 'drop', 'sleep': 'dnd', 'wake': 'dnd', 'home': 'home', 'quit': 'quit', 'restart': 'restart',
                'sound_pick': 'note', 'sound_test': 'play', 'sound_reset': 'back',
                'tour_again': 'star', 'ring_edit': 'pencil', 'monitor': 'home', 'open': 'other', 'shelf': 'star', 'unshelf': 'star_on', 'close': 'back'}

    def row_icon(self, action, arg):
        if action == 'pile':
            return 'box' if arg == 'recent' else 'shelf'
        if action == 'menu':
            return {'settings': 'gear', 'convert': 'convert', 'compress': 'compress',
                    'set_her': 'heart', 'set_sound': 'note', 'set_look': 'image',
                    'set_ears': 'mic', 'set_lang': 'doc'}.get(arg, 'back')
        if action == 'job':
            return 'next'
        if action == 'set' and arg == 'wake_ears':
            return 'mic'
        return self.ICON_FOR.get(action)

    def menu_ops(self):
        S, P = self.S, self.P
        kind = self.menu['kind']
        if kind in ('files', 'convert', 'compress'):
            return self.action_menu_ops()
        ops = []
        rows = self.menu['rows']
        rh = ROW_H * P
        colors = self.state.get('colors', [])[:8]
        widths = []
        for action, arg, label in rows:
            extra = 16 * P if action == 'set' else 0
            if action == 'set' and arg in self.unavailable:
                extra = self.text_size(tr(self.settings, 'n_a'))[0] + 10 * P
            if action == 'set' and arg in self.cycles():
                extra = max(14 * P, self.text_size(self.cycle_text(
                    arg, max(self.cycles()[arg], key=lambda v: self.text_size(self.cycle_text(arg, v))[0])))[0] + 8 * P) + 2 * P
            if action == 'sound_pick':
                cur = self.settings.get('timer_sound')
                extra = (min(self.text_size(Path(cur).name)[0], 52 * P) if cur else
                         self.text_size(tr(self.settings, 'sound_default'))[0]) + 14 * P
            widths.append(self.text_size(label)[0] + 22 * P + extra)
        if any(a == 'swatches' for a, _g, _l in rows):
            widths.append(len(SWATCHES) * 11 * P + 8 * P)
        w = max(widths + [len(colors) * 10 * P + 8 * P, 60 * P])
        h = len(rows) * rh + 6 * P + (2 * P if any(a == 'swatches' for a, _g, _l in rows) else 0)
        x, y = self.menu_pos(w, h)
        ops.append(('panel', x, y, w, h, 'window'))
        self.hits['menu'] = (x, y, w, h)
        ry = y + 3 * P
        for action, arg, label in rows:
            r = (x + 2 * P, ry, w - 4 * P, rh)
            if action == 'hint':
                th = self.text_size(label)[1]
                ops.append(('text', r[0] + 3 * P, ry + (rh - th) / 2, label, 'muted'))
                ry += rh
                continue
            if action == 'chips':
                cxp = r[0] + 4 * P
                for c in colors:
                    cr = (cxp, ry + 2 * P, 8 * P, 8 * P)
                    ops.append(('chip', *cr, c))
                    self.buttons.append((cr, 'chip', c))
                    cxp += 10 * P
                ry += rh
                continue
            if action == 'swatches':
                cur = self.settings.get('hue')
                cxp = r[0] + 4 * P
                for hue in SWATCHES:
                    cr = (cxp, ry + 2 * P, 9 * P, 9 * P)
                    if hue == cur:
                        ops.append(('panel', cr[0] - 2 * P, cr[1] - 2 * P, cr[2] + 4 * P, cr[3] + 4 * P, 'tab_on'))
                    ops.append(('chip', *cr, swatch_hex(hue)))
                    if hue is None:
                        ops.append(('rect', cr[0] + 3 * P, cr[1] + 3 * P, 3 * P, 3 * P, 'paper', 1.0))
                    self.buttons.append((cr, 'hue', hue))
                    cxp += 11 * P
                ry += rh + 2 * P
                continue
            hot = self.pointer is not None and inside(r, *self.pointer) and not (
                action == 'set' and arg in self.unavailable)
            if hot:
                ops.append(('panel', *r, 'row_hot'))
            color = 'red' if action == 'quit' else 'muted' if (
                action in ('menu', 'close') and arg in ('main', 'files', None)) or (
                action == 'menu' and arg == 'settings' and kind != 'main') or (
                action == 'set' and arg in self.unavailable) else 'fg'
            ic = 'back' if action == 'menu' and arg == 'settings' and kind != 'main' else \
                self.row_icon(action, arg)
            if ic:
                ops.append(('icon', ic, r[0] + 3 * P, ry + (rh - 7 * P) / 2, 'accent' if hot else color))
            th = self.text_size(label)[1]
            ops.append(('text', r[0] + 13 * P, ry + (rh - th) / 2, label, color))
            if action == 'sound_pick':
                cur = self.settings.get('timer_sound')
                txt = self.ellipsize(Path(cur).name, 52 * P) if cur else tr(self.settings, 'sound_default')
                tw, th2 = self.text_size(txt)
                pr = (r[0] + r[2] - tw - 10 * P, ry + 1.5 * P, tw + 8 * P, rh - 3 * P)
                ops.append(('panel', *pr, 'button_hot' if hot else 'button'))
                ops.append(('text', pr[0] + 4 * P, pr[1] + (pr[3] - P - th2) / 2, txt, 'fg'))
            if action == 'set' and arg in self.unavailable:
                txt = tr(self.settings, 'n_a')
                tw, th2 = self.text_size(txt)
                ops.append(('text', r[0] + r[2] - tw - 4 * P, ry + (rh - th2) / 2, txt, 'muted'))
            elif action == 'set':
                val = self.settings.get(arg)
                if arg in self.cycles():
                    txt = self.cycle_text(arg, val)
                    tw, th2 = self.text_size(txt)
                    pw = max(14 * P, tw + 8 * P)
                    pr = (r[0] + r[2] - pw - 2 * P, ry + 1.5 * P, pw, rh - 3 * P)
                    ops.append(('panel', *pr, 'button_hot' if hot else 'button'))
                    tw, th2 = self.text_size(txt)
                    ops.append(('text', pr[0] + (pr[2] - tw) / 2, pr[1] + (pr[3] - P - th2) / 2, txt, 'fg'))
                else:
                    ops.append(('switch', r[0] + r[2] - 16 * P, ry + (rh - 7 * P) / 2,
                                bool(val if val is not None else arg != 'pinned')))
            self.buttons.append((r, action, arg))
            ry += rh
        return ops

    def menu_pos(self, w, h):
        S, P = self.S, self.P
        hr = self.hits.get('her') or (self.x.x - 50, self.H - 200, 100, 200)
        on_right = hr[0] + hr[2] / 2 > self.W / 2
        x = hr[0] - w + 14 * S if on_right else hr[0] + hr[2] - 14 * S
        y = hr[1] + 60 * S
        x = min(max(x, 4 * P), self.W - w - 4 * P)
        y = min(max(y, 4 * P), self.H - h - 4 * P)
        return x, y

    def action_menu_ops(self):
        """what to do with dropped files: a title and plain labelled buttons, nothing else"""
        P = self.P
        ops = []
        rows = self.menu['rows']
        title = self.menu.get('title') or ''
        bh, gap = 15 * P, 3 * P
        lh = self.text_size('Ag')[1]
        title = self.ellipsize(title, 120 * P)
        w = max([self.text_size(l)[0] for _a, _g, l in rows] + [self.text_size(title)[0], 70 * P]) + 16 * P
        # formats are short: lay them out two per row
        two = self.menu['kind'] == 'convert'
        body = [r for r in rows if r[0] == 'job'] if two else rows
        tail = [r for r in rows if r[0] != 'job'] if two else []
        nrows = (len(body) + 1) // 2 + len(tail) if two else len(rows)
        h = 6 * P + lh + 4 * P + nrows * (bh + gap) + 2 * P
        x, y = self.menu_pos(w, h)
        ops.append(('panel', x, y, w, h, 'window'))
        self.hits['menu'] = (x, y, w, h)
        ops.append(('text', x + 6 * P, y + 5 * P, title, 'muted'))
        by = y + 6 * P + lh + 3 * P
        inner = w - 12 * P

        def button(rx, ry, rw, row):
            action, arg, label = row
            r = (rx, ry, rw, bh)
            hot = self.pointer is not None and inside(r, *self.pointer)
            quiet = action in ('close',) or action == 'menu' and arg == 'files'
            ops.append(('panel', *r, 'button_hot' if hot else 'tab' if quiet else 'button'))
            tw, th = self.text_size(label)
            ops.append(('text', rx + (rw - tw) / 2, ry + (bh - P - th) / 2, label,
                        'muted' if quiet and not hot else 'fg'))
            self.buttons.append((r, action, arg))

        if two:
            half = (inner - 2 * P) / 2
            for k, row in enumerate(body):
                button(x + 6 * P + (k % 2) * (half + 2 * P), by + (k // 2) * (bh + gap), half, row)
            by += ((len(body) + 1) // 2) * (bh + gap)
        for row in (tail if two else rows):
            button(x + 6 * P, by, inner, row)
            by += bh + gap
        return ops

    RING_ACTIONS = ('pile', 'pipette', 'timer', 'sleep', 'wake', 'menu', 'ring_tile', 'ring_add')

    # ---- speech
    def bubble_ops(self):
        S, P = self.S, self.P
        text = self.bubble['text']
        lines = self.wrap(text, 92 * P)
        sizes = [self.text_size(l) for l in lines]
        lh = max(s[1] for s in sizes)
        w = max(s[0] for s in sizes) + 12 * P
        h = lh * len(lines) + 8 * P
        hx, hy = self.head_top()
        x = hx - w / 2
        y = hy - h - 22 * S
        down = True
        side = False
        if y < 4 * P:
            # no room over her head: stand beside her face, on the side without the ring
            hr = self.hits.get('her') or (hx - 50, hy, 100, 200)
            ring_left = self.ring_left if self.radial else hr[0] + hr[2] / 2 > self.W / 2
            y = hy + 30 * S
            x = hr[0] + hr[2] + 4 * P if ring_left else hr[0] - w - 4 * P
            if x < 4 * P or x + w > self.W - 4 * P:
                x = hr[0] - w - 4 * P if ring_left else hr[0] + hr[2] + 4 * P
            side = True
        if 'menu' in self.hits:
            mx, my, mw, mh = self.hits['menu']
            if y + h > my and y < my + mh and x + w > mx and x < mx + mw:
                y = my - h - 6 * P
        x = min(max(x, 4 * P), self.W - w - 4 * P)
        y = min(max(y, 4 * P), self.H - h - 6 * P)
        self.bubble_under = False
        ring = [r for r, a, _g in self.buttons if a in self.RING_ACTIONS] if self.radial else []
        hit = lambda yy: any(x < rx + rw and x + w > rx and yy < ry + rh and yy + h + 4 * P > ry
                             for rx, ry, rw, rh in ring)
        if ring and hit(y) and not side:
            above = min(ry for _rx, ry, _rw, _rh in ring) - h - 8 * P
            if above >= 4 * P:
                y, down = above, True
            else:
                self.bubble_under = True
        elif ring and hit(y):
            self.bubble_under = True
        tx = min(max(hx, x + 5 * P), x + w - 5 * P)
        ops = [('panel', x, y, w, h, 'bubble')]
        if not side:
            ops.append(('tail', tx, y + h if down else y, 'down' if down else 'up'))
        # her words type out letter by letter (the box already has its final size)
        times = self.bubble.get('times')
        shown = len(text) if not times else sum(1 for t in times if t <= self.now - self.bubble['start'])
        for n, l in enumerate(lines):
            if shown <= 0:
                break
            part = l[:shown]
            if part:
                ops.append(('text', x + 6 * P, y + 4 * P + n * lh, part, 'ink'))
            shown -= len(l) + 1
        self.hits['bubble'] = (x, y, w, h)
        return ops

    def wrap(self, text, maxw):
        words = text.split()
        lines, cur = [], ''
        for wd in words:
            t = (cur + ' ' + wd).strip()
            if self.text_size(t)[0] <= maxw or not cur:
                cur = t
            else:
                lines.append(cur)
                cur = wd
        if cur:
            lines.append(cur)
        return lines or ['']

    def progress_ops(self):
        S, P = self.S, self.P
        frac, label = self.progress
        text = f'{label} {int(frac * 100)}%'
        tw, th = self.text_size(text)
        w = max(tw + 12 * P, 60 * P)
        h = th + 13 * P
        if self.mode != 'docked' or self.out or self.sleeping:
            hx, hy = self.head_top()
        else:
            hx, hy = self.moth.x, self.moth.y - 10 * S
        x = min(max(hx - w / 2, 4 * P), self.W - w - 4 * P)
        y = hy - h - 30 * S
        if 'bubble' in self.hits:
            y = self.hits['bubble'][1] - h - 4 * P
        y = max(y, 4 * P)
        return [('panel', x, y, w, h, 'window'),
                ('text', x + 6 * P, y + 3 * P, text, 'fg'),
                ('bar', x + 6 * P, y + h - 7 * P, w - 12 * P, frac)]

    # ------------------------------------------------------------------ the ring menu
    def open_radial(self):
        if self.pile:
            self.leave_box()
        self.menu = None
        if self.mode == 'docked' and not self.out:
            self.pop(True)
        self.radial = True
        self.radial_t.to(1, 13.0, 0.62)
        self.away_since = None

    def close_radial(self):
        self.ring_edit = False
        self.ring_drag = None
        self.form = None
        if self.radial:
            self.radial = False
            self.radial_t.to(0, 20.0, 1.0)

    def toggle_radial(self):
        if self.radial or self.menu:
            self.menu = None
            self.close_radial()
        else:
            self.open_radial()

    def radial_ops(self):
        """round buttons on an arc beside her, each with its label on the outer side"""
        S, P = self.S, self.P
        ops = []
        items = self.radial_items()
        if self.ring_edit:                            # all of them, then the free places
            table = self.ring_table()
            items = [table[i] for i in self.ring_ids(table)]
            items += [None] * (RING_SLOTS - len(items))
        n = len(items)
        self.ring_slots = []
        dragged = []
        _p, _i, _k, ix, iy, bx, by, w, h = self.origin()
        cx = bx + self.meta.bw * S / 2
        cy = by + 105 * S
        left = cx > self.W / 2
        self.ring_left = left
        d = 20 * P
        lh = self.text_size('Ag')[1]
        # an arc around her: from just over her head, round her open side, down to her waist.
        # The radius grows until neighbours (circle + label) have room on the arc.
        # one even arc close round her: from over her head down her open side
        start, end = math.radians(-92.0), math.radians(-222.0 + 5 * max(0, n - 6))
        step = (end - start) / max(1, n - 1)
        R = max(175 * S, (n - 1) * 68 * S / abs(end - start))      # more buttons: a wider arc
        cy = by + 70 * S
        # lift the whole arc if it would run off the bottom edge and squeeze the last buttons together
        cy = min(cy, self.H - d / 2 - lh - 4 * P - max(math.sin(start + k * step) * R for k in range(n)))
        t = self.radial_t.x
        for k, item in enumerate(items):
            a = start + k * step
            dx, dy = math.cos(a) * R, math.sin(a) * R
            if not left:
                dx = -dx                              # mirror for a Yumi on the left half
            # stagger: each button flies out of her a little after the previous one
            u = min(1.0, max(0.0, t * 1.5 - k * 0.06))
            u = 1 - (1 - u) ** 3
            px = cx + dx * u - d / 2
            py = cy + dy * u - d / 2
            py = min(max(py, 4 * P), self.H - d - lh - 4 * P)
            if self.ring_edit:
                self.ring_slots.append((px + d / 2, py + d / 2))
                if item and item[4] == self.ring_drag and self.ring_moved and self.pointer:
                    dragged = self.ring_tile_ops(item, self.pointer[0] - d / 2, self.pointer[1] - d / 2, d)
                else:
                    ops += self.ring_tile_ops(item, px, py, d)
                continue
            action, arg, icon, label, _id = item
            tw, th = self.text_size(label)
            px = min(max(px, tw / 2 - d / 2 + 4 * P), self.W - d / 2 - tw / 2 - 4 * P)
            circ = (px, py, d, d)
            lx, ly = px + d / 2 - tw / 2, py + d + P
            lab = (lx, ly, tw, th)
            hot = self.pointer is not None and (inside(circ, *self.pointer) or inside(lab, *self.pointer))
            ops.append(('circle', px, py, d, hot))
            ops.append(self.ring_icon_op(icon, px, py, d, 'red' if action == 'quit' else 'paper' if hot else 'fg'))
            if u > 0.6:
                # plain white letters with a hard one-pixel shadow, no plate under them
                ops.append(('text', lx + P, ly + P, label, 'shadow'))
                ops.append(('text', lx, ly, label, 'acc_hi' if hot else 'red' if action == 'quit' else 'white'))
                self.buttons.append((lab, action, arg))
            self.buttons.append((circ, action, arg))
        # a stable sort: labels over the neighbouring buttons, what you click in the editor over the labels
        ops.sort(key=lambda o: 1 if o[0] == 'text' else 2 if self.ring_edit and o[0] not in ('group', 'hollow') else 0)
        if self.ring_edit:
            ops += self.ring_done_ops(cx, cy, R, left) + dragged
        if self.buttons:
            xs = [b[0][0] for b in self.buttons] + [ix]
            ys = [b[0][1] for b in self.buttons] + [iy]
            xe = [b[0][0] + b[0][2] for b in self.buttons] + [ix + w * S]
            ye = [b[0][1] + b[0][3] for b in self.buttons] + [iy + h * S]
            self.hits['radial'] = (min(xs) - 6 * P, min(ys) - 6 * P, max(xe) - min(xs) + 12 * P,
                                   max(ye) - min(ys) + 12 * P)
        return ops

    # ------------------------------------------------------------------ timer
    # timer = {'end': monotonic end while running, 'left': seconds while paused/pending,
    #          'pending': start-at time after scrolling, 'typed': digits being typed,
    #          'done': until when the finished timer stays on screen, 'total': last set length}
    def timer_seconds(self):
        tm = self.timer
        if not tm:
            return 0
        if tm.get('done'):
            return 0
        if tm.get('end') is not None:
            return max(0.0, tm['end'] - self.now)
        return tm.get('left', 0)

    def timer_set(self, secs, start_in=1.2):
        secs = int(max(0, min(secs, 24 * 3600 - 1)))
        if secs <= 0:
            self.timer = None
            self.kb_hover = False
            return
        tm = self.timer or {}
        tm['total'] = secs
        tm.pop('done', None)
        if tm.get('end') is not None:
            tm['end'] = self.now + secs
        else:
            tm['left'] = secs
            tm['pending'] = self.now + start_in if start_in is not None else None
            if start_in == 0:
                tm['end'] = self.now + secs
                tm['pending'] = None
        self.timer = tm

    def timer_new(self):
        self.timer_set(300, start_in=3.0)
        if self.mode == 'docked' and not self.out:
            self.pop(True)

    def timer_toggle(self):
        tm = self.timer
        if not tm or tm.get('done'):
            self.timer = None
            return
        if tm.get('end') is not None:
            tm['left'] = max(0.0, tm['end'] - self.now)
            tm['end'] = None
            tm['pending'] = None
        else:
            tm['end'] = self.now + tm.get('left', 0)
            tm['pending'] = None

    @staticmethod
    def step_for(v, up):
        v = v if up else v - 1
        return 60 if v < 600 else 300 if v < 3600 else 900

    def scroll(self, dy):
        """mouse wheel: over her (or the moth, or the timer) it sets the timer. dy<0 = up"""
        if self.pointer is None or dy == 0:
            return False
        x, y = self.pointer
        if not any(inside(self.hits.get(k), x, y) for k in ('her', 'moth', 'timer')):
            return False
        if self.nap:
            return False
        v = int(round(self.timer_seconds()))
        up = dy < 0
        for _ in range(int(abs(dy)) or 1):
            step = self.step_for(v, up)
            v = (v // step + 1) * step if up else max(0, -(-v // step) * step - step)
        if self.timer and self.timer.get('typed') is not None:
            self.timer['typed'] = None
            self.timer_edit_end()
        self.timer_set(v)
        if self.mode == 'docked' and not self.out:
            self.pop(True)
        return True

    def key(self, name, text=''):
        """keys for the button form while it is open; else while the timer has the keyboard (pointer over it,
        or after a click on the digits): digits overwrite the digit under the cursor, arrows move it,
        Enter applies, Esc cancels"""
        if self.form:
            return self.form_key(name, text)
        if not self.kb_hover:
            return False
        tm = self.timer
        if tm is None:
            self.timer_set(1, start_in=None)
            tm = self.timer
            tm['left'] = 0
        name = name.replace('KP_', '')
        editing = tm.get('typed') is not None
        if len(name) == 1 and name.isdigit():
            if not editing:
                self.timer_edit(0)
            d = list(tm['typed'])
            if tm['cur'] < 4:
                d[tm['cur']] = name
                tm['cur'] += 1
            tm['typed'] = ''.join(d)
            return True
        if name in ('BackSpace', 'Left', 'Right', 'Home', 'End'):
            if not editing:
                return True
            if name == 'BackSpace' and tm['cur'] > 0:
                tm['cur'] -= 1
                d = list(tm['typed'])
                d[tm['cur']] = '0'
                tm['typed'] = ''.join(d)
            elif name == 'Left':
                tm['cur'] = max(0, tm['cur'] - 1)
            elif name == 'Right':
                tm['cur'] = min(4, tm['cur'] + 1)
            elif name == 'Home':
                tm['cur'] = 0
            elif name == 'End':
                tm['cur'] = 4
            return True
        if name in ('Return', 'Enter'):
            self.timer_apply()
            return True
        if name == 'Escape':
            tm['typed'] = None
            self.timer_edit_end()
            if not tm.get('left') and tm.get('end') is None:
                self.timer = None
                self.kb_hover = False
            return True
        if name == 'Delete':
            self.timer = None
            self.kb_hover = False
            return True
        return False

    def digit_slot_at(self, x):
        """which of the four digits is nearest to x (set while the timer window is drawn)"""
        xs = getattr(self, 'digit_x', None)
        if not xs:
            return 0
        return min(range(4), key=lambda k: abs(xs[k] - x))

    def timer_edit(self, cur=None):
        """click on the digits (or just typing): the keyboard is hers until Enter / Esc / a click
        elsewhere. The digits start as the time on the clock, so it can be fixed in place."""
        tm = self.timer
        if not tm or tm.get('done'):
            return
        if tm.get('typed') is None:
            v = int(math.ceil(self.timer_seconds()))
            m, sec = divmod(v, 60)
            if m > 99:
                m, sec = 99, 59
            if tm.get('end') is not None:
                tm['left'] = max(0.0, tm['end'] - self.now)
                tm['end'] = None
                tm['resume'] = True
            tm['pending'] = None
            tm['typed'] = f'{m:02d}{sec:02d}'
            tm['seed'] = tm['typed']
            tm['edit'] = True
            tm['cur'] = self.digit_slot_at(self.pointer[0]) if cur is None and self.pointer else (cur or 0)
        elif cur is None and self.pointer:
            tm['cur'] = self.digit_slot_at(self.pointer[0])
        self.kb_hover = True

    def timer_edit_end(self):
        tm = self.timer
        if not tm:
            return
        tm['edit'] = False
        tm.pop('seed', None)
        if tm.pop('resume', False) and tm.get('end') is None and tm.get('left'):
            tm['end'] = self.now + tm['left']

    def timer_apply(self):
        tm = self.timer
        if not tm:
            return
        typed = tm.get('typed')
        if not typed or typed == tm.get('seed'):
            tm['typed'] = None
            self.timer_edit_end()
            return
        tm['edit'] = False
        tm.pop('resume', None)
        tm.pop('seed', None)
        secs = int(typed[:2]) * 60 + int(typed[2:])
        tm['typed'] = None
        tm['end'] = None
        self.timer_set(secs, start_in=0)

    def timer_update(self, now):
        tm = self.timer
        if not tm:
            return
        if tm.get('done'):
            if now > tm['done']:
                self.timer = None
            return
        if tm.get('pending') and now >= tm['pending'] and not tm.get('typed'):
            tm['end'] = now + tm.get('left', 0)
            tm['pending'] = None
        if tm.get('end') is not None and now >= tm['end']:
            total = tm.get('total', 0)
            ru = self.settings.get('speech_lang') == 'ru'
            if total < 60:
                mins = f"{total} сек" if ru else f"{total} s"
            else:
                mins = f"{total // 60} мин" if ru else f"{total // 60} min"
            tm['end'] = None
            tm['left'] = 0
            tm['done'] = now + 12
            self.requests.append(('sound', 'timer'))
            if self.mode == 'docked' and not self.out and not self.sleeping:
                self.pop(True)
            self.say('timer_done', mins=mins)
            self.set_face('surprised', 3)

    def timer_text(self):
        tm = self.timer
        if tm and tm.get('typed') is not None:
            d = tm['typed']
            return f'{d[:2]}:{d[2:]}'
        v = int(math.ceil(self.timer_seconds()))
        h, rem = divmod(v, 3600)
        m, sec = divmod(rem, 60)
        return f'{h}:{m:02d}:{sec:02d}' if h else f'{m:02d}:{sec:02d}'

    def timer_ops(self, shown):
        S, P = self.S, self.P
        tm = self.timer
        ops = []
        text = self.timer_text()
        blink = tm.get('done') and int(self.now * 3) % 2 == 0
        if not shown or (self.mode == 'docked' and not self.out and not self.sleeping):
            # she is hidden: a small pill above the moth
            if not self.moth.visible():
                return ops
            tw, th = self.text_size(text)
            w, h = tw + 10 * P, 13 * P
            x = min(max(self.moth.x - w / 2, 4 * P), self.W - w - 4 * P)
            y = self.moth.y - self.moth.size()[1] / 2 - h - 3 * P
            ops.append(('panel', x, y, w, h, 'bubble' if blink else 'window'))
            ops.append(('text', x + 5 * P, y + (h - P - th) / 2, text, 'ink' if blink else 'fg'))
            self.hits['timer'] = (x, y, w, h)
            return ops
        title = tr(self.settings, 'timer')
        big_w = self.text_size(text)[0] * 2
        w = max(big_w + 14 * P, 92 * P)
        lh = self.text_size('Ag')[1]
        bh = 13 * P
        h = 4 * P + lh + 2 * lh + 3 * P + bh + 5 * P
        hx, hy = self.head_top()
        left = hx > self.W / 2
        x = hx - w - 78 * S if left else hx + 78 * S
        y = hy - 10 * S
        if self.radial and 'radial' in self.hits:
            rx, ry, rw, rh = self.hits['radial']
            y = min(y, ry - h - 4 * P)
        x = min(max(x, 4 * P), self.W - w - 4 * P)
        y = min(max(y, 4 * P), self.H - h - 4 * P)
        if self.tour:                                   # never under the tour panel: above it, or below
            tx, ty, tw, th, _l = self.tour_geom()
            if x < tx + tw and tx < x + w and y < ty + th and ty < y + h:
                y = ty - h - 4 * P
                if y < 4 * P:
                    y = ty + th + 4 * P
                y = min(max(y, 4 * P), self.H - h - 4 * P)
        editing = tm.get('typed') is not None
        ops.append(('panel', x, y, w, h, 'bubble' if blink else 'window'))
        ops.append(('text', x + 6 * P, y + 4 * P, title, 'ink' if blink else 'muted'))
        sp = 2 * P if editing else 0            # while editing the digits are spaced out so the
        ew = big_w + 4 * sp                      # cursor has a gap of its own to sit in
        dx0 = x + (w - ew) / 2
        box = (dx0 - 4 * P, y + 4 * P + lh, ew + 8 * P, 2 * lh)
        digits_hot = self.pointer is not None and inside(box, *self.pointer) and not tm.get('done')
        if editing:
            ops.append(('panel', *box, 'inset'))
        elif digits_hot:
            ops.append(('panel', *box, 'row_hot'))
        if not tm.get('done'):
            self.buttons.append((box, 'timer_edit', None))
            self.digit_x = [dx0 + self.text_size(text[:i])[0] * 2 + i * sp + self.text_size(text[i])[0]
                            for i in (0, 1, 3, 4)]
        ty = y + 4 * P + lh
        if editing:
            for i, ch in enumerate(text):
                ops.append(('text', dx0 + self.text_size(text[:i])[0] * 2 + i * sp, ty, ch, 'accent', 2))
            if int(self.now * 2) % 2 == 0:
                cur = tm.get('cur', 0)
                # a vertical bar in the gap right after the digit before the cursor
                idx = (0, 1, 3, 4)
                if cur == 0:
                    cx0 = dx0 - 2 * P
                else:
                    k = idx[cur - 1]
                    cx0 = dx0 + self.text_size(text[:k + 1])[0] * 2 + k * sp + P / 2
                ops.append(('rect', cx0, ty + 4 * P, P, 2 * lh - 8 * P, 'fg', 1.0))
        else:
            tcol = 'accent' if digits_hot else ('ink' if blink else 'fg')
            ops.append(('text', dx0, ty, text, tcol, 2))
        by = y + h - bh - 4 * P
        bw = (w - 14 * P) / 2
        running = tm.get('end') is not None
        if tm.get('done'):
            # finished: one wide Stop button, it silences the chime and closes the window
            labels = [(tr(self.settings, 'stop'), 'timer_stop')]
            bw = w - 12 * P
        else:
            labels = [(tr(self.settings, 'pause') if running else tr(self.settings, 'resume'), 'timer_toggle'),
                      (tr(self.settings, 'reset'), 'timer_reset')]
        for k, (lbl, act) in enumerate(labels):
            r = (x + 6 * P + k * (bw + 2 * P), by, bw, bh)
            hot = self.pointer is not None and inside(r, *self.pointer)
            ops.append(('panel', *r, 'button_hot' if hot else 'button'))
            tw, th = self.text_size(lbl)
            ops.append(('text', r[0] + (bw - tw) / 2, r[1] + (bh - P - th) / 2, lbl, 'fg'))
            self.buttons.append((r, act, None))
        self.hits['timer'] = (x, y, w, h)
        return ops

    def timer_hover(self, x, y):
        tm = self.timer
        over = tm is not None and inside(self.hits.get('timer'), x, y)
        editing = bool(tm and tm.get('edit'))
        if self.kb_hover and not over and not editing and tm and tm.get('typed'):
            self.timer_apply()
        self.kb_hover = (over or editing) and tm is not None and not tm.get('done')

    def input_rects(self):
        return [tuple(int(round(v)) for v in r) for r in self.hits.values()] + \
               [tuple(int(round(v)) for v in c['rect']) for c in self.cards] + \
               [tuple(int(round(v)) for v in b[0]) for b in self.buttons]

    def card_path_at(self, x, y):
        for c in self.cards:
            if c['path'] and inside(c['rect'], x, y):
                return c['path']
        return None


# «стоп» is heard by two ears: the wake word wait (stt_daemon's own process) and the
# click-listen (here, a different process). One shared strict reader: only a whole
# stop word (with an optional name in front) cuts the music — «место» from a video
# must not. The big ear hears a real shout under the music, so no guessing here.
from .stt_daemon import stop_exact as stop_command


MUSIC_WORDS = frozenset((
    'музыка', 'музыку', 'музыки', 'музыке', 'музыкой', 'песня', 'песню', 'песни',
    'трек', 'трека', 'треки', 'плейлист', 'плейлиста', 'рок', 'рока',
    'music', 'songs', 'song', 'track', 'tracks', 'playlist', 'rock'))
MUSIC_FILLERS = frozenset(('юми', 'yumi', 'а', 'и', 'ну', 'давай', 'пожалуйста',
                           'please', 'the', 'a', 'an', 'my', 'some'))
MUSIC_PLAY = frozenset((
    'включи', 'включить', 'включай', 'включать', 'запусти', 'запустить',
    'запускай', 'запускать', 'поставь', 'поставить', 'играй', 'играть',
    'play', 'start'))
# «продолжи» is not «включи»: it brings back the track «стоп» cut short
MUSIC_RESUME = frozenset((
    'продолжи', 'продолжай', 'продолжить', 'продолжим', 'продолжаем',
    'resume', 'continue', 'unpause'))
MUSIC_PAUSE = frozenset(('пауза', 'паузу', 'приостанови', 'приостановить', 'pause'))
MUSIC_STOP_ANY = frozenset(('стоп', 'стопи', 'останови', 'остановить', 'stop'))
MUSIC_STOP_MUSIC = frozenset(('выключи', 'выключить', 'выключать', 'выруби', 'выруб'))
MUSIC_LIKE_STRONG = frozenset(('лайк', 'лайкни', 'лайкнуть', 'залайкай', 'лайкнись',
                                'избранное', 'избранного', 'избранном',
                                'favorite', 'favorites', 'favourite', 'favourites'))
MUSIC_LIKE_WEAK = frozenset(('like', 'liked', 'heart'))
MUSIC_LIKE = MUSIC_LIKE_STRONG | MUSIC_LIKE_WEAK
MUSIC_NEXT = ('переключи', 'переключить', 'next', 'skip')
MUSIC_WHO_ASK = frozenset(('кто', 'что', 'какая', 'какой', 'чей',
                           'what', "what's", 'whats', 'who', 'which'))
MUSIC_WHO_PLAY = ('играет', 'играют', 'играла', 'играет', 'звучит', 'звучат',
                  'поёт', 'поет', 'playing', 'plays')
# «включи что-нибудь / любую / случайную»: a surprise, not a name
MUSIC_ANY = frozenset(('что-нибудь', 'нибудь', 'какую-нибудь', 'какая-нибудь',
                       'любую', 'любой', 'любая', 'любое', 'случайную', 'случайная',
                       'случайный', 'случайное', 'рандом', 'сюрприз',
                       'something', 'anything', 'whatever', 'random'))
# «включи исполнителя ... / группу ...»: the whole singer, not one song
MUSIC_ARTIST_W = ('исполнителя', 'исполнитель', 'исполнителя', 'артиста',
                  'группу', 'группы', 'artist', 'band', 'singer')
MUSIC_ALBUM_W = frozenset(('альбом', 'альбома', 'album'))
VOLUME_UP = frozenset(('громче', 'повысь', 'повысить', 'прибавь', 'прибавить',
                       'увеличь', 'увеличить', 'louder', 'up'))
VOLUME_DOWN = frozenset(('тише', 'тихо', 'убавь', 'убавить', 'уменьши', 'уменьшить',
                         'quieter', 'softer', 'lower'))
VOLUME_WORD = entities.VOLUME_WORD         # one dictionary for the rules and the skills
VOLUME_NUMBERS = entities.VOLUME_NUMBERS
VOLUME_ONES = entities.VOLUME_ONES
MUSIC_KNOWN = (MUSIC_WORDS | MUSIC_FILLERS | MUSIC_PLAY | MUSIC_RESUME | MUSIC_PAUSE
               | MUSIC_STOP_ANY | MUSIC_STOP_MUSIC | MUSIC_LIKE | set(MUSIC_NEXT)
               | VOLUME_UP | VOLUME_DOWN | VOLUME_WORD | set(VOLUME_NUMBERS)
               | {'следующ', 'предыдущ', 'дальше', 'назад', 'turn', 'off', 'on'})
VERB_ALL = (MUSIC_PLAY | MUSIC_PAUSE | MUSIC_STOP_MUSIC
            | {'переключи', 'переключить'})

# the words of a phrase the way the skills read them: lower case, punctuation gone,
# ё folded into е — one normalization for everything (nlu.py keeps it)
volume_tokens = nlu.normalize

CONFIRM_YES = frozenset(('да', 'давай', 'ага', 'ок', 'окей', 'ладно', 'конечно',
                         'запускай', 'запусти', 'yes', 'yeah', 'yep', 'sure',
                         'ok', 'okay', 'go', 'run'))
CONFIRM_NO = frozenset(('нет', 'не', 'не надо', 'отмена', 'отмени', 'откажись',
                        'no', 'nope', 'cancel', 'dont', "don't", 'stop'))

# the canonical matcher lives in addressing.py: the ears' fallback router and
# the speaker gate need the very same words before the phrase reaches her mind
ACQUAINTANCE_PHRASES = addressing.ACQUAINTANCE_PHRASES


def acquaintance_command(text):
    """True when the phrase asks Yumi to remember the speaker's voice."""
    return addressing.acquaintance_command(text)


def named_voice_label(label):
    """A real name, or '' for a generated placeholder like «Голос 1»."""
    from . import speaker as voices
    text = str(label or '').strip()
    return '' if voices.is_generic_label(text) else text


def _wake_words(word):
    """every name in the wake_word setting: «Юми, Юме, Захар» is three names.

    The old single-word settings stay as they were; a comma (or a semicolon)
    splits the list. Every consumer — the ears, the mind, the control panel —
    uses this one reading, so a name is never left behind in one of them.
    """
    parts = str(word or '').replace(';', ',').split(',')
    names = [' '.join(nlu.normalize(p)) for p in parts if p.strip()]
    return [n for n in names if n] or ['юми']


def _wake_spellings(word):
    """every spelling the ears may write for any of her names: the fixed hear-say
    list and the ones learned from live sessions (yumi/stt_daemon.py keeps that
    book). The import is lazy so the mind stays importable without the ears'
    dependencies."""
    out = set()
    try:
        from . import stt_daemon
        for name in _wake_words(word):
            out |= stt_daemon.variants(name) | stt_daemon.hearsay_load(name)
    except Exception:                       # noqa: BLE001 - an optional reader, never fatal
        pass
    return out


def _wake_head(token, word):
    """True when the first word of a heard phrase is any of her names, however
    the ears bent it: «юми», «юмию» (one letter), or a hear-say like «юный» /
    «юлий» that vosk writes when the name is quiet or the room is loud. Only
    one token is judged here — a name deep in the phrase is somebody's talking,
    not her cue."""
    if not token:
        return False
    for name in _wake_words(word):
        head = volume_tokens(name)
        first = head[0] if head else 'юми'
        if _near1(token, first) or any(_near1(token, s) for s in _wake_spellings(name)):
            return True
    return False


_LEAD_NOISE = frozenset(('на', 'а', 'ну', 'и', 'да', 'так', 'вот', 'эй', 'ой',
                        'алло', 'ладно', 'хорошо', 'просто'))


def _lead_noise_count(parts, word):
    """a stray particle left over from the previous phrase («на», «а», «ну»)
    may sit before the name on the tape. Drop it only when a name follows, so
    «на юми включи музыку» stays a music wish — not a search for a song «на»."""
    if len(parts) < 2:
        return 0
    heads = [volume_tokens(p) for p in parts[:2]]
    head = heads[0][0] if heads[0] else ''
    follower = heads[1][0] if heads[1] else ''
    return 2 if head in _LEAD_NOISE and follower and _wake_head(follower, word) else 0


def drop_name(text, word='юми'):
    """the phrase without any of her names at the head: the ears' readings
    sometimes keep it («Юми, время!», «юмию время», «юный время») — whisper leans
    on the name so hard it will not let go. Only the first word is judged: a name
    deep in the phrase is somebody's talking, not her cue"""
    toks = volume_tokens(text)
    if toks and _wake_head(toks[0], word):
        toks = toks[1:]
    else:
        noise = _lead_noise_count(toks, word)
        if noise:
            toks = toks[noise:]
    return ' '.join(toks)


def strip_wake_raw(text, word='юми'):
    """the same head cut as drop_name(), but on the raw phrase: case and commas
    survive, so addressee() can still tell «Борис, где ключи?» from her own name"""
    parts = str(text or '').split()
    if not parts:
        return ''
    head = volume_tokens(parts[0])
    if head and _wake_head(head[0], word):
        parts = parts[1:]
    else:
        noise = _lead_noise_count(parts, word)
        if noise:
            parts = parts[noise:]
    return ' '.join(parts)


def _near1(a, b):
    """True when the two words are one bent letter apart, and the bend is at the tail
    or a letter swapped: «сключи» and «включим» are «включи» through the ears' fingers,
    but «выключи» is the opposite verb — its extra «вы» stands at the head, never a pass"""
    if a == b:
        return True
    if len(a) == len(b):
        return sum(ca != cb for ca, cb in zip(a, b)) <= 1
    if abs(len(a) - len(b)) != 1:
        return False
    if len(a) > len(b):
        a, b = b, a                # b is one letter longer now
    return b[:-1] == a             # only a tail letter may appear or vanish


def _verbs(toks, verbs):
    """a token is one of the verbs, whole word or one bent letter away (four letters
    and up, so «да» never leans into anything)"""
    return any(t in verbs or (len(t) >= 4 and any(_near1(t, v) for v in verbs))
               for t in toks)


def _next_track_words(toks):
    """the words that name the next track: «следующий», «next», «skip» — they ask
    for it even with a whole play verb around («включи следующий трек»). Over the
    playing music the ears soften the sounds («следуший» for «следующий»), so any
    bent «следу…» counts too — but the chatting words that begin the same way
    («следует», «следуй за мной») are not her next track"""
    return any(t in MUSIC_NEXT[2:]
               or (t.startswith('следу') and len(t) >= 7
                   and not t.startswith(('следует', 'следуйте', 'следуй',
                                         'следуя', 'следова')))
               or (len(t) >= 5 and _near1(t, 'следующий')) for t in toks)


def _next_words(toks):
    """the words that ask to move on: the track words above, plus «дальше» — but a
    play verb nearby turns «дальше» into a resume («продолжай дальше»), not a skip"""
    return (_next_track_words(toks)
            or (any(t.startswith(('дальш', 'далш'))
                    or (len(t) >= 5 and _near1(t, 'дальше')) for t in toks)
                and not _verbs(toks, MUSIC_PLAY)))


def _prev_words(toks):
    """the words that ask for the track before: «предыдущий», «назад», «previous»,
    with the same ears' slips over the music forgiven"""
    return any(t.startswith(('предыдущ', 'предидущ', 'предъидущ'))
               or t in ('previous', 'rewind', 'назад')
               or (len(t) >= 5 and _near1(t, 'предыдущий')) for t in toks)


def _mind_log(what):
    """one line in the mind's diary (/tmp/yumi/mind.log): what she heard and what
    she made of it — without it a silence is a guess"""
    try:
        with open('/tmp/yumi/mind.log', 'a', encoding='utf-8') as f:
            f.write(f'{time.strftime("%H:%M:%S")} {what}\n')
    except OSError:
        pass


spoken_number = entities.spoken_number     # kept here: the music skill and the tests call it
bare_volume = entities.bare_volume


def _music_query(toks):
    """the name of the song out of the phrase: the words the music skill knows
    nothing about, in the order they were said («включи песню иван дорн» →
    «иван дорн») — her verbs and politeness are no part of a name, and the
    ears' bent verbs («включить» heard as «включитьь») go too"""
    skip = (MUSIC_KNOWN | MUSIC_ANY | MUSIC_ALBUM_W | set(MUSIC_ARTIST_W)
            | MUSIC_WHO_ASK)
    out = [t for t in toks
           if t not in skip
           and not t.startswith('исполнител')
           and not t.startswith(('следующ', 'предыдущ', 'дальш', 'далш'))
           and not (len(t) >= 4 and any(_near1(t, v) for v in VERB_ALL))]
    return ' '.join(out).strip(' -')


def music_control_text(text, lang='en', guess=False):
    """Convert voice text to a music command.

    Returns 'play' (her own library), 'pause', 'stop', 'next', 'previous',
    'who' (just the question «кто играет»: she names the artist and the track),
    'volume_up', 'volume_down', 'volume N' (the system volume, 10..100),
    or None if not a music command. The libraries answer with a pair instead:
    ('random', ''), ('song', name), ('artist', name), ('album', name) — she
    finds the song in Jellyfin (home) or her folders (away) and plays it.
    Whole words only: «включи музыку» plays, «выключи музыку» stops, and
    «включи свет» or the telly in the background is not hers to mind. The bare
    toggle 'play_pause' is for the hotkey only.

    guess=True: the phrase carried no music word and no custom command claimed
    it (Brain.heard_text asks only after voice_intent said no) — a bare name
    beside her verb («включи рамштайн») becomes a song to look for, the light
    words having gone to the buttons already.
    """
    toks = volume_tokens(text)
    if not toks:
        return None
    has_music = any(t in MUSIC_WORDS for t in toks)
    if 'не' in toks or 'not' in toks or "don't" in toks:
        return None                    # «не включай музыку» is not a wish, it is the opposite

    # «кто играет», «что за трек»: a question, not a wish — she names the song.
    # A command verb nearby («что включи музыку») is a wish, so the question yields.
    if (any(t in MUSIC_WHO_ASK for t in toks)
            and not (_verbs(toks, MUSIC_PLAY) or _verbs(toks, MUSIC_PAUSE)
                     or any(t in MUSIC_STOP_ANY or t in MUSIC_STOP_MUSIC
                            for t in toks))
            and not (_next_track_words(toks) or _prev_words(toks))
            and (_verbs(toks, MUSIC_WHO_PLAY) or has_music)):
        return 'who'

    def strangers():                   # words this skill knows nothing about
        return {t for t in toks
                if t not in MUSIC_KNOWN
                and not t.startswith(('следующ', 'предыдущ', 'дальш', 'далш'))
                and not (len(t) >= 4 and any(_near1(t, v) for v in VERB_ALL))}

    if any(t in MUSIC_STOP_ANY for t in toks):
        return 'stop'
    if has_music and not strangers() and (
            _verbs(toks, MUSIC_STOP_MUSIC)
            or ('turn' in toks and 'off' in toks and 'on' not in toks)):
        return 'stop'                  # «выключи музыку», but «выключи свет» is not hers

    # «юми, продолжи»: bring back the track she was stopped on — not a new one
    if _verbs(toks, MUSIC_RESUME):
        return 'resume'

    # the system volume: «тише», «громче», «громкость 50» (a digit or a word)
    if any(t in VOLUME_DOWN or t.startswith(('тише', 'тихо', 'потише'))
           for t in toks) and not any(t in VOLUME_UP for t in toks):
        return 'volume_down'
    if any(t in VOLUME_UP or t.startswith(('громче', 'погромче', 'повыс'))
           for t in toks):
        return 'volume_up'

    # «громкости 30» counts too: the ears' падежи and whisper's чуткие уши
    if any(t in VOLUME_WORD or t.startswith('громкост') for t in toks):
        for t in toks:
            n = spoken_number(t)
            if n is not None:
                return f'volume {n}'
    if _verbs(toks, MUSIC_PAUSE):
        return 'pause'
    if any(t in MUSIC_LIKE_STRONG for t in toks):
        return 'like'
    if any(t in MUSIC_LIKE_WEAK for t in toks) and not (_verbs(toks, MUSIC_PLAY) and strangers()):
        return 'like'
    if _next_track_words(toks):
        return 'next'
    if _next_words(toks):              # «дальше», when it is not «продолжай дальше»
        return 'next'
    if _prev_words(toks):
        return 'previous'
    if _verbs(toks, MUSIC_NEXT[:2]):               # «переключи музыку»: the next one
        return 'next' if has_music else None

    # the libraries: «включи песню крылья», «включи что-нибудь», «включи
    # исполнителя аквариум» — a name is everything she does not know here
    if _verbs(toks, MUSIC_PLAY) and strangers():
        strng = strangers()
        if strng <= MUSIC_ANY or strng == {'что', 'нибудь'}:
            return ('random', '')                  # «включи что-нибудь»: a surprise
        if any(t.startswith('исполнител') or t in MUSIC_ARTIST_W for t in toks):
            q = _music_query(toks)
            return ('artist', q) if q else None
        if any(t in MUSIC_ALBUM_W for t in toks):
            q = _music_query(toks)
            return ('album', q) if q else None
        if has_music or guess:
            q = _music_query(toks)
            if q:
                return ('song', q)                 # «включи песню крылья»
            if strng <= MUSIC_WHO_ASK:             # «что включи музыку»: the ears
                pass                               # garbled it, but the wish is hers
            else:
                return None

    if _verbs(toks, MUSIC_PLAY):
        if has_music or not strangers():
            return 'play'
        return None                    # «включи свет» is not hers to do
    if has_music and not strangers():  # just «музыку»: her library, please
        return 'play'
    return None
