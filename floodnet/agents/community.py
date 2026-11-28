"""
Community agent  (light BDI) - one per zone (Kelaniya, Kolonnawa, Biyagama)

Beliefs   : households reported in its zone (from drone sighting requests),
            which boat promised to fetch whom and by when
Desire    : get every reported household to safety, most urgent first
Intention : each tick, re-rank open requests by urgency
               priority = (3 if injured else 1) x people x (1 + hours waiting)
            and run a Contract Net for the top three:
               cfp -> boats propose an ETA (or refuse: busy)
               accept-proposal to the fastest -> inform(committed) | failure
               reject-proposal to the others
Resilience: if a boat misses its promised pickup time or stops answering
            calls for proposals, the request is re-opened and re-tendered to
            the other boats; if a drone spots people it believed were aboard a
            boat, that boat is presumed lost and they are re-tendered too
            (no one tells it to).
"""
from spade.behaviour import CyclicBehaviour
from spade.template import Template

from .. import acl
from .. import config as C
from ..base import FloodAgent, TickLoop

TENDERS_PER_TICK = 3


class CommunityAgent(FloodAgent):
    ROLE = "community"
    INTERESTS = ("boat", "community")

    def __init__(self, short, slot, ctx, xrange):
        super().__init__(short, ctx, [(xrange[0] + xrange[1]) // 2, 0])
        self.slot = slot
        self.xrange = xrange
        self.buffer = []
        self.requests = {}

    def add_role_behaviours(self):
        self.add_behaviour(self.Sightings(), Template(metadata={"protocol": acl.P_SIGHTING}))
        self.add_behaviour(self.Status(), Template(metadata={"protocol": acl.P_STATUS}))
        self.add_behaviour(TickLoop(C.SLOT_COMMUNITY[self.slot % len(C.SLOT_COMMUNITY)], self.coordinate))

    def state(self):
        st = [r["status"] for r in self.requests.values()]
        return dict(open=st.count("open"), assigned=st.count("assigned"), aboard=st.count("aboard"),
                    done=st.count("done"))

    class Sightings(CyclicBehaviour):
        async def run(self):
            m = await self.receive(timeout=5)
            if not m:
                return
            a = self.agent
            s, perf, _, c, cv = acl.parse(m)
            a.buffer.append(c)
            await a.send_acl(self, a.ctx.short(s), acl.AGREE, acl.P_SIGHTING,
                             {"tick": c.get("tick"), "group": c["group"]}, cv)

    class Status(CyclicBehaviour):
        async def run(self):
            m = await self.receive(timeout=5)
            if not m:
                return
            _, _, _, c, _ = acl.parse(m)
            r = self.agent.requests.get(c.get("group"))
            if r:
                if c["status"] == "picked_up":
                    r["picked"] = c["tick"]
                # "not_there": the boat arrived but someone else had already taken them
                r["status"] = {"picked_up": "aboard", "delivered": "done", "not_there": "done"}.get(c["status"], r["status"])

    async def coordinate(self, b, t):
        # absorb sightings from earlier ticks (sorted: arrival order never matters)
        new = sorted((c for c in self.buffer if c["tick"] < t), key=lambda c: (c["tick"], c["group"]))
        self.buffer = [c for c in self.buffer if c["tick"] >= t]
        for c in new:
            r = self.requests.get(c["group"])
            if r is None:
                self.requests[c["group"]] = dict(cell=c["cell"], people=c["people"], injured=c["injured"],
                                                 found=c["tick"], status="open", boat=None, expect=None)
                self.ctx.rec.count("sightings")
            elif r["status"] == "open":
                r["cell"] = c["cell"]
            elif r["status"] == "aboard" and c["tick"] > r.get("picked", c["tick"]):
                # a drone saw them in the water AFTER the boat said it picked them up: that boat never made it
                self.ctx.rec.count("retenders")
                self.log("retender", t, f"{self.short}: {c['group']} spotted in the water again ({r['boat']} lost), "
                                        f"re-tendering to other boats", group=c["group"], boat=r["boat"])
                self.suspicion[r["boat"]] = 3
                r.update(status="open", cell=c["cell"], boat=None, expect=None)

        # watchdog: promised pickups that did not happen, or a boat that stopped answering
        live = set(self.peers_of("boat"))
        for gid, r in sorted(self.requests.items()):
            if r["status"] == "assigned" and (t > r["expect"] or r["boat"] not in live):
                why = "overdue" if t > r["expect"] else "not answering"
                self.world.unassign(gid)
                self.suspicion[r["boat"]] = 3
                self.ctx.rec.count("retenders")
                self.log("retender", t, f"{self.short}: {r['boat']} {why} for {gid}, re-tendering to other boats",
                         group=gid, boat=r["boat"])
                r.update(status="open", boat=None, expect=None)

        opens = sorted(((-(3 if r["injured"] else 1) * r["people"] * (1 + (t - r["found"]) / 4), gid)
                        for gid, r in self.requests.items() if r["status"] == "open"))
        for _, gid in opens[:TENDERS_PER_TICK]:
            await self.tender(b, gid, self.requests[gid], t)

    async def tender(self, b, gid, r, t):
        boats = self.peers_of("boat")
        if not boats:
            return
        cv = acl.conv(f"rescue-{gid}")
        job = {"tick": t, "group": gid, "cell": r["cell"], "people": r["people"], "injured": r["injured"],
               "community": self.short}
        replies = await self.converse([(bt, acl.CFP, acl.P_RESCUE, job) for bt in boats], cv, timeout=C.T_CNP)
        bids = sorted((c["eta"], s) for s, perf, c in replies if perf == acl.PROPOSE)
        self.ctx.rec.count("tenders")
        if not bids:
            return
        winner = None
        for eta, s in bids:
            ans = await self.converse([(s, acl.ACCEPT, acl.P_RESCUE, job)], cv, timeout=C.T_ACK)
            if ans and ans[0][1] == acl.INFORM:
                winner = (s, eta)
                break
            self.ctx.rec.count("bid_failed")
        for _, s in bids:
            if not winner or s != winner[0]:
                await self.send_acl(b, s, acl.REJECT, acl.P_RESCUE, {"tick": t, "group": gid}, cv)
        if winner:
            s, eta = winner
            r.update(status="assigned", boat=s, expect=t + eta + 8)
            self.world.assign(gid, s, self.short, t)
            self.ctx.rec.count("contracts")
            others = ", ".join(f"{n} {e * C.TICK_MINUTES}m" for e, n in bids if n != s) or "no rival bids"
            self.log("contract", t, f"{self.short}: {gid} ({r['people']} people{', injured' if r['injured'] else ''}) "
                                    f"→ {s}, ETA {eta * C.TICK_MINUTES} min (vs {others})", group=gid, boat=s, eta=eta)
