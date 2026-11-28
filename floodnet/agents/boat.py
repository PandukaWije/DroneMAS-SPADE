"""
Rescue boat agent  (utility-based)

Contract Net PARTICIPANT for rescues (community -> boats):
    cfp             -> propose{eta} computed from its own plan, or refuse{busy}
    accept-proposal -> inform{committed} or failure (queue filled meanwhile)
Shelter NEGOTIATION as initiator (boat -> shelters), after each pickup:
    round 1: cfp{people, from} -> shelters propose{cost} (distance + crowding) or refuse{full}
             accept the cheapest, reject the rest
    round 2 (all refused): request{overflow} -> a shelter may relax its capacity
             limit by up to 15% (constraint relaxation) -> agree | refuse
    no shelter at all: hold position with people aboard and retry next tick

Its position after each trip shapes every future bid (path dependence), which
is what lets a tiny early change snowball - the butterfly effect.
"""
import math

from spade.behaviour import CyclicBehaviour
from spade.template import Template

from .. import acl
from .. import config as C
from ..base import FloodAgent, TickLoop
from ..world import dist


class BoatAgent(FloodAgent):
    ROLE = "boat"
    INTERESTS = ("shelter",)

    def __init__(self, short, slot, ctx, launch, speed_factor=1.0, volunteer=False):
        super().__init__(short, ctx, launch)
        self.slot = slot
        self.pos = list(launch)
        self.speed = C.BOAT_SPEED * speed_factor
        self.leg = None           # {frm, to, start, end, purpose, job/shelter}
        self.queue = []
        self.onboard = []         # jobs aboard
        self.rescued_people = 0
        self.trips = 0
        self.volunteer = volunteer
        self.holding = False

    def add_role_behaviours(self):
        self.add_behaviour(self.Bids(), Template(metadata={"protocol": acl.P_RESCUE}))
        self.add_behaviour(TickLoop(C.SLOT_BOATS[self.slot % len(C.SLOT_BOATS)], self.act))

    # ------------------------------------------------------------- planning
    def ticks_for(self, a, b):
        return max(1, math.ceil(dist(a, b) / self.speed))

    def pos_at(self, tf):
        if not self.leg:
            return list(self.pos)
        L = self.leg
        f = max(0.0, min(1.0, (tf - L["start"]) / max(1e-9, L["end"] - L["start"])))
        return [L["frm"][0] + (L["to"][0] - L["frm"][0]) * f, L["frm"][1] + (L["to"][1] - L["frm"][1]) * f]

    def shelters(self):
        return [(n, self.peers[n]["location"]) for n in self.peers_of("shelter") if self.peers[n].get("location")]

    def nearest_shelter_cost(self, pos):
        sh = self.shelters()
        if not sh:
            return 0, pos
        n, loc = min(sh, key=lambda s: (dist(pos, s[1]), s[0]))
        return self.ticks_for(pos, loc), loc

    def eta(self, cell, t):
        """When could I be at `cell`? Follows my own plan: current leg, unload, queue."""
        tf, pos = t, list(self.pos)
        if self.leg:
            tf, pos = max(t, self.leg["end"]), self.leg["to"]
            if self.leg["purpose"] == "pickup":
                d, pos = self.nearest_shelter_cost(pos)
                tf += d
        elif self.onboard:
            d, pos = self.nearest_shelter_cost(pos)
            tf += d
        for job in self.queue:
            tf += self.ticks_for(pos, job["cell"])
            pos = job["cell"]
            d, pos = self.nearest_shelter_cost(pos)
            tf += d
        return tf - t + self.ticks_for(pos, cell)

    def state(self):
        return dict(queue=len(self.queue), onboard=sum(j["people"] for j in self.onboard),
                    rescued=self.rescued_people, leg=self.leg and self.leg["purpose"], holding=self.holding,
                    volunteer=self.volunteer)

    # ---------------------------------------------------- Contract Net role
    class Bids(CyclicBehaviour):
        async def run(self):
            m = await self.receive(timeout=5)
            if not m:
                return
            a = self.agent
            s, perf, proto, c, cv = acl.parse(m)
            s = a.ctx.short(s)
            if perf == acl.CFP:
                if len(a.queue) >= C.BOAT_QUEUE or c["people"] > C.BOAT_SEATS:
                    await a.send_acl(self, s, acl.REFUSE, proto, {"tick": c["tick"], "reason": "busy"}, cv)
                else:
                    await a.send_acl(self, s, acl.PROPOSE, proto,
                                     {"tick": c["tick"], "eta": a.eta(c["cell"], c["tick"]), "seats": C.BOAT_SEATS}, cv)
            elif perf == acl.ACCEPT:
                if len(a.queue) >= C.BOAT_QUEUE:
                    await a.send_acl(self, s, acl.FAILURE, proto, {"tick": c["tick"], "reason": "queue full"}, cv)
                    return
                a.queue.append(dict(group=c["group"], cell=c["cell"], people=c["people"], community=c["community"]))
                await a.send_acl(self, s, acl.INFORM, proto, {"tick": c["tick"], "status": "committed"}, cv)

    # ------------------------------------------------------------- acting
    def start_leg(self, to, t, purpose, **extra):
        self.leg = dict(frm=list(self.pos), to=list(to), start=t, end=t + self.ticks_for(self.pos, to),
                        purpose=purpose, **extra)

    async def act(self, b, t):
        if self.leg and t >= self.leg["end"]:
            await self.arrive(b, t)
        if not self.leg:
            if self.onboard:
                await self.find_shelter(b, t)
            elif self.queue:
                job = self.queue.pop(0)
                self.start_leg(job["cell"], t, "pickup", job=job)

    async def arrive(self, b, t):
        L, self.leg = self.leg, None
        self.pos = list(L["to"])
        if L["purpose"] == "pickup":
            job = L["job"]
            if self.world.pickup(job["group"], self.short, t):
                self.onboard.append(job)
                await self.send_acl(b, job["community"], acl.INFORM, acl.P_STATUS,
                                    {"tick": t, "group": job["group"], "status": "picked_up"}, acl.conv("st"))
            else:
                # another boat got there first (possible after a crash re-tender): close the job
                await self.send_acl(b, job["community"], acl.INFORM, acl.P_STATUS,
                                    {"tick": t, "group": job["group"], "status": "not_there"}, acl.conv("st"))
        else:
            gids = [j["group"] for j in self.onboard]
            people = sum(j["people"] for j in self.onboard)
            self.world.deliver(gids, L["shelter"], self.short, t)
            await self.send_acl(b, L["shelter"], acl.INFORM, acl.P_STATUS,
                                {"tick": t, "status": "delivered", "people": people}, acl.conv("st"))
            for j in self.onboard:
                await self.send_acl(b, j["community"], acl.INFORM, acl.P_STATUS,
                                    {"tick": t, "group": j["group"], "status": "delivered"}, acl.conv("st"))
            self.rescued_people += people
            self.trips += 1
            self.onboard = []

    async def find_shelter(self, b, t):
        people = sum(j["people"] for j in self.onboard)
        names = [n for n, _ in self.shelters()]
        if not names:
            return
        cv = acl.conv("shelter")
        ask = {"tick": t, "people": people, "cell": [round(self.pos[0]), round(self.pos[1])]}
        replies = await self.converse([(n, acl.CFP, acl.P_SHELTER, ask) for n in names], cv, timeout=C.T_CNP)
        offers = sorted((c["cost"], s) for s, perf, c in replies if perf == acl.PROPOSE)
        refused = [s for s, perf, _ in replies if perf == acl.REFUSE]
        chosen = None
        for cost, s in offers:
            ans = await self.converse([(s, acl.ACCEPT, acl.P_SHELTER, ask)], cv, timeout=C.T_ACK)
            if ans and ans[0][1] == acl.INFORM:
                chosen = s
                break
        for _, s in offers:
            if s != chosen:
                await self.send_acl(b, s, acl.REJECT, acl.P_SHELTER, {"tick": t}, cv)
        if refused and chosen:
            self.ctx.rec.count("shelter_refusals", len(refused))
        if not chosen:
            # round 2: ask shelters (nearest first) to relax their capacity limit
            for s in sorted(names, key=lambda n: (dist(self.pos, self.peers[n]["location"]), n)):
                ans = await self.converse([(s, acl.REQUEST, acl.P_SHELTER, dict(ask, action="overflow"))], cv,
                                          timeout=C.T_ACK)
                if ans and ans[0][1] == acl.AGREE:
                    chosen = s
                    self.ctx.rec.count("overflow_agreed")
                    self.log("overflow", t, f"{self.short}: all shelters full; {s} agreed to take {people} people "
                                            f"over capacity", shelter=s)
                    break
        if not chosen:
            if not self.holding:
                self.log("hold", t, f"{self.short}: no shelter can take {people} people, holding position")
            self.holding = True
            return
        self.holding = False
        self.ctx.rec.count("placements")
        if offers or refused:
            parts = [f"{n} {c:.1f}" for c, n in offers] + [f"{n} full" for n in refused]
            self.log("shelter_choice", t, f"{self.short} asked shelters for {people} beds: {', '.join(parts)} → chose {chosen}",
                     shelter=chosen)
        self.start_leg(self.peers[chosen]["location"], t, "shelter", shelter=chosen)
