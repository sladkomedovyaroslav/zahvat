# -*- coding: utf-8 -*-
"""
ЗАХВАТ ТЕРРИТОРИИ — игра в стиле Paper.io (pygame).

Управление:
    стрелки / WASD  — поворот
    зажатая ЛКМ     — вести игрока к курсору
    Esc или P       — меню паузы (настройки, громкость музыки и звуков)
    F11             — полный экран
    ПРОБЕЛ / Enter  — выбрать пункт меню

Правила:
    * Выезжайте за пределы своей территории и возвращайтесь обратно —
      замкнутая область станет вашей.
    * Пока вы вне своей территории, за вами тянется след. Если кто-то
      заденет ваш след — вы проиграете.
    * Заденьте чужой след — соперник проиграет, а ВСЯ его территория
      достанется вам.
    * Нельзя пересекать собственный след.
"""

import json
import math
import os
import random
import sys
import threading
from array import array

try:
    import pygame
except ImportError:  # pygame не установлен
    pygame = None

# --------------------------------------------------------------------------
#  Настройки
# --------------------------------------------------------------------------
GRID_W, GRID_H = 90, 90     # размер карты в клетках
CELL = 26                   # размер клетки в пикселях
TICK = 0.11                 # секунд на один шаг (скорость игры)
SCREEN_W, SCREEN_H = 1000, 700
NUM_BOTS = 7
BOT_RESPAWN = 3.0           # через сколько секунд бот появляется снова

DIRS = [(1, 0), (0, -1), (-1, 0), (0, 1)]
TWO_PI = 2 * math.pi

PALETTE = [
    (255, 82, 112),    # игрок — «арбузный» розово-красный
    (66, 165, 245),
    (102, 187, 106),
    (255, 167, 38),
    (171, 71, 188),
    (38, 198, 218),
    (255, 213, 79),
    (141, 110, 99),
    (236, 64, 122),
]

# цвета оформления
GRASS = (92, 184, 104)
WALL = (46, 118, 80)
FLOOR_A = (234, 250, 243)
FLOOR_B = (223, 244, 235)
WHITE = (255, 255, 255)
DARK = (22, 34, 52)
GOLD = (255, 214, 64)

SETTINGS_PATH = os.path.join(os.path.expanduser("~"), ".territory_game.json")
DEFAULT_SETTINGS = {"music": 0.5, "sfx": 0.7, "names": True, "fx": True,
                    "best": 0.0}


def mix(c1, c2, t):
    """Смешивание двух цветов: t=0 -> c1, t=1 -> c2."""
    return tuple(int(c1[i] + (c2[i] - c1[i]) * t) for i in range(3))


def clamp(v, lo, hi):
    return lo if v < lo else hi if v > hi else v


def load_settings():
    s = dict(DEFAULT_SETTINGS)
    try:
        with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        for k, d in DEFAULT_SETTINGS.items():
            if k in data and isinstance(data[k], type(d)):
                s[k] = data[k]
            elif k in data and isinstance(d, float) and isinstance(data[k], int):
                s[k] = float(data[k])
    except Exception:
        pass
    s["music"] = clamp(s["music"], 0.0, 1.0)
    s["sfx"] = clamp(s["sfx"], 0.0, 1.0)
    return s


def save_settings(s):
    try:
        with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
            json.dump(s, f)
    except Exception:
        pass


# --------------------------------------------------------------------------
#  Генерация звуков (без внешних файлов — всё синтезируется в коде)
# --------------------------------------------------------------------------
def make_tone(sr, dur, f0, f1=None, vol=0.5, wave="sine", attack=0.004,
              power=1.6):
    """Один тон: плавный переход частоты f0 -> f1, затухающая огибающая."""
    n = max(1, int(sr * dur))
    out = [0.0] * n
    ph = 0.0
    att = max(1, int(sr * attack))
    for i in range(n):
        t = i / n
        f = f0 if f1 is None else f0 + (f1 - f0) * t
        ph += TWO_PI * f / sr
        s = math.sin(ph)
        if wave == "square":
            s = 0.6 if s >= 0 else -0.6
        elif wave == "tri":
            s = (2.0 / math.pi) * math.asin(s)
        elif wave == "soft":
            s = s + 0.3 * math.sin(2 * ph)
        env = (1.0 - t) ** power
        if i < att:
            env *= i / att
        out[i] = s * env * vol
    return out


def mix_in(buf, snd, start):
    end = min(len(buf), start + len(snd))
    for i in range(start, end):
        buf[i] += snd[i - start]


def combine(sr, parts):
    length = max(int(sr * s) + len(t) for s, t in parts)
    buf = [0.0] * length
    for s, t in parts:
        mix_in(buf, t, int(sr * s))
    return buf


def to_pcm(samples, ch=1, normalize=None):
    scale = 1.0
    if normalize:
        peak = max(1e-9, max(abs(s) for s in samples))
        scale = normalize / peak
    ints = array("h", [int(clamp(s * scale, -1.0, 1.0) * 32000)
                       for s in samples])
    if ch == 2:
        st = array("h", [0]) * (len(ints) * 2)
        st[0::2] = ints
        st[1::2] = ints
        ints = st
    return ints.tobytes()


def build_sfx(sr):
    """Набор коротких звуковых эффектов: имя -> (сэмплы, громкость)."""
    T = lambda *a, **k: make_tone(sr, *a, **k)
    fx = {}
    fx["click"] = (T(0.07, 900, 1300, vol=0.5, power=2.0), 0.7)
    fx["start"] = (combine(sr, [
        (0.00, T(0.20, 523.25, vol=0.45, wave="tri")),
        (0.09, T(0.20, 659.25, vol=0.45, wave="tri")),
        (0.18, T(0.20, 783.99, vol=0.45, wave="tri")),
        (0.27, T(0.34, 1046.5, vol=0.50, wave="tri")),
    ]), 0.8)
    fx["capture"] = (combine(sr, [
        (0.00, T(0.18, 659.25, vol=0.5, wave="tri")),
        (0.07, T(0.18, 783.99, vol=0.5, wave="tri")),
        (0.14, T(0.28, 1046.5, vol=0.55, wave="tri")),
    ]), 0.8)
    fx["big"] = (combine(sr, [
        (0.00, T(0.20, 523.25, vol=0.5, wave="tri")),
        (0.06, T(0.20, 659.25, vol=0.5, wave="tri")),
        (0.12, T(0.20, 783.99, vol=0.5, wave="tri")),
        (0.18, T(0.22, 1046.5, vol=0.5, wave="tri")),
        (0.24, T(0.40, 1318.5, vol=0.55, wave="tri")),
        (0.24, T(0.40, 659.25, vol=0.25, wave="soft")),
    ]), 0.9)
    fx["kill"] = (combine(sr, [
        (0.00, T(0.10, 300, 700, vol=0.40, wave="square", power=1.2)),
        (0.08, T(0.22, 880, vol=0.50, wave="tri")),
        (0.16, T(0.34, 1174.7, vol=0.55, wave="tri")),
    ]), 0.85)
    fx["death"] = (combine(sr, [
        (0.00, T(0.75, 440, 110, vol=0.40, wave="square", power=1.1)),
        (0.10, T(0.55, 330, 80, vol=0.45, wave="tri", power=1.1)),
    ]), 0.9)
    return fx


def build_music(sr):
    """Спокойная зацикленная мелодия: арпеджио + бас + мелодия (16 секунд)."""
    beat = 0.25                     # длительность восьмой ноты (120 bpm)
    bars = 8
    total = int(sr * beat * 8 * bars)
    buf = [0.0] * total
    cache = {}

    def note(freq, dur, vol, wave):
        key = (freq, dur, vol, wave)
        if key not in cache:
            cache[key] = make_tone(sr, dur, freq, vol=vol, wave=wave,
                                   attack=0.01, power=1.8)
        return cache[key]

    chords = [  # Am - F - C - G
        ([220.00, 261.63, 329.63], 110.00),
        ([174.61, 220.00, 261.63], 87.31),
        ([261.63, 329.63, 392.00], 130.81),
        ([196.00, 246.94, 293.66], 98.00),
    ]
    arp_pattern = [0, 1, 2, 1, 0, 1, 2, 1]
    melody = {
        4: [(659.25, 3), (587.33, 1), (523.25, 2), (587.33, 2)],
        5: [(523.25, 3), (440.00, 1), (523.25, 4)],
        6: [(659.25, 2), (783.99, 2), (659.25, 2), (523.25, 2)],
        7: [(587.33, 3), (493.88, 1), (587.33, 4)],
    }
    for bar in range(bars):
        notes, bass = chords[bar % 4]
        bar_start = bar * 8 * beat
        for i, idx in enumerate(arp_pattern):
            f = notes[idx] * 2
            mix_in(buf, note(f, 0.32, 0.17, "tri"),
                   int(sr * (bar_start + i * beat)))
        for half in (0, 4):
            mix_in(buf, note(bass, 0.95, 0.42, "sine"),
                   int(sr * (bar_start + half * beat)))
        if bar in melody:
            pos = 0
            for f, ln in melody[bar]:
                mix_in(buf, note(f, ln * beat * 0.95, 0.24, "soft"),
                       int(sr * (bar_start + pos * beat)))
                pos += ln
    fade = int(sr * 0.01)       # короткие фейды, чтобы не щёлкало на стыке
    for i in range(fade):
        k = i / fade
        buf[i] *= k
        buf[total - 1 - i] *= k
    return buf


class Audio:
    """Звук и музыка. Если звуковой карты нет — все методы просто молчат."""

    def __init__(self, music_vol, sfx_vol):
        self.ok = False
        self.sounds = {}
        self.base = {}
        self.music = None
        self.chan = None
        self._pcm = None
        self.music_vol = music_vol
        self.sfx_vol = sfx_vol
        try:
            init = pygame.mixer.get_init()
            if not init:
                return
            sr, fmt, ch = init
            if fmt not in (-16, 32784) or ch not in (1, 2):
                return
            self.sr, self.ch = sr, ch
            for name, (samples, gain) in build_sfx(sr).items():
                self.sounds[name] = pygame.mixer.Sound(
                    buffer=to_pcm(samples, ch))
                self.base[name] = gain
            pygame.mixer.set_reserved(1)
            self.chan = pygame.mixer.Channel(0)
            self.ok = True
            self.set_sfx(sfx_vol)
            threading.Thread(target=self._gen_music, daemon=True).start()
        except Exception:
            self.ok = False

    def _gen_music(self):
        try:
            self._pcm = to_pcm(build_music(self.sr), self.ch, normalize=0.85)
        except Exception:
            self._pcm = None

    def update(self):
        """Вызывается каждый кадр: запускает музыку, когда она сгенерирована."""
        if self.ok and self._pcm is not None and self.music is None:
            try:
                self.music = pygame.mixer.Sound(buffer=self._pcm)
                self._pcm = None
                self.set_music(self.music_vol)
                self.chan.play(self.music, loops=-1)
            except Exception:
                self.ok = False

    def set_music(self, v):
        self.music_vol = v
        if self.ok and self.music is not None:
            self.music.set_volume(v * 0.55)

    def set_sfx(self, v):
        self.sfx_vol = v
        if self.ok:
            for name, snd in self.sounds.items():
                snd.set_volume(v * self.base[name])

    def play(self, name):
        if self.ok and name in self.sounds:
            self.sounds[name].play()


# --------------------------------------------------------------------------
#  Игровая логика (не зависит от pygame — можно тестировать отдельно)
# --------------------------------------------------------------------------
class Entity:
    def __init__(self, eid, name, color, is_player=False):
        self.id = eid
        self.name = name
        self.is_player = is_player
        self.color = color
        self.c_land = mix(color, WHITE, 0.14)
        self.c_trail = mix(color, WHITE, 0.38)
        self.c_edge = mix(color, (0, 0, 0), 0.30)
        self.c_hi = mix(color, WHITE, 0.55)

        self.alive = False
        self.x = self.y = 0
        self.px = self.py = 0          # предыдущая клетка (для анимации)
        self.dir = (1, 0)
        self.next_dir = (1, 0)
        self.trail = []
        self.count = 0                 # сколько клеток территории
        self.kills = 0
        self.respawn = 0.0

        # для ботов
        self.mode = "out"
        self.out_steps = 0
        self.home = (0, 0)


class World:
    def __init__(self):
        self.W, self.H = GRID_W, GRID_H
        self.owner = [[-1] * self.W for _ in range(self.H)]
        self.trail = [[-1] * self.W for _ in range(self.H)]
        self.ents = []
        self.events = []     # события для звуков/эффектов (читает интерфейс)
        self.player = Entity(0, "Вы", PALETTE[0], is_player=True)
        self.ents.append(self.player)
        for i in range(NUM_BOTS):
            self.ents.append(Entity(i + 1, "Бот %d" % (i + 1),
                                    PALETTE[1 + i % (len(PALETTE) - 1)]))
        self.death_reason = ""
        self.acc = 0.0
        for b in self.ents[1:]:
            self.spawn(b)

    # ---------------- вспомогательные ----------------
    def set_owner(self, x, y, e):
        prev = self.owner[y][x]
        if prev == e.id:
            return
        if prev != -1:
            self.ents[prev].count -= 1
        self.owner[y][x] = e.id
        e.count += 1

    def percent(self, e):
        return 100.0 * e.count / (self.W * self.H)

    # ---------------- появление / смерть ----------------
    def spawn(self, e):
        W, H = self.W, self.H
        x = y = 0
        for _ in range(300):
            x = random.randint(5, W - 6)
            y = random.randint(5, H - 6)
            free = True
            for yy in range(y - 3, y + 4):
                for xx in range(x - 3, x + 4):
                    if self.owner[yy][xx] != -1 or self.trail[yy][xx] != -1:
                        free = False
                        break
                if not free:
                    break
            if free:
                break
        for yy in range(y - 1, y + 2):
            for xx in range(x - 1, x + 2):
                self.set_owner(xx, yy, e)
        e.x = e.px = x
        e.y = e.py = y
        e.dir = e.next_dir = random.choice(DIRS)
        e.trail = []
        e.alive = True
        e.mode = "out"
        e.out_steps = random.randint(5, 14)
        e.home = (x, y)
        e.kills = 0
        self.events.append(("spawn", e))

    def kill(self, e, reason="", killer=None, silent=False):
        """Убить e. Если есть killer — ВСЯ территория жертвы переходит ему."""
        if not e.alive:
            return
        for (x, y) in e.trail:
            if self.trail[y][x] == e.id:
                self.trail[y][x] = -1
        e.trail = []

        heir = killer if (killer is not None and killer is not e
                          and killer.alive) else None
        gained = 0
        for y in range(self.H):
            row = self.owner[y]
            for x in range(self.W):
                if row[x] == e.id:
                    if heir is not None:
                        self.set_owner(x, y, heir)
                        gained += 1
                    else:
                        row[x] = -1
        e.count = 0
        e.alive = False
        e.respawn = BOT_RESPAWN
        if heir is not None:
            heir.kills += 1
        if e.is_player:
            self.death_reason = reason
        if not silent:
            self.events.append(("death", e, heir))
            if heir is not None:
                self.events.append(("kill", heir, e, gained))

    # ---------------- захват территории ----------------
    def close_trail(self, e):
        before = e.count
        for (x, y) in e.trail:
            self.trail[y][x] = -1
            self.set_owner(x, y, e)
        e.trail = []
        self.fill_enclosed(e)
        e.mode = "out"
        e.out_steps = random.randint(5, 14)
        self.events.append(("capture", e, e.count - before))

    def fill_enclosed(self, e):
        W, H, owner = self.W, self.H, self.owner
        eid = e.id
        outside = [[False] * W for _ in range(H)]
        stack = []
        for x in range(W):
            for y in (0, H - 1):
                if owner[y][x] != eid and not outside[y][x]:
                    outside[y][x] = True
                    stack.append((x, y))
        for y in range(H):
            for x in (0, W - 1):
                if owner[y][x] != eid and not outside[y][x]:
                    outside[y][x] = True
                    stack.append((x, y))
        while stack:
            x, y = stack.pop()
            for dx, dy in DIRS:
                nx, ny = x + dx, y + dy
                if 0 <= nx < W and 0 <= ny < H and not outside[ny][nx] \
                        and owner[ny][nx] != eid:
                    outside[ny][nx] = True
                    stack.append((nx, ny))
        for y in range(H):
            for x in range(W):
                if not outside[y][x] and owner[y][x] != eid:
                    self.set_owner(x, y, e)
        # если у кого-то отобрали всю землю — он проигрывает
        for o in self.ents:
            if o is not e and o.alive and o.count <= 0:
                self.kill(o, "Всю вашу территорию захватил: %s" % e.name, e)

    # ---------------- шаг игры ----------------
    def step_entity(self, e):
        if not e.alive:
            return
        if e.is_player:
            nd = e.next_dir
            if (nd[0] + e.dir[0], nd[1] + e.dir[1]) != (0, 0):
                e.dir = nd
        else:
            self.bot_think(e)

        e.px, e.py = e.x, e.y
        nx, ny = e.x + e.dir[0], e.y + e.dir[1]
        if not (0 <= nx < self.W and 0 <= ny < self.H):
            return  # упёрлись в границу — стоим на месте

        t = self.trail[ny][nx]
        if t != -1:
            if t == e.id:
                self.kill(e, "Вы врезались в собственный след")
                return
            victim = self.ents[t]
            self.kill(victim, "Вас перерезал: %s" % e.name, e)

        e.x, e.y = nx, ny
        if self.owner[ny][nx] == e.id:
            if e.trail:
                self.close_trail(e)
        else:
            if not e.trail:
                e.home = (e.px, e.py)
                e.mode = "out"
            e.trail.append((nx, ny))
            self.trail[ny][nx] = e.id

    def nearest_enemy_trail(self, e, radius):
        best, bd = None, radius + 1
        for o in self.ents:
            if o is e or not o.alive or not o.trail:
                continue
            for (tx, ty) in o.trail:
                d = abs(tx - e.x) + abs(ty - e.y)
                if d < bd:
                    bd, best = d, (tx, ty)
        return best

    def biggest(self):
        best = None
        for o in self.ents:
            if o.alive and (best is None or o.count > best.count):
                best = o
        return best

    def out_len(self, e):
        """Сколько шагов бот едет за пределами базы (у крупных — дальше)."""
        share = e.count / float(self.W * self.H)
        return random.randint(5, 14) + int(share * 90)

    def bot_think(self, e):
        x, y = e.x, e.y

        def ok(d):
            nx, ny = x + d[0], y + d[1]
            if not (0 <= nx < self.W and 0 <= ny < self.H):
                return False
            if self.trail[ny][nx] == e.id:
                return False
            if d[0] == -e.dir[0] and d[1] == -e.dir[1]:
                return False
            return True

        opts = [d for d in DIRS if ok(d)]
        if not opts:
            return

        if not e.trail:
            e.mode = "out"
            e.out_steps = self.out_len(e)
            # слишком крупный бот «патрулирует» базу и не расширяется дальше
            if e.count > 0.35 * self.W * self.H:
                inner = [d for d in opts
                         if self.owner[y + d[1]][x + d[0]] == e.id]
                if inner:
                    opts = inner
                    if e.dir in inner and random.random() > 0.2:
                        return
                    e.dir = random.choice(inner)
                    return
        elif e.mode == "out":
            e.out_steps -= 1
            if e.out_steps <= 0:
                e.mode = "home"

        if e.mode == "home" and e.trail:
            hx, hy = e.home
            if self.owner[hy][hx] != e.id:
                # старая точка выхода потеряна — просто продолжаем гулять
                e.mode = "out"
                e.out_steps = random.randint(4, 10)
            else:
                best = min(abs(x + d[0] - hx) + abs(y + d[1] - hy)
                           for d in opts)
                cands = [d for d in opts
                         if abs(x + d[0] - hx) + abs(y + d[1] - hy) == best]
                e.dir = random.choice(cands)
                return

        # «резинка»: если кто-то слишком разросся — на него охотятся все
        big = self.biggest()
        if big is not None and big is not e and big.trail \
                and big.count > 0.22 * self.W * self.H \
                and len(e.trail) < 25 and random.random() < 0.75:
            bx_, by_ = min(big.trail,
                           key=lambda c: abs(c[0] - x) + abs(c[1] - y))
            if abs(bx_ - x) + abs(by_ - y) <= 28:
                best = min(abs(x + d[0] - bx_) + abs(y + d[1] - by_)
                           for d in opts)
                cands = [d for d in opts
                         if abs(x + d[0] - bx_) + abs(y + d[1] - by_) == best]
                e.dir = random.choice(cands)
                return

        # охота: если рядом чужой след — едем перерезать его
        if len(e.trail) < 10 and random.random() < 0.30:
            tgt = self.nearest_enemy_trail(e, 7)
            if tgt is not None:
                tx, ty = tgt
                best = min(abs(x + d[0] - tx) + abs(y + d[1] - ty)
                           for d in opts)
                cands = [d for d in opts
                         if abs(x + d[0] - tx) + abs(y + d[1] - ty) == best]
                e.dir = random.choice(cands)
                return

        if ok(e.dir) and random.random() > 0.12:
            return
        e.dir = random.choice(opts)

    def update(self, dt):
        """Обновить мир на dt секунд. Возвращает долю шага для анимации."""
        self.acc += dt
        while self.acc >= TICK:
            self.acc -= TICK
            for e in self.ents:
                self.step_entity(e)
        for b in self.ents[1:]:
            if not b.alive:
                b.respawn -= dt
                if b.respawn <= 0:
                    self.spawn(b)
        return self.acc / TICK


# --------------------------------------------------------------------------
#  Интерфейс и графика
# --------------------------------------------------------------------------
BUTTON_STYLES = {
    "primary": ((255, 86, 120), (255, 122, 150), (190, 44, 80)),
    "secondary": ((70, 160, 240), (106, 186, 255), (34, 106, 188)),
    "danger": ((122, 136, 162), (150, 164, 190), (78, 90, 114)),
}


class App:
    def __init__(self):
        pygame.mixer.pre_init(22050, -16, 1, 512)
        pygame.init()
        try:
            self.screen = pygame.display.set_mode(
                (SCREEN_W, SCREEN_H), pygame.SCALED | pygame.RESIZABLE)
        except Exception:
            self.screen = pygame.display.set_mode((SCREEN_W, SCREEN_H))
        pygame.display.set_caption("Захват территории")
        self.clock = pygame.time.Clock()

        names = "segoeui,arial,dejavusans,liberationsans,freesans"
        self.f_small = pygame.font.SysFont(names, 15, bold=True)
        self.f_text = pygame.font.SysFont(names, 20, bold=True)
        self.f_mid = pygame.font.SysFont(names, 26, bold=True)
        self.f_big = pygame.font.SysFont(names, 44, bold=True)
        self.f_huge = pygame.font.SysFont(names, 68, bold=True)

        self.settings = load_settings()
        self.audio = Audio(self.settings["music"], self.settings["sfx"])
        self.world = World()
        self.fullscreen = False

        self.state = "menu"          # menu / play / pause / settings / dead
        self.settings_from = "menu"
        self.running = True
        self.prog = 0.0
        self.frame = 0
        self.time = 0.0
        self.cam_x = self.cam_y = 0.0
        self.shake = 0.0
        self.dead_t = 0.0
        self.last_pct = 0.0
        self.particles = []
        self.floats = []
        self.panel_cache = {}
        self.name_cache = {}
        self.leader = None

        r = int(CELL * 0.62)
        self.head_r = r
        self.head_shadow = pygame.Surface((r * 2 + 10, r + 12), pygame.SRCALPHA)
        pygame.draw.ellipse(self.head_shadow, (0, 0, 0, 70),
                            self.head_shadow.get_rect())
        self.mini = pygame.Surface((GRID_W, GRID_H))
        self.mini_scaled = pygame.Surface((130, 130))

        self.items = []
        self.focus = 0
        self.drag = None
        self.title = ""
        self.lines = []
        self.card = pygame.Rect(0, 0, 10, 10)
        self.set_screen("menu")

        # заранее прокручиваем мир, чтобы на заставке уже кипела жизнь
        for _ in range(60):
            self.world.update(TICK)
        self.world.events = []
        self.snap_camera()

    # ======================================================================
    #  Меню
    # ======================================================================
    def set_screen(self, name):
        self.screen_name = name
        self.lines = []
        btn = lambda label, action, style="primary": {
            "kind": "button", "label": label, "action": action, "style": style}
        if name == "menu":
            self.title = ""
            self.items = [btn("Играть", "play"),
                          btn("Настройки", "settings", "secondary"),
                          btn("Выход", "quit", "danger")]
        elif name == "pause":
            self.title = "Пауза"
            self.items = [btn("Продолжить", "resume"),
                          btn("Настройки", "settings", "secondary"),
                          btn("В главное меню", "to_menu", "danger")]
        elif name == "settings":
            self.title = "Настройки"
            self.items = [
                {"kind": "slider", "label": "Музыка", "key": "music"},
                {"kind": "slider", "label": "Звуки", "key": "sfx"},
                {"kind": "toggle", "label": "Имена над игроками",
                 "key": "names"},
                {"kind": "toggle", "label": "Эффекты и частицы", "key": "fx"},
                btn("Полный экран (F11)", "fullscreen", "secondary"),
                btn("Назад", "back", "danger"),
            ]
        elif name == "dead":
            self.title = "Вы проиграли"
            self.lines = [self.world.death_reason,
                          "Территория: %.1f%%    Убийств: %d" % (
                              self.last_pct, self.world.player.kills),
                          "Лучший результат: %.1f%%" % self.settings["best"]]
            self.items = [btn("Играть снова", "restart"),
                          btn("В главное меню", "to_menu", "danger")]
        self.focus = 0
        self.drag = None
        self.layout()

    def layout(self):
        heights = {"button": 54, "slider": 66, "toggle": 46}
        widths = {"button": 340, "slider": 380, "toggle": 380}
        gap = 14
        items_h = sum(heights[i["kind"]] for i in self.items) + \
            gap * (len(self.items) - 1)
        top_pad = 28
        if self.title:
            top_pad = 92
        top_pad += 30 * len(self.lines) + (10 if self.lines else 0)
        card_h = top_pad + items_h + 34
        card_w = 460
        cy = (SCREEN_H - card_h) // 2 + (50 if not self.title else 0)
        self.card = pygame.Rect((SCREEN_W - card_w) // 2, cy, card_w, card_h)
        y = cy + top_pad
        for it in self.items:
            w, h = widths[it["kind"]], heights[it["kind"]]
            it["rect"] = pygame.Rect((SCREEN_W - w) // 2, y, w, h)
            y += h + gap

    def slider_set(self, it, mx):
        r = it["rect"]
        tx, tw = r.x + 12, r.w - 24
        v = clamp((mx - tx) / float(tw), 0.0, 1.0)
        v = round(v * 20) / 20.0
        if v != self.settings[it["key"]]:
            self.settings[it["key"]] = v
            self.apply_audio()

    def apply_audio(self):
        self.audio.set_music(self.settings["music"])
        self.audio.set_sfx(self.settings["sfx"])

    def activate(self, i):
        it = self.items[i]
        self.audio.play("click")
        if it["kind"] == "toggle":
            self.settings[it["key"]] = not self.settings[it["key"]]
            return
        if it["kind"] != "button":
            return
        a = it["action"]
        if a in ("play", "restart"):
            self.start_game()
        elif a == "settings":
            self.settings_from = self.state
            self.state = "settings"
            self.set_screen("settings")
        elif a == "quit":
            self.running = False
        elif a == "resume":
            self.state = "play"
        elif a == "to_menu":
            self.to_menu()
        elif a == "back":
            self.close_settings()
        elif a == "fullscreen":
            self.toggle_fullscreen()

    def close_settings(self):
        save_settings(self.settings)
        self.state = self.settings_from
        self.set_screen("menu" if self.state == "menu" else "pause")

    def toggle_fullscreen(self):
        try:
            pygame.display.toggle_fullscreen()
            self.fullscreen = not self.fullscreen
        except Exception:
            pass

    def start_game(self):
        p = self.world.player
        if p.alive:
            self.world.kill(p, "", None, silent=True)
        self.world.spawn(p)
        self.world.events = [ev for ev in self.world.events
                             if ev[0] != "spawn"]
        self.state = "play"
        self.last_pct = self.world.percent(p)
        self.particles = []
        self.floats = []
        self.shake = 0.0
        self.audio.play("start")
        self.snap_camera()

    def to_menu(self):
        p = self.world.player
        if p.alive:
            self.world.kill(p, "", None, silent=True)
        self.state = "menu"
        self.set_screen("menu")

    def pause(self):
        self.state = "pause"
        self.set_screen("pause")

    def on_player_dead(self):
        self.state = "dead"
        self.dead_t = 0.0
        if self.last_pct > self.settings["best"]:
            self.settings["best"] = round(self.last_pct, 2)
        save_settings(self.settings)
        self.set_screen("dead")

    # ======================================================================
    #  Камера и вспомогательные функции
    # ======================================================================
    def ent_px(self, e):
        pr = self.prog
        return ((e.px + (e.x - e.px) * pr) * CELL + CELL / 2.0,
                (e.py + (e.y - e.py) * pr) * CELL + CELL / 2.0)

    def camera_target(self):
        p = self.world.player
        target = None
        if p.alive:
            target = self.ent_px(p)
        else:
            best = None
            for b in self.world.ents[1:]:
                if b.alive and (best is None or b.count > best.count):
                    best = b
            if best is not None:
                target = self.ent_px(best)
        if target is None:
            return self.cam_x, self.cam_y
        tx = clamp(target[0] - SCREEN_W / 2.0, -60, GRID_W * CELL - SCREEN_W + 60)
        ty = clamp(target[1] - SCREEN_H / 2.0, -60, GRID_H * CELL - SCREEN_H + 60)
        return tx, ty

    def snap_camera(self):
        self.cam_x, self.cam_y = self.camera_target()

    def on_screen(self, e, margin=60):
        px, py = self.ent_px(e)
        sx, sy = px - self.cam_x, py - self.cam_y
        return -margin < sx < SCREEN_W + margin and -margin < sy < SCREEN_H + margin

    # ======================================================================
    #  Эффекты и события
    # ======================================================================
    def burst(self, wx, wy, color, n, speed=170.0):
        if not self.settings["fx"]:
            return
        for _ in range(n):
            a = random.random() * TWO_PI
            sp = speed * (0.3 + random.random() * 0.9)
            life = 0.5 + random.random() * 0.6
            self.particles.append([wx, wy, math.cos(a) * sp, math.sin(a) * sp,
                                   0.0, life, color, random.randint(3, 7)])
        if len(self.particles) > 450:
            del self.particles[:len(self.particles) - 450]

    def add_float(self, wx, wy, text, color=WHITE):
        self.floats.append([wx, wy, text, 0.0, color])

    def process_events(self):
        w = self.world
        evs, w.events = w.events, []
        cells = float(GRID_W * GRID_H)
        for ev in evs:
            kind = ev[0]
            if kind == "capture":
                _, e, gained = ev
                if gained <= 0:
                    continue
                px, py = self.ent_px(e)
                if e.is_player:
                    self.audio.play("big" if gained >= 80 else "capture")
                    self.add_float(px, py - 30, "+%.1f%%" % (100 * gained / cells),
                                   GOLD)
                if self.on_screen(e):
                    self.burst(px, py, e.c_hi, min(46, 8 + gained // 4), 190)
            elif kind == "kill":
                _, killer, victim, gained = ev
                if killer.is_player:
                    self.audio.play("kill")
                    px, py = self.ent_px(killer)
                    self.add_float(px, py - 56, "Убит: %s" % victim.name, WHITE)
                    if gained:
                        self.add_float(px, py - 30,
                                       "+%.1f%%" % (100 * gained / cells), GOLD)
            elif kind == "death":
                _, e, killer = ev
                px = e.x * CELL + CELL / 2.0
                py = e.y * CELL + CELL / 2.0
                if self.on_screen(e) or e.is_player:
                    self.burst(px, py, e.color, 38, 260)
                    self.burst(px, py, WHITE, 12, 200)
                if e.is_player:
                    self.audio.play("death")
                    self.shake = 0.45

    def update_fx(self, dt):
        for p in self.particles:
            p[0] += p[2] * dt
            p[1] += p[3] * dt
            f = max(0.0, 1.0 - 3.0 * dt)
            p[2] *= f
            p[3] *= f
            p[4] += dt
        self.particles = [p for p in self.particles if p[4] < p[5]]
        for f in self.floats:
            f[1] -= 38 * dt
            f[3] += dt
        self.floats = [f for f in self.floats if f[3] < 1.6]
        if self.shake > 0:
            self.shake = max(0.0, self.shake - dt)

    # ======================================================================
    #  Ввод
    # ======================================================================
    def handle_event(self, ev):
        p = self.world.player
        if ev.type == pygame.QUIT:
            self.running = False
            return
        focus_lost = getattr(pygame, "WINDOWFOCUSLOST", None)
        if focus_lost is not None and ev.type == focus_lost \
                and self.state == "play":
            self.pause()
            return

        if ev.type == pygame.KEYDOWN:
            k = ev.key
            if k == pygame.K_F11:
                self.toggle_fullscreen()
                return
            if self.state == "play":
                if k in (pygame.K_ESCAPE, pygame.K_p):
                    self.audio.play("click")
                    self.pause()
                elif k in (pygame.K_UP, pygame.K_w):
                    p.next_dir = (0, -1)
                elif k in (pygame.K_DOWN, pygame.K_s):
                    p.next_dir = (0, 1)
                elif k in (pygame.K_LEFT, pygame.K_a):
                    p.next_dir = (-1, 0)
                elif k in (pygame.K_RIGHT, pygame.K_d):
                    p.next_dir = (1, 0)
            else:
                self.menu_key(k)
        elif ev.type == pygame.MOUSEBUTTONDOWN and ev.button == 1:
            self.mouse_down(ev.pos)
        elif ev.type == pygame.MOUSEBUTTONUP and ev.button == 1:
            if self.drag is not None:
                self.audio.play("click")
            self.drag = None
        elif ev.type == pygame.MOUSEMOTION:
            self.mouse_move(ev.pos)

    def menu_key(self, k):
        if self.state == "dead" and self.dead_t < 0.45:
            return
        n = len(self.items)
        if k == pygame.K_ESCAPE:
            if self.state == "menu":
                self.running = False
            elif self.state == "pause":
                self.audio.play("click")
                self.state = "play"
            elif self.state == "settings":
                self.audio.play("click")
                self.close_settings()
            elif self.state == "dead":
                self.to_menu()
            return
        if k == pygame.K_p and self.state == "pause":
            self.state = "play"
            return
        if n == 0:
            return
        if k in (pygame.K_UP, pygame.K_w):
            self.focus = (self.focus - 1) % n
        elif k in (pygame.K_DOWN, pygame.K_s):
            self.focus = (self.focus + 1) % n
        elif k in (pygame.K_LEFT, pygame.K_a, pygame.K_RIGHT, pygame.K_d):
            it = self.items[self.focus]
            step = -0.05 if k in (pygame.K_LEFT, pygame.K_a) else 0.05
            if it["kind"] == "slider":
                v = clamp(round((self.settings[it["key"]] + step) * 20) / 20.0,
                          0.0, 1.0)
                self.settings[it["key"]] = v
                self.apply_audio()
                self.audio.play("click")
            elif it["kind"] == "toggle":
                self.settings[it["key"]] = not self.settings[it["key"]]
                self.audio.play("click")
        elif k in (pygame.K_RETURN, pygame.K_KP_ENTER, pygame.K_SPACE):
            if self.state == "dead" and self.dead_t < 0.45:
                return
            self.activate(self.focus)

    def pause_button_hit(self, pos):
        dx, dy = pos[0] - SCREEN_W // 2, pos[1] - 34
        return dx * dx + dy * dy <= 24 * 24

    def mouse_down(self, pos):
        if self.state == "play":
            if self.pause_button_hit(pos):
                self.audio.play("click")
                self.pause()
            return
        if self.state == "dead" and self.dead_t < 0.45:
            return
        for i, it in enumerate(self.items):
            if it["rect"].collidepoint(pos):
                self.focus = i
                if it["kind"] == "slider":
                    self.drag = i
                    self.slider_set(it, pos[0])
                else:
                    self.activate(i)
                return

    def mouse_move(self, pos):
        if self.state == "play":
            return
        if self.drag is not None:
            self.slider_set(self.items[self.drag], pos[0])
            return
        for i, it in enumerate(self.items):
            if it["rect"].collidepoint(pos):
                self.focus = i
                break

    def mouse_steer(self):
        p = self.world.player
        if self.state != "play" or not p.alive:
            return
        if not pygame.mouse.get_pressed()[0]:
            return
        mx, my = pygame.mouse.get_pos()
        if self.pause_button_hit((mx, my)):
            return
        hx, hy = self.ent_px(p)
        vx, vy = mx - (hx - self.cam_x), my - (hy - self.cam_y)
        if abs(vx) > 12 or abs(vy) > 12:
            if abs(vx) > abs(vy):
                p.next_dir = (1, 0) if vx > 0 else (-1, 0)
            else:
                p.next_dir = (0, 1) if vy > 0 else (0, -1)

    # ======================================================================
    #  Обновление
    # ======================================================================
    def update(self, dt):
        w = self.world
        p = w.player
        self.time += dt
        self.audio.update()

        world_runs = self.state in ("menu", "play", "dead") or \
            (self.state == "settings" and self.settings_from == "menu")
        if world_runs:
            self.prog = w.update(dt)
            self.process_events()
            self.update_fx(dt)
            if p.alive:
                self.last_pct = w.percent(p)
        if self.state == "dead":
            self.dead_t += dt
        if self.state == "play" and not p.alive:
            self.on_player_dead()

        tx, ty = self.camera_target()
        k = min(1.0, dt * 9)
        self.cam_x += (tx - self.cam_x) * k
        self.cam_y += (ty - self.cam_y) * k

    # ======================================================================
    #  Отрисовка: вспомогательное
    # ======================================================================
    def text(self, font, s, pos, color=WHITE, anchor="topleft", shadow=True,
             alpha=None):
        img = font.render(s, True, color)
        rect = img.get_rect(**{anchor: (int(pos[0]), int(pos[1]))})
        if shadow:
            sh = font.render(s, True, (10, 18, 30))
            if alpha is not None:
                sh.set_alpha(alpha)
            self.screen.blit(sh, (rect.x + 2, rect.y + 2))
        if alpha is not None:
            img.set_alpha(alpha)
        self.screen.blit(img, rect)
        return rect

    def panel(self, x, y, w, h, color=(12, 26, 44, 165), radius=16):
        key = (w, h, color, radius)
        surf = self.panel_cache.get(key)
        if surf is None:
            surf = pygame.Surface((w, h), pygame.SRCALPHA)
            pygame.draw.rect(surf, color, surf.get_rect(), border_radius=radius)
            self.panel_cache[key] = surf
        self.screen.blit(surf, (int(x), int(y)))

    def veil(self, alpha):
        key = ("veil", alpha)
        surf = self.panel_cache.get(key)
        if surf is None:
            surf = pygame.Surface((SCREEN_W, SCREEN_H), pygame.SRCALPHA)
            surf.fill((8, 20, 36, alpha))
            self.panel_cache[key] = surf
        self.screen.blit(surf, (0, 0))

    def name_label(self, e):
        surf = self.name_cache.get(e.name)
        if surf is None:
            img = self.f_small.render(e.name, True, WHITE)
            surf = pygame.Surface((img.get_width() + 16, img.get_height() + 4),
                                  pygame.SRCALPHA)
            pygame.draw.rect(surf, (10, 20, 34, 170), surf.get_rect(),
                             border_radius=surf.get_height() // 2)
            pygame.draw.rect(surf, e.color + (255,), surf.get_rect(), 2,
                             border_radius=surf.get_height() // 2)
            surf.blit(img, (8, 2))
            self.name_cache[e.name] = surf
        return surf

    # ======================================================================
    #  Отрисовка: мир
    # ======================================================================
    def draw_world(self):
        scr = self.screen
        w = self.world
        owner, trail, ents = w.owner, w.trail, w.ents
        shx = shy = 0
        if self.shake > 0:
            a = int(self.shake * 22)
            shx, shy = random.randint(-a, a), random.randint(-a, a)
        camx = int(self.cam_x) + shx
        camy = int(self.cam_y) + shy
        mw, mh = GRID_W * CELL, GRID_H * CELL

        scr.fill(GRASS)
        # лёгкий узор на траве за пределами поля
        step = 90
        for gx in range(-(camx % step), SCREEN_W + step, step):
            for gy in range(-(camy % step), SCREEN_H + step, step):
                pygame.draw.circle(scr, (100, 192, 112), (gx + 22, gy + 30), 7)
                pygame.draw.circle(scr, (84, 172, 98), (gx + 62, gy + 70), 5)
        pygame.draw.rect(scr, WALL, (-camx - 14, -camy - 14, mw + 28, mh + 28),
                         border_radius=24)
        pygame.draw.rect(scr, FLOOR_A, (-camx, -camy, mw, mh))

        x0 = max(0, camx // CELL)
        y0 = max(0, camy // CELL)
        x1 = min(GRID_W, (camx + SCREEN_W) // CELL + 1)
        y1 = min(GRID_H, (camy + SCREEN_H) // CELL + 1)

        # шахматный пол
        for gy in range(y0, y1):
            sy = gy * CELL - camy
            for gx in range(x0, x1):
                if (gx + gy) & 1:
                    pygame.draw.rect(scr, FLOOR_B,
                                     (gx * CELL - camx, sy, CELL, CELL))
        # территория
        for gy in range(y0, y1):
            orow = owner[gy]
            sy = gy * CELL - camy
            for gx in range(x0, x1):
                o = orow[gx]
                if o != -1:
                    pygame.draw.rect(scr, ents[o].c_land,
                                     (gx * CELL - camx, sy, CELL, CELL))
        # «бумажные» края территорий: тёмный низ, светлый верх, боковые линии
        for gy in range(y0, y1):
            orow = owner[gy]
            sy = gy * CELL - camy
            for gx in range(x0, x1):
                o = orow[gx]
                if o == -1:
                    continue
                e = ents[o]
                sx = gx * CELL - camx
                if gy + 1 >= GRID_H or owner[gy + 1][gx] != o:
                    pygame.draw.rect(scr, e.c_edge, (sx, sy + CELL - 7, CELL, 7))
                if gy == 0 or owner[gy - 1][gx] != o:
                    pygame.draw.rect(scr, e.c_hi, (sx, sy, CELL, 3))
                if gx == 0 or orow[gx - 1] != o:
                    pygame.draw.rect(scr, e.c_edge, (sx, sy, 3, CELL))
                if gx + 1 >= GRID_W or orow[gx + 1] != o:
                    pygame.draw.rect(scr, e.c_edge, (sx + CELL - 3, sy, 3, CELL))

        # следы — гладкие «трубки»
        tw = int(CELL * 0.56)
        for e in ents:
            if not e.alive or not e.trail:
                continue
            hxp, hyp = self.ent_px(e)
            pts = [(int(e.home[0] * CELL + CELL / 2 - camx),
                    int(e.home[1] * CELL + CELL / 2 - camy))]
            for (tx_, ty_) in e.trail[:-1]:
                pts.append((int(tx_ * CELL + CELL / 2 - camx),
                            int(ty_ * CELL + CELL / 2 - camy)))
            pts.append((int(hxp - camx), int(hyp - camy)))
            if len(pts) >= 2:
                pygame.draw.lines(scr, e.c_edge, False, pts, tw + 6)
                for pt in pts:
                    pygame.draw.circle(scr, e.c_edge, pt, (tw + 6) // 2)
                pygame.draw.lines(scr, e.c_trail, False, pts, tw)
                for pt in pts:
                    pygame.draw.circle(scr, e.c_trail, pt, tw // 2)

        # частицы
        for p in self.particles:
            size = p[7] * (1.0 - p[4] / p[5])
            if size >= 1:
                pygame.draw.circle(scr, p[6],
                                   (int(p[0] - camx), int(p[1] - camy)),
                                   int(size))

        # игроки
        board = [e for e in ents if e.alive and e.count > 0]
        leader = max(board, key=lambda e: e.count) if board else None
        self.leader = leader
        r = self.head_r
        for e in ents:
            if not e.alive:
                continue
            px, py = self.ent_px(e)
            fx, fy = int(px - camx), int(py - camy)
            if not (-60 < fx < SCREEN_W + 60 and -60 < fy < SCREEN_H + 60):
                continue
            bob = int(math.sin(self.time * 9 + e.id) * 1.5)
            scr.blit(self.head_shadow, (fx - r - 5, fy + int(r * 0.45)))
            pygame.draw.circle(scr, WHITE, (fx, fy + bob), r + 3)
            pygame.draw.circle(scr, e.color, (fx, fy + bob), r)
            pygame.draw.circle(scr, e.c_hi,
                               (fx - int(r * 0.3), fy + bob - int(r * 0.32)),
                               int(r * 0.38))
            dx, dy = e.dir
            qx, qy = -dy, dx
            for sgn in (-1, 1):
                ex = fx + dx * 5 + qx * 5 * sgn
                ey = fy + bob + dy * 5 + qy * 5 * sgn
                pygame.draw.circle(scr, WHITE, (int(ex), int(ey)), 5)
                pygame.draw.circle(scr, DARK,
                                   (int(ex + dx * 2), int(ey + dy * 2)), 2)
            top = fy + bob - r - 8
            if e is leader:
                cx_, cy_ = fx, top
                pts = [(cx_ - 11, cy_), (cx_ - 12, cy_ - 13), (cx_ - 5, cy_ - 7),
                       (cx_, cy_ - 15), (cx_ + 5, cy_ - 7), (cx_ + 12, cy_ - 13),
                       (cx_ + 11, cy_)]
                pygame.draw.polygon(scr, GOLD, pts)
                pygame.draw.polygon(scr, (180, 120, 20), pts, 2)
                top -= 18
            if self.settings["names"]:
                lab = self.name_label(e)
                scr.blit(lab, (fx - lab.get_width() // 2,
                               top - lab.get_height() + 2))

        # всплывающие надписи
        for f in self.floats:
            a = int(255 * min(1.0, (1.6 - f[3]) / 0.5))
            self.text(self.f_mid, f[2], (f[0] - camx, f[1] - camy), f[4],
                      anchor="center", alpha=max(0, a))

    # ======================================================================
    #  Отрисовка: HUD
    # ======================================================================
    def draw_hud(self):
        scr = self.screen
        w = self.world
        p = w.player

        # статистика
        self.panel(14, 14, 214, 100)
        self.text(self.f_big, "%.1f%%" % self.last_pct, (28, 18))
        pygame.draw.circle(scr, WHITE, (38, 86), 10)
        pygame.draw.rect(scr, WHITE, (32, 90, 12, 8), border_radius=3)
        pygame.draw.circle(scr, DARK, (34, 85), 3)
        pygame.draw.circle(scr, DARK, (42, 85), 3)
        self.text(self.f_text, "× %d" % p.kills, (58, 74))
        self.text(self.f_small, "Рекорд: %.1f%%" % self.settings["best"],
                  (118, 80), (255, 235, 150))

        # кнопка паузы
        if self.state == "play":
            cx_, cy_ = SCREEN_W // 2, 34
            pygame.draw.circle(scr, (10, 20, 34), (cx_, cy_ + 3), 24)
            pygame.draw.circle(scr, (34, 56, 86), (cx_, cy_), 24)
            pygame.draw.circle(scr, WHITE, (cx_, cy_), 24, 2)
            pygame.draw.rect(scr, WHITE, (cx_ - 8, cy_ - 9, 5, 18),
                             border_radius=2)
            pygame.draw.rect(scr, WHITE, (cx_ + 3, cy_ - 9, 5, 18),
                             border_radius=2)

        # таблица лидеров
        board = sorted([e for e in w.ents if e.count > 0],
                       key=lambda e: -e.count)
        top = board[:5]
        if p.alive and p not in top:
            top = top[:4] + [p]
        px_, py_ = SCREEN_W - 270, 14
        row_h = 38
        self.panel(px_, py_, 256, row_h * len(top) + 14)
        lead_cnt = float(board[0].count) if board else 1.0
        for i, e in enumerate(top):
            yy = py_ + 8 + i * row_h
            bw = int(236 * e.count / lead_cnt)
            if bw >= 8:
                key = ("bar", bw, e.color)
                bar = self.panel_cache.get(key)
                if bar is None:
                    bar = pygame.Surface((bw, row_h - 6), pygame.SRCALPHA)
                    pygame.draw.rect(bar, e.color + (110,), bar.get_rect(),
                                     border_radius=10)
                    self.panel_cache[key] = bar
                scr.blit(bar, (px_ + 10, yy))
            rank = board.index(e) + 1
            pygame.draw.circle(scr, e.color, (px_ + 28, yy + 16), 13)
            pygame.draw.circle(scr, WHITE, (px_ + 28, yy + 16), 13, 2)
            self.text(self.f_small, str(rank), (px_ + 28, yy + 16),
                      anchor="center", shadow=False)
            self.text(self.f_small, e.name, (px_ + 50, yy + 8))
            self.text(self.f_small, "%.1f%%" % w.percent(e),
                      (px_ + 244, yy + 8), (255, 235, 150), anchor="topright")
            if e.is_player:
                pygame.draw.rect(scr, WHITE, (px_ + 8, yy - 1, 240, row_h - 4),
                                 2, border_radius=11)

        # мини-карта
        if self.frame % 8 == 0:
            self.mini.fill((236, 248, 242))
            owner = w.owner
            for gy in range(GRID_H):
                row = owner[gy]
                for gx in range(GRID_W):
                    o = row[gx]
                    if o != -1:
                        self.mini.set_at((gx, gy), w.ents[o].color)
            self.mini_scaled = pygame.transform.scale(self.mini, (130, 130))
        mx, my = 14, SCREEN_H - 144
        self.panel(mx - 6, my - 6, 142, 142, radius=14)
        scr.blit(self.mini_scaled, (mx, my))
        vx = mx + int(self.cam_x / (GRID_W * CELL) * 130)
        vy = my + int(self.cam_y / (GRID_H * CELL) * 130)
        vw = int(SCREEN_W / (GRID_W * CELL) * 130)
        vh = int(SCREEN_H / (GRID_H * CELL) * 130)
        pygame.draw.rect(scr, WHITE, (vx, vy, vw, vh), 1)
        if p.alive:
            ppx = mx + int(p.x * 130 / GRID_W)
            ppy = my + int(p.y * 130 / GRID_H)
            pygame.draw.circle(scr, WHITE, (ppx, ppy), 4)
            pygame.draw.circle(scr, DARK, (ppx, ppy), 4, 1)

        if self.state == "play":
            self.text(self.f_small, "Esc — меню", (SCREEN_W - 14, SCREEN_H - 14),
                      (230, 240, 250), anchor="bottomright")

    # ======================================================================
    #  Отрисовка: меню
    # ======================================================================
    def draw_item(self, i, it):
        scr = self.screen
        r = it["rect"]
        active = (i == self.focus)
        if it["kind"] == "button":
            face, hov, side = BUTTON_STYLES[it["style"]]
            col = hov if active else face
            lift = 3 if active else 0
            pygame.draw.rect(scr, side, (r.x, r.y + 5, r.w, r.h - 2),
                             border_radius=16)
            pygame.draw.rect(scr, col, (r.x, r.y - lift, r.w, r.h - 2),
                             border_radius=16)
            pygame.draw.rect(scr, mix(col, WHITE, 0.35),
                             (r.x + 8, r.y - lift + 4, r.w - 16, 4),
                             border_radius=2)
            self.text(self.f_mid, it["label"],
                      (r.centerx, r.centery - 2 - lift), anchor="center")
        elif it["kind"] == "slider":
            v = self.settings[it["key"]]
            self.text(self.f_text, it["label"], (r.x + 4, r.y + 2),
                      (255, 255, 255) if active else (214, 228, 242))
            self.text(self.f_text, "%d%%" % int(round(v * 100)),
                      (r.right - 4, r.y + 2), GOLD, anchor="topright")
            tx, ty, tw = r.x + 12, r.y + 44, r.w - 24
            pygame.draw.rect(scr, (8, 16, 28), (tx, ty - 6, tw, 14),
                             border_radius=7)
            if v > 0:
                pygame.draw.rect(scr, (255, 86, 120),
                                 (tx, ty - 6, max(14, int(tw * v)), 14),
                                 border_radius=7)
            kx = int(tx + tw * v)
            pygame.draw.circle(scr, (10, 20, 34), (kx, ty + 3), 14)
            pygame.draw.circle(scr, WHITE, (kx, ty), 13)
            pygame.draw.circle(scr, (255, 86, 120), (kx, ty), 6)
            if active:
                pygame.draw.rect(scr, WHITE,
                                 (r.x - 6, r.y - 4, r.w + 12, r.h + 4), 2,
                                 border_radius=12)
        elif it["kind"] == "toggle":
            on = self.settings[it["key"]]
            self.text(self.f_text, it["label"], (r.x + 4, r.centery),
                      (255, 255, 255) if active else (214, 228, 242),
                      anchor="midleft")
            sw, sh = 64, 28
            sx, sy = r.right - sw - 4, r.centery - sh // 2
            pygame.draw.rect(scr, (80, 206, 124) if on else (88, 100, 122),
                             (sx, sy, sw, sh), border_radius=14)
            kx = sx + sw - 14 if on else sx + 14
            pygame.draw.circle(scr, WHITE, (kx, sy + sh // 2), 11)
            if active:
                pygame.draw.rect(scr, WHITE,
                                 (r.x - 6, r.y - 2, r.w + 12, r.h + 4), 2,
                                 border_radius=12)

    def draw_title_letters(self, s, cy):
        letters = [self.f_huge.render(ch, True, WHITE) for ch in s]
        total = sum(img.get_width() for img in letters)
        x = (SCREEN_W - total) // 2
        for i, ch in enumerate(s):
            if ch == " ":
                x += letters[i].get_width()
                continue
            col = PALETTE[i % len(PALETTE)]
            y = cy + int(math.sin(self.time * 2.4 + i * 0.5) * 6)
            sh = self.f_huge.render(ch, True, (10, 18, 30))
            scr = self.screen
            scr.blit(sh, (x + 3, y + 5))
            scr.blit(self.f_huge.render(ch, True, col), (x, y))
            x += letters[i].get_width()

    def draw_menu_card(self):
        c = self.card
        self.panel(c.x, c.y, c.w, c.h, (12, 26, 44, 205), 26)
        if self.title:
            self.text(self.f_big, self.title, (c.centerx, c.y + 54),
                      anchor="center")
            for j, ln in enumerate(self.lines):
                col = (255, 200, 210) if j == 0 else (220, 232, 244)
                self.text(self.f_text, ln, (c.centerx, c.y + 106 + j * 30),
                          col, anchor="center")
        for i, it in enumerate(self.items):
            self.draw_item(i, it)

    def draw_overlay(self):
        st = self.state
        if st == "menu" or (st == "settings" and self.settings_from == "menu"):
            self.veil(120)
            if st == "menu":
                self.draw_title_letters("ЗАХВАТ ТЕРРИТОРИИ", 104)
                self.text(self.f_text, "Расширяй территорию, перерезай чужие "
                          "следы и стань №1!", (SCREEN_W // 2, 214),
                          (235, 244, 252), anchor="center")
                self.draw_menu_card()
                self.text(self.f_small,
                          "Стрелки / WASD или мышь — управление   •   "
                          "Esc — пауза   •   F11 — полный экран",
                          (SCREEN_W // 2, SCREEN_H - 24), (220, 232, 244),
                          anchor="center")
            else:
                self.draw_menu_card()
        elif st in ("pause", "settings"):
            self.veil(150)
            self.draw_menu_card()
        elif st == "dead":
            a = int(clamp(self.dead_t / 0.6, 0, 1) * 150)
            if a > 0:
                self.veil(int(a // 10 * 10))
            if self.dead_t >= 0.45:
                self.draw_menu_card()

    def draw(self):
        self.draw_world()
        if self.state in ("play", "pause", "dead") or \
                (self.state == "settings" and self.settings_from == "pause"):
            self.draw_hud()
        self.draw_overlay()
        pygame.display.flip()

    # ======================================================================
    def run(self):
        while self.running:
            dt = min(self.clock.tick(60) / 1000.0, 0.05)
            self.frame += 1
            for ev in pygame.event.get():
                self.handle_event(ev)
            self.mouse_steer()
            self.update(dt)
            self.draw()
        save_settings(self.settings)
        pygame.quit()


def main():
    if pygame is None:
        print("Не установлен pygame. Установите его командой:")
        print("    python -m pip install pygame")
        try:
            input("Нажмите Enter для выхода...")
        except Exception:
            pass
        return
    App().run()
    sys.exit()


if __name__ == "__main__":
    main()
