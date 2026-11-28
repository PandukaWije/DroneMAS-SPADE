"""
Drone agent  (utility-based, learning a belief map)

Beliefs   : where it is, its battery, which cells it and its PEERS scanned and
            when, where each peer is heading (from their informs)
Goal      : find stranded households fast without wasting battery on cells a
            peer has just covered
Each tick : (before the water arrives drones pre-patrol the flood-prone area)
            0. right of way: wait until every lower-numbered drone has announced
               its move for this tick (short timeout if one is silent)
            1. read peers' search-coordination informs (earlier ticks, plus this
               tick's from the drones ahead of it)
            2. pick the cell with the best utility
                 staleness - distance - (penalty if a lower-numbered peer is heading near it)
               ("give way to lower numbers" is a social convention, like a
               right-of-way rule; it breaks the symmetry between identical drones,
               and because they decide in turn no two drones pick the same cell)
            3. fly up to 6 cells, scan a 3x3 patch, tell peers what it scanned
            4. report each new household to the community of that zone
               (request/agree; if that community is silent, try the next one)

No one assigns search areas. Drone "territories" EMERGE from the penalty for
going where a peer is heading.
"""
import asyncio
import math

from spade.behaviour import CyclicBehaviour
from spade.template import Template

from .. import acl
from .. import config as C
from ..base import FloodAgent, TickLoop
from ..world import dist, rng


class DroneAgent(FloodAgent):
    ROLE = "drone"
    INTERESTS = ("drone", "community")

    def __init__(self, short, idx, ctx, launch_delay_min=0):
        super().__init__(short, ctx, C.DRONE_BASE)
        # A launch delay in minutes: sit out the whole ticks it covers, then fly only the
        # remaining part of the first tick (20 min late = skip tick 0, fly 10 of 15 min in tick 1).
        start_tick, late_in_tick = divmod(launch_delay_min, C.TICK_MINUTES)
        self.first_leg = 1 - late_in_tick / C.TICK_MINUTES
        self.idx = idx
        self.pos = list(C.DRONE_BASE)
        self.battery = C.DRONE_BATTERY
        self.charging = 0
        self.known = {}          # (x, y) -> tick last scanned (by anyone I heard from)
        self.inbox = []          # (tick, sender, content)
        self.peer_target = {}
        self.target = None
        self.mode = "waiting" if start_tick else "searching"
        # gid -> (tick the household was found, community that agreed to handle it).
        # A household is reported again if it is found afresh (its boat sank) or if
        # the community that took the report has gone silent.
        self.reported = {}
        self.start_tick = start_tick
        # each pilot's fixed habits: a small seeded preference per cell (breaks ties between
        # identical drones; does NOT assign areas - territories still come from negotiation)
        r = rng(ctx.world.seed, "habit", short)
        self.habit = [[r.random() * 5 for _ in range(ctx.world.W)] for _ in range(ctx.world.H)]

    def add_role_behaviours(self):
        self.add_behaviour(self.Listen(), Template(metadata={"protocol": acl.P_DRONES}))
        self.add_behaviour(TickLoop(C.SLOT_DRONES, self.fly, start=self.start_tick))

    def state(self):
        return dict(x=self.pos[0], y=self.pos[1], battery=self.battery, mode=self.mode,
                    target=self.target, idx=self.idx)

    class Listen(CyclicBehaviour):
        async def run(self):
            m = await self.receive(timeout=5)
            if m:
                s, _, _, c, _ = acl.parse(m)
                self.agent.inbox.append((c.get("tick", 0), self.agent.ctx.short(s), c))

    # ------------------------------------------------------------ decide
    def choose(self, t):
        w = self.world
        best, best_key = None, None
        # social convention (right of way): give way only to LOWER-numbered peers.
        # Without it, identical drones with identical information make identical
        # choices and move as one flock (symmetric deadlock).
        peers = [p for n, p in self.peer_target.items() if p and n < self.short]
        for y in range(w.H):
            for x in range(w.W):
                wet = w.flooded(x, y, t)
                if w.elev[y][x] < 0.3 or (not wet and w.elev[y][x] > 2.4):
                    continue          # river channel, or high ground that will not flood
                last = self.known.get((x, y))
                stale = 30 if last is None else min(24, t - last)
                if stale < 3:
                    continue
                u = stale - 1.1 * dist(self.pos, (x, y)) + self.habit[y][x] + (8 if wet else 0)
                for p in peers:
                    if dist(p, (x, y)) <= 4:
                        u -= 25
                if self.target and (x, y) == tuple(self.target):
                    u += 4
                key = (round(u, 6), -y, -x)
                if best_key is None or key > best_key:
                    best, best_key = [x, y], key
        return best

    def step_towards(self, target, reach=C.DRONE_SPEED):
        d = dist(self.pos, target)
        if d <= reach:
            self.pos = list(target)
        else:
            k = reach / d
            self.pos = [int(round(self.pos[0] + (target[0] - self.pos[0]) * k)),
                        int(round(self.pos[1] + (target[1] - self.pos[1]) * k))]

    # ------------------------------------------------------------ act
    async def fly(self, b, t):
        # 0. right of way: lower-numbered drones decide first. Wait until each of them has
        #    announced its move for this tick (or stays silent past a short timeout), so
        #    "give way to lower numbers" uses where they are heading NOW, not a tick ago.
        #    Waiting for messages, not for a time, keeps every run reproducible.
        ahead = [p for p in self.peers_of("drone") if p < self.short] if C.DRONE_RIGHT_OF_WAY else []
        loop = asyncio.get_running_loop()
        deadline = loop.time() + C.T_DRONE_WAIT
        while ahead and loop.time() < deadline:
            heard = {s for mt, s, _ in self.inbox if mt == t}
            if all(p in heard for p in ahead):
                break
            await asyncio.sleep(0.002)

        # 1. learn from peers: news from earlier ticks, plus this tick's news from drones ahead of me
        mine = lambda m: m[0] < t or (C.DRONE_RIGHT_OF_WAY and m[0] == t and m[1] < self.short)
        news = sorted((m for m in self.inbox if mine(m)), key=lambda m: (m[0], m[1]))
        self.inbox = [m for m in self.inbox if not mine(m)]
        for mt, s, c in news:
            for x, y in c.get("scanned", []):
                self.known[(x, y)] = max(self.known.get((x, y), -1), mt)
            self.peer_target[s] = tuple(c["target"]) if c.get("target") else None
        for gone in [p for p in self.peer_target if p not in self.peers]:
            self.peer_target.pop(gone)

        # 2. battery
        base = C.DRONE_BASE
        if self.charging:
            self.charging -= 1
            self.mode = "charging"
            if self.charging == 0:
                self.battery = C.DRONE_BATTERY
                self.mode = "searching"
            await self.tell_peers(b, t, [])
            return
        if self.battery <= math.ceil(dist(self.pos, base) / C.DRONE_SPEED) + 1:
            self.target, self.mode = list(base), "returning"
        else:
            self.target = self.choose(t) or list(base)
            self.mode = "searching"

        # 3. fly and scan (a late launch only has part of its first tick to fly)
        self.step_towards(self.target, C.DRONE_SPEED * self.first_leg)
        self.first_leg = 1.0
        self.battery -= 1
        if self.mode == "returning" and self.pos == list(base):
            self.charging = C.DRONE_RECHARGE
        seen = self.world.scan(self.idx, self.pos[0], self.pos[1], t)
        scanned = [[x, y] for y in range(self.pos[1] - 1, self.pos[1] + 2)
                   for x in range(self.pos[0] - 1, self.pos[0] + 2) if 0 <= x < self.world.W and 0 <= y < self.world.H]
        for x, y in scanned:
            self.known[(x, y)] = t
        await self.tell_peers(b, t, scanned)

        # 4. report households
        live = set(self.peers_of("community"))
        for g in sorted(seen, key=lambda g: g.gid):
            prev = self.reported.get(g.gid)
            if prev is None or prev[0] != g.found_tick or prev[1] not in live:
                await self.report(b, g, t)

    async def tell_peers(self, b, t, scanned):
        for p in self.peers_of("drone"):
            await self.send_acl(b, p, acl.INFORM, acl.P_DRONES,
                                {"tick": t, "pos": self.pos, "target": self.target, "scanned": scanned}, acl.conv("d"))

    async def report(self, b, g, t):
        zones = sorted(C.ZONES, key=lambda z: (0 if z[1] <= g.x < z[2] else abs((z[1] + z[2]) / 2 - g.x), z[0]))
        known = set(self.peers_of("community"))
        for name, *_ in zones:
            if name not in known:
                continue
            r = await self.converse([(name, acl.REQUEST, acl.P_SIGHTING,
                                      {"tick": t, "group": g.gid, "cell": [g.x, g.y], "people": g.people,
                                       "injured": g.injured})], acl.conv("s"), timeout=C.T_SIGHTING)
            if r and r[0][1] == acl.AGREE:
                self.reported[g.gid] = (g.found_tick, name)
                if name != zones[0][0]:
                    self.ctx.rec.count("failover")
                    self.log("failover", t, f"{self.short}: {zones[0][0]} unreachable, reported {g.gid} to {name} instead")
                return
