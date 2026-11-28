"""
The ENVIRONMENT (not an agent): terrain, rising water, hidden stranded households.

Agents sense it (a drone's camera sees a 3x3 patch; the flood extent map is
known from satellite) and act on it (a boat picks people up, a shelter takes
them in). It keeps the ground truth used for the metrics; no agent reads the
metrics.
"""
import hashlib
import math
import random

from . import config as C


def rng(seed, *keys) -> random.Random:
    h = hashlib.sha256("|".join(map(str, (seed, *keys))).encode()).hexdigest()
    return random.Random(int(h[:16], 16))


def dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


class Group:
    __slots__ = ("gid", "x", "y", "people", "injured", "state", "found_tick", "pickup_tick",
                 "shelter_tick", "boat", "shelter", "stranded_tick")

    def __init__(self, gid, x, y, people, injured):
        self.gid, self.x, self.y, self.people, self.injured = gid, x, y, people, injured
        self.state = "dry"            # dry -> stranded -> found -> assigned -> aboard -> sheltered
        self.found_tick = self.pickup_tick = self.shelter_tick = self.stranded_tick = None
        self.boat = self.shelter = None


class World:
    def __init__(self, seed: int, hours: int, rain: float, n_groups: int, perturb: str | None = None):
        self.seed = seed
        self.ticks = hours * 60 // C.TICK_MINUTES
        self.rain = rain * (1.01 if perturb == "rain" else 1.0)
        self.surge = 0.0
        self.perturb = perturb
        self.W, self.H = C.GRID_W, C.GRID_H
        self.elev = self._terrain()
        self.groups = self._groups(n_groups)
        if perturb == "group_shift" and "G07" in self.groups:
            g = self.groups["G07"]
            g.x = min(self.W - 1, g.x + 1)
        self.scan_owner = [[-1] * self.W for _ in range(self.H)]
        self.scan_tick = [[-1] * self.W for _ in range(self.H)]
        self.assign_log = []          # (tick, group, boat, community)
        self.shelter_log = []         # (tick, group, shelter, boat)
        self.risk_person_ticks = 0.0
        self.history = []             # per tick metrics

    # ------------------------------------------------------------- terrain
    def _terrain(self):
        r = rng(self.seed, "terrain")
        cw, ch = 7, 5
        coarse = [[r.random() for _ in range(cw)] for _ in range(ch)]

        def noise(x, y):
            fx, fy = x / (self.W - 1) * (cw - 1), y / (self.H - 1) * (ch - 1)
            i, j = min(int(fx), cw - 2), min(int(fy), ch - 2)
            u, v = fx - i, fy - j
            a, b = coarse[j][i], coarse[j][i + 1]
            c, d = coarse[j + 1][i], coarse[j + 1][i + 1]
            return (a * (1 - u) + b * u) * (1 - v) + (c * (1 - u) + d * u) * v

        phase = r.random() * 6.28
        elev = []
        for y in range(self.H):
            row = []
            for x in range(self.W):
                ry = self.H * 0.66 + 2.3 * math.sin(x / 4.2 + phase)
                d = abs(y - ry)
                e = 0.0 if d < 0.7 else 0.30 * d + (0.13 * (ry - y) if y < ry else 0.0)
                e += 0.9 * noise(x, y) - 0.3
                row.append(round(max(0.0, e), 3))
            elev.append(row)
        return elev

    def river(self, x, y):
        return self.elev[y][x] < 0.05

    def _groups(self, n):
        r = rng(self.seed, "groups")
        cells = [(x, y) for y in range(self.H) for x in range(self.W)
                 if 0.35 < self.elev[y][x] < 2.3 and (x, y) not in [s[1] for s in C.SHELTERS]]
        r.shuffle(cells)
        out = {}
        for i, (x, y) in enumerate(sorted(cells[:n], key=lambda c: (c[1], c[0]))):
            gid = f"G{i + 1:02d}"
            out[gid] = Group(gid, x, y, r.randint(2, 9), r.random() < 0.2)
        return out

    # --------------------------------------------------------------- water
    def level(self, tick: float) -> float:
        p = tick / self.ticks
        rise = 1 / (1 + math.exp(-(p - 0.33) * 11))
        recede = 1 - 0.3 * max(0.0, (p - 0.72) / 0.28)
        return 2.55 * (self.rain + self.surge) * rise * recede

    def flooded(self, x, y, tick) -> bool:
        return self.elev[y][x] < self.level(tick)

    def flood_mask(self, tick):
        lv = self.level(tick)
        return "".join("1" if self.elev[y][x] < lv else "0" for y in range(self.H) for x in range(self.W))

    # ------------------------------------------------------------- dynamics
    def advance(self, tick):
        """Water reaches households; risk accumulates for people still out there."""
        for g in self.groups.values():
            if g.state == "dry" and self.flooded(g.x, g.y, tick):
                g.state, g.stranded_tick = "stranded", tick
            if g.state in ("stranded", "found", "assigned"):
                self.risk_person_ticks += g.people * (2 if g.injured else 1)

    # ------------------------------------------------------- agent actuators
    def scan(self, drone_idx: int, cx: int, cy: int, tick: int):
        """A drone's camera covers a 3x3 patch; returns households it can see."""
        seen = []
        for y in range(max(0, cy - 1), min(self.H, cy + 2)):
            for x in range(max(0, cx - 1), min(self.W, cx + 2)):
                # tie in the same tick: lowest drone index keeps the cell (order-independent)
                if self.scan_tick[y][x] != tick or drone_idx < self.scan_owner[y][x]:
                    self.scan_owner[y][x] = drone_idx
                self.scan_tick[y][x] = tick
        for g in self.groups.values():
            if abs(g.x - cx) <= 1 and abs(g.y - cy) <= 1 and g.state in ("stranded", "found", "assigned"):
                if g.state == "stranded":
                    g.state, g.found_tick = "found", tick
                seen.append(g)
        return seen

    def assign(self, gid, boat, community, tick):
        g = self.groups[gid]
        if g.state in ("found", "stranded", "assigned"):
            g.state, g.boat = "assigned", boat     # never relabel people already aboard or sheltered
        self.assign_log.append((tick, gid, boat, community))

    def unassign(self, gid):
        g = self.groups[gid]
        if g.state == "assigned":
            g.state, g.boat = "found", None

    def pickup(self, gid, boat, tick) -> bool:
        g = self.groups[gid]
        if g.state in ("found", "assigned", "stranded"):
            g.state, g.pickup_tick, g.boat = "aboard", tick, boat
            return True
        return False

    def deliver(self, gids, shelter, boat, tick):
        for gid in gids:
            g = self.groups[gid]
            g.state, g.shelter_tick, g.shelter = "sheltered", tick, shelter
            self.shelter_log.append((tick, gid, shelter, boat))

    def boat_lost(self, gids, pos):
        """Engine failure: people on board are stranded again where the boat stopped."""
        for gid in gids:
            g = self.groups[gid]
            g.x, g.y = int(round(pos[0])), int(round(pos[1]))
            g.state, g.boat = "stranded", None

    # ---------------------------------------------------------------- metrics
    def metrics(self, tick):
        gs = list(self.groups.values())
        out = dict(
            tick=tick,
            stranded=sum(g.people for g in gs if g.state in ("stranded", "found", "assigned")),
            unseen=sum(g.people for g in gs if g.state == "stranded"),
            found=sum(g.people for g in gs if g.found_tick is not None),
            aboard=sum(g.people for g in gs if g.state == "aboard"),
            sheltered=sum(g.people for g in gs if g.state == "sheltered"),
            risk_hours=round(self.risk_person_ticks * C.TICK_MINUTES / 60, 1),
        )
        waits = [g.shelter_tick - g.found_tick for g in gs if g.shelter_tick is not None and g.found_tick is not None]
        out["mean_wait_h"] = round(sum(waits) / len(waits) * C.TICK_MINUTES / 60, 2) if waits else 0
        return out

    def static(self):
        return dict(w=self.W, h=self.H, elev=[v for row in self.elev for v in row], ticks=self.ticks,
                    tick_minutes=C.TICK_MINUTES, zones=C.ZONES, base=C.DRONE_BASE)

    def groups_view(self):
        return [[g.gid, g.x, g.y, g.people, int(g.injured), g.state, g.boat or "", g.shelter or ""]
                for g in self.groups.values()]
