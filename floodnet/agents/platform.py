"""
Platform services: Directory Facilitator and Coordination Centre.

Directory  - FIPA "yellow pages": register / deregister / search. Assigns nothing.
Coordination centre - a "message agent": watches heartbeats and
             asks the directory to drop silent agents. It never assigns a
             rescue, a boat or a shelter. Kill it and the rescue goes on.
"""
from spade.behaviour import CyclicBehaviour
from spade.template import Template

from .. import acl
from .. import config as C
from ..base import FloodAgent, TickLoop


class DirectoryAgent(FloodAgent):
    ROLE = "directory"
    REGISTER = False

    def __init__(self, ctx):
        super().__init__("directory", ctx)
        self.registry = {}

    def add_role_behaviours(self):
        self.add_behaviour(self.Serve(), Template(metadata={"protocol": acl.P_DF}))

    class Serve(CyclicBehaviour):
        async def run(self):
            m = await self.receive(timeout=5)
            if not m:
                return
            a = self.agent
            s, perf, _, c, cv = acl.parse(m)
            s = a.ctx.short(s)
            act = c.get("action")
            if act == "register":
                a.registry[c["name"]] = {"name": c["name"], "role": c["role"], "location": c.get("location")}
                await a.send_acl(self, s, acl.AGREE, acl.P_DF, {"registered": c["name"]}, cv)
            elif act == "deregister":
                if a.registry.pop(c["name"], None):
                    why = "left" if s == c["name"] else f"reported silent by {s}"
                    a.log("df_deregister", a.now(), f"directory removed {c['name']} ({why})", who=c["name"])
                await a.send_acl(self, s, acl.AGREE, acl.P_DF, {"deregistered": c["name"]}, cv)
            elif act == "search":
                roles = set(c.get("roles", []))
                res = sorted((r for r in a.registry.values() if not roles or r["role"] in roles), key=lambda r: r["name"])
                await a.send_acl(self, s, acl.INFORM, acl.P_DF, {"results": res}, cv)


class CoordinationAgent(FloodAgent):
    ROLE = "coordination"
    REGISTER = False
    SILENT_TICKS = 9

    def __init__(self, ctx):
        super().__init__("coordination", ctx)
        self.last_seen = {}
        self.reported = set()

    def add_role_behaviours(self):
        self.add_behaviour(self.Listen(), Template(metadata={"protocol": acl.P_HEARTBEAT}))
        self.add_behaviour(self.Sink(), Template(metadata={"protocol": acl.P_DF}))
        self.add_behaviour(TickLoop(0.97, self.watch))

    class Listen(CyclicBehaviour):
        async def run(self):
            m = await self.receive(timeout=5)
            if m:
                s, _, _, c, _ = acl.parse(m)
                a = self.agent
                if c.get("leaving"):
                    a.last_seen.pop(a.ctx.short(s), None)
                else:
                    a.last_seen[a.ctx.short(s)] = c.get("tick", a.now())

    class Sink(CyclicBehaviour):
        async def run(self):
            await self.receive(timeout=5)

    async def watch(self, b, t):
        for name, seen in sorted(self.last_seen.items()):
            if t - seen > self.SILENT_TICKS and name not in self.reported:
                self.reported.add(name)
                self.log("suspect", t, f"coordination centre: {name} silent for {t - seen} ticks, asking directory to drop it",
                         who=name)
                await self.send_acl(b, "directory", acl.REQUEST, acl.P_DF, {"action": "deregister", "name": name},
                                    acl.conv("dead"))
