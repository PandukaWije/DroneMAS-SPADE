"""
FloodAgent: common base for every FloodNet agent (SPADE Agent).

  send_acl()  - send a FIPA-ACL message (recorded in the run notebook)
  converse()  - initiator helper: send, then collect replies on one
                conversation-id until all arrive or the deadline passes
                (a SPADE OneShotBehaviour with a thread Template)
  directory   - register with the DF; look peers up and CACHE them, so a
                dead DF never stops the rescue
  TickLoop    - wake the agent at its own slot in every 15-minute tick
"""
import asyncio
import math
import time

from spade.agent import Agent
from spade.behaviour import CyclicBehaviour, OneShotBehaviour
from spade.template import Template

from . import acl
from . import config as C


class Clock:
    def __init__(self, tick_seconds):
        self.t0 = None
        self.tick_seconds = tick_seconds
        self.paused_at = None

    def pause(self):
        if self.t0 is not None and self.paused_at is None:
            self.paused_at = time.time()

    def resume(self):
        if self.paused_at is not None:
            self.t0 += time.time() - self.paused_at
            self.paused_at = None

    async def ready(self):
        while self.t0 is None:
            await asyncio.sleep(0.02)

    def tick_float(self):
        now = self.paused_at or time.time()
        return -1.0 if self.t0 is None else (now - self.t0) / self.tick_seconds

    def tick(self):
        return math.floor(self.tick_float())

    def at(self, tick, frac):
        return self.t0 + (tick + frac) * self.tick_seconds

    async def sleep_until(self, tick, frac):
        # re-checks often so a pause (which shifts t0) is honoured by sleeping agents
        while True:
            if self.paused_at is not None:
                await asyncio.sleep(0.05)
                continue
            d = self.at(tick, frac) - time.time()
            if d <= 0:
                return
            await asyncio.sleep(min(d, 0.1))


class Ctx:
    """What one world's agents share: its environment, clock and notebook."""

    def __init__(self, prefix, label, world, clock, rec, perturb=None):
        self.prefix, self.label, self.world, self.clock, self.rec = prefix, label, world, clock, rec
        self.perturb = perturb
        self.end_tick = world.ticks

    def full(self, short):
        return f"{self.prefix}-{short}"

    def short(self, full):
        return full.split("-", 1)[1] if "-" in full else full


class Conversation(OneShotBehaviour):
    def __init__(self, outgoing, cv, expect, timeout):
        super().__init__()
        self.outgoing, self.cv, self.expect, self.timeout = outgoing, cv, expect, timeout
        self.replies = []

    async def run(self):
        a = self.agent
        loop = asyncio.get_running_loop()
        for to, perf, proto, content in self.outgoing:
            await a.send_acl(self, to, perf, proto, content, self.cv)
        deadline = loop.time() + self.timeout
        while len(self.replies) < self.expect:
            rem = deadline - loop.time()
            if rem <= 0:
                break
            m = await self.receive(timeout=rem)
            if m is None:
                break
            s, perf, _, content, _ = acl.parse(m)
            self.replies.append((a.ctx.short(s), perf, content))


class FloodAgent(Agent):
    ROLE = "agent"
    INTERESTS: tuple = ()
    REGISTER = True

    def __init__(self, short, ctx, location=None):
        super().__init__(acl.jid(ctx.full(short)), C.PASSWORD)
        self.short = short
        self.ctx = ctx
        self.location = list(location) if location else None
        self.peers: dict[str, dict] = {}
        self.suspicion: dict[str, int] = {}
        self.leaving = False

    # ---------------------------------------------------------------- utils
    @property
    def world(self):
        return self.ctx.world

    def now(self):
        return self.ctx.clock.tick()

    def log(self, etype, tick, text=None, **data):
        self.ctx.rec.event(self.short, etype, tick, text, **data)

    async def send_acl(self, b, to, perf, proto, content, cv):
        if not self.is_alive():       # a crashed agent is mute (SPADE's stop() is cooperative)
            return
        self.ctx.rec.msg(self.short, to, perf, proto, content, content.get("tick", self.now()), cv)
        await b.send(acl.make(self.ctx.full(to), perf, proto, content, cv))

    async def converse(self, outgoing, cv, expect=None, timeout=0.15):
        c = Conversation(outgoing, cv, len(outgoing) if expect is None else expect, timeout)
        self.add_behaviour(c, Template(thread=cv))
        await c.join()
        if self.has_behaviour(c):
            self.remove_behaviour(c)
        answered = {s for s, _, _ in c.replies}
        for to, *_ in outgoing:
            if to in answered:
                self.suspicion.pop(to, None)
            elif to not in ("directory", "coordination"):
                self.suspicion[to] = self.suspicion.get(to, 0) + 2
        return c.replies

    def peers_of(self, role):
        return sorted(n for n, d in self.peers.items()
                      if d["role"] == role and n != self.short and self.suspicion.get(n, 0) < 2)

    def state(self) -> dict:
        return {}

    # ------------------------------------------------------------- lifecycle
    async def setup(self):
        if self.REGISTER:
            self.add_behaviour(self.Register())
            self.add_behaviour(TickLoop(C.SLOT_HOUSEKEEPING, self.housekeeping, period=4))
        self.add_role_behaviours()

    def add_role_behaviours(self):
        pass

    class Register(OneShotBehaviour):
        async def run(self):
            a = self.agent
            await a.converse([("directory", acl.REQUEST, acl.P_DF,
                               {"action": "register", "name": a.short, "role": a.ROLE, "location": a.location})],
                             acl.conv("df"), timeout=C.T_DF)
            await a.refresh_directory()

    async def refresh_directory(self):
        if not self.INTERESTS:
            return
        r = await self.converse([("directory", acl.REQUEST, acl.P_DF,
                                  {"action": "search", "roles": list(self.INTERESTS)})], acl.conv("dfs"), timeout=C.T_DF)
        if r and r[0][1] == acl.INFORM:
            fresh = {x["name"]: x for x in r[0][2]["results"]}
            for gone in set(self.peers) - set(fresh):
                self.suspicion.pop(gone, None)
            new = sorted(set(fresh) - set(self.peers))
            self.peers = fresh
            if new and self.now() > 0:
                self.log("discovered", self.now(), None, new=new)

    async def housekeeping(self, b, tick):
        for k in list(self.suspicion):
            self.suspicion[k] -= 1
            if self.suspicion[k] <= 0:
                del self.suspicion[k]
        await self.refresh_directory()
        await self.send_acl(b, "coordination", acl.INFORM, acl.P_HEARTBEAT,
                            {"role": self.ROLE, "tick": tick}, acl.conv("hb"))

    class Deregister(OneShotBehaviour):
        async def run(self):
            a = self.agent
            await a.converse([("directory", acl.REQUEST, acl.P_DF, {"action": "deregister", "name": a.short})],
                             acl.conv("dfd"), timeout=C.T_DF)
            # say goodbye, so the coordination centre does not later report us as silent
            await a.send_acl(self, "coordination", acl.INFORM, acl.P_HEARTBEAT,
                             {"role": a.ROLE, "tick": a.now(), "leaving": True}, acl.conv("hb"))

    async def leave(self):
        self.leaving = True
        d = self.Deregister()
        self.add_behaviour(d)
        await d.join()
        await self.stop()


class TickLoop(CyclicBehaviour):
    """Run `fn(behaviour, tick)` at fraction `frac` of every `period`-th tick."""

    def __init__(self, frac, fn, start=0, period=1):
        super().__init__()
        self.frac, self.fn, self.first_tick, self.period = frac, fn, start, period
        self.tick = None

    async def run(self):
        a = self.agent
        if self.tick is None:
            await a.ctx.clock.ready()
            t = a.ctx.clock.tick_float()
            ft = math.floor(t)
            self.tick = max(self.first_tick, ft if t - ft < self.frac else ft + 1)
            if self.period > 1:
                self.tick += (-self.tick) % self.period
        if self.tick >= a.ctx.end_tick:
            self.kill()
            return
        await a.ctx.clock.sleep_until(self.tick, self.frac)
        if a.is_alive() and not a.leaving:
            try:
                await self.fn(self, self.tick)
            except Exception as e:
                a.log("error", self.tick, None, where=getattr(self.fn, "__name__", "?"), error=repr(e))
        self.tick += self.period
