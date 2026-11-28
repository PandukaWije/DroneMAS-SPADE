"""
Shelter agent  (utility-based) - a temple, a school, a community hall

Responder in shelter-negotiation:
    cfp{people, from}  -> propose{cost = travel time + crowding penalty}
                          or refuse{free} if it cannot take everyone
    accept-proposal    -> inform{reserved} (re-checks space) | failure
    request{overflow}  -> agree if it stays within 115% of capacity, else refuse
                          (it relaxes its own constraint when nobody else can help)
The crowding penalty grows with the square of occupancy, so nearly-full
shelters price themselves out. Even load across shelters EMERGES; there is
no allocator.
"""
from spade.behaviour import CyclicBehaviour
from spade.template import Template

from .. import acl
from .. import config as C
from ..base import FloodAgent
from ..world import dist

OVERFLOW = 1.15
HOLD_TICKS = 12          # a reservation lapses if the boat has not arrived within 3 hours


class ShelterAgent(FloodAgent):
    ROLE = "shelter"

    def __init__(self, short, ctx, location, capacity):
        super().__init__(short, ctx, location)
        self.capacity = capacity
        self.occupied = 0
        self.holds = {}          # boat -> [people, tick reserved]
        self.closed = False

    @property
    def reserved(self):
        return sum(n for n, _ in self.holds.values())

    def hold(self, boat, n, tick):
        h = self.holds.setdefault(boat, [0, tick])
        h[0] += n
        h[1] = tick

    async def housekeeping(self, b, tick):
        for boat, (n, t0) in sorted(self.holds.items()):
            if tick - t0 > HOLD_TICKS:
                del self.holds[boat]
                self.log("released", tick, f"{self.short}: {boat} never arrived with {n} people, releasing the beds",
                         boat=boat)
        await super().housekeeping(b, tick)

    def add_role_behaviours(self):
        self.add_behaviour(self.Negotiate(), Template(metadata={"protocol": acl.P_SHELTER}))
        self.add_behaviour(self.Arrivals(), Template(metadata={"protocol": acl.P_STATUS}))

    def free(self):
        return self.capacity - self.occupied - self.reserved

    def cost(self, cell, people):
        load = (self.occupied + self.reserved + people) / self.capacity
        return round(dist(cell, self.location) / C.BOAT_SPEED + 6 * load * load, 4)

    def state(self):
        return dict(capacity=self.capacity, occupied=self.occupied, reserved=self.reserved, closed=self.closed)

    class Negotiate(CyclicBehaviour):
        async def run(self):
            m = await self.receive(timeout=5)
            if not m:
                return
            a = self.agent
            s, perf, proto, c, cv = acl.parse(m)
            s = a.ctx.short(s)
            n = c.get("people", 0)
            if perf == acl.CFP:
                if a.closed or a.free() < n:
                    await a.send_acl(self, s, acl.REFUSE, proto, {"tick": c["tick"], "free": max(0, a.free()),
                                                                  "reason": "closed" if a.closed else "full"}, cv)
                else:
                    await a.send_acl(self, s, acl.PROPOSE, proto,
                                     {"tick": c["tick"], "cost": a.cost(c["cell"], n), "free": a.free()}, cv)
            elif perf == acl.ACCEPT:
                if a.closed or a.free() < n:
                    await a.send_acl(self, s, acl.FAILURE, proto, {"tick": c["tick"]}, cv)
                else:
                    a.hold(s, n, c["tick"])
                    await a.send_acl(self, s, acl.INFORM, proto, {"tick": c["tick"], "status": "reserved"}, cv)
            elif perf == acl.REQUEST and c.get("action") == "overflow":
                if not a.closed and a.occupied + a.reserved + n <= OVERFLOW * a.capacity:
                    a.hold(s, n, c["tick"])
                    await a.send_acl(self, s, acl.AGREE, proto, {"tick": c["tick"]}, cv)
                else:
                    await a.send_acl(self, s, acl.REFUSE, proto, {"tick": c["tick"], "reason": "closed" if a.closed else "full",
                                                                  "free": max(0, a.free())}, cv)

    class Arrivals(CyclicBehaviour):
        async def run(self):
            m = await self.receive(timeout=5)
            if m:
                s, _, _, c, _ = acl.parse(m)
                a = self.agent
                a.holds.pop(a.ctx.short(s), None)
                a.occupied += c.get("people", 0)
