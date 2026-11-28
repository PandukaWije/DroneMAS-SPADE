"""
The lab: builds one or more independent worlds, starts their agents, applies
the experimenter's shocks, and streams what it OBSERVES to the UI.

Modes
  explore   - one world; you inject shocks live (crash agents, add boats, ...)
  butterfly - three worlds in parallel from the same seed:
                reference  - untouched
                control    - untouched, must stay identical to reference
                             (proves runs are reproducible)
                perturbed  - one tiny nudge
              The UI shows reference vs perturbed side by side.

The lab never sends a message to an agent; its controls act on the
environment or on an agent's existence, like pulling a plug.
"""
import asyncio
import json
import math
import os
import time
from collections import Counter

from . import acl
from . import config as C
from .agents.boat import BoatAgent
from .agents.community import CommunityAgent
from .agents.drone import DroneAgent
from .agents.platform import CoordinationAgent, DirectoryAgent
from .agents.shelter import ShelterAgent
from .base import Clock, Ctx
from .world import World

LAUNCH_BY_ZONE = {"kelaniya": (5, 5), "kolonnawa": (15, 5), "biyagama": (25, 5)}
SHELTER_FLOOD_TICKS = 16        # a flooded shelter drains and reopens after 4 hours


class WorldRun:
    def __init__(self, label, prefix, params, perturb, clock, outdir):
        self.label = label
        self.perturb = perturb
        self.world = World(params["seed"], params["hours"], params["rain"], params["groups"], perturb)
        self.rec = acl.Recorder(os.path.join(outdir, f"trace_{label}.jsonl"), label)
        self.ctx = Ctx(prefix, label, self.world, clock, self.rec, perturb)
        self.params = params
        self.agents = {}
        self.counts = Counter()
        self.reopen = {}             # shelter -> tick its floodwater has drained

    async def add(self, agent):
        await agent.start(auto_register=True)
        self.agents[agent.short] = agent
        return agent

    async def start(self):
        p, ctx = self.params, self.ctx
        await self.add(DirectoryAgent(ctx))
        await self.add(CoordinationAgent(ctx))
        for name, loc, cap in C.SHELTERS:
            await self.add(ShelterAgent(name, ctx, loc, cap))
        for i, (name, x0, x1) in enumerate(C.ZONES):
            await self.add(CommunityAgent(name, i, ctx, (x0, x1)))
        for i in range(p["boats"]):
            short = f"boat_{i + 1}"
            slow = 0.98 if (self.perturb == "boat_slow" and short == "boat_3") else 1.0
            await self.add(BoatAgent(short, i, ctx, C.BOAT_LAUNCH[i % len(C.BOAT_LAUNCH)], speed_factor=slow))
        for i in range(p["drones"]):
            short = f"drone_{i + 1}"
            late = C.DRONE_LATE_MINUTES if (self.perturb == "drone_late" and short == "drone_2") else 0
            await self.add(DroneAgent(short, i, ctx, launch_delay_min=late))

    async def stop(self):
        for a in list(self.agents.values()):
            if a.is_alive():
                try:
                    await a.stop()
                except Exception:
                    pass
        self.rec.close()

    # ------------------------------------------------------------ observe
    def snapshot(self, tick, frac=0.985):
        w = self.world
        owner = [w.scan_owner[y][x] if w.scan_tick[y][x] >= 0 and tick - w.scan_tick[y][x] <= 16 else -1
                 for y in range(w.H) for x in range(w.W)]
        drones, boats, shelters, comms, platform = [], [], [], [], []
        for n, a in sorted(self.agents.items()):
            alive = a.is_alive()
            if isinstance(a, DroneAgent):
                s = a.state()
                drones.append(dict(name=n, alive=alive, **s))
            elif isinstance(a, BoatAgent):
                pos = a.pos_at(tick + frac)
                tgt = a.leg["to"] if a.leg else None
                boats.append(dict(name=n, alive=alive, x=round(pos[0], 2), y=round(pos[1], 2), target=tgt, **a.state()))
            elif isinstance(a, ShelterAgent):
                shelters.append(dict(name=n, alive=alive, x=a.location[0], y=a.location[1], **a.state()))
            elif isinstance(a, CommunityAgent):
                comms.append(dict(name=n, alive=alive, **a.state()))
            else:
                platform.append(dict(name=n, alive=alive))
        return dict(label=self.label, tick=tick, level=round(w.level(tick), 3), mask=w.flood_mask(tick),
                    owner=owner, groups=w.groups_view(), drones=drones, boats=boats, shelters=shelters,
                    communities=comms, platform=platform, metrics=w.metrics(tick),
                    counters=dict(self.rec.counters), perf=dict(self.rec.perf), events=self.rec.drain(),
                    msgs=self.rec.drain_msgs())

    def decisions(self, structural=True):
        """Who rescued whom, and where they were taken: the system's discrete choices."""
        out = {}
        for tick, gid, boat, community in self.world.assign_log:
            out.setdefault(gid, []).append(boat)
        for tick, gid, shelter, boat in self.world.shelter_log:
            out.setdefault(gid, []).append("@" + shelter)
        return out


class Lab:
    def __init__(self, outroot="runs"):
        self.outroot = outroot
        self.runs: list[WorldRun] = []
        self.listeners: set[asyncio.Queue] = set()
        self.tasks = []
        self.counter = 0
        self.state = "idle"
        self.mode = None
        self.meta = None
        self.div_hist = []
        self.lock = asyncio.Lock()     # a double-clicked Start must not build two runs at once

    def broadcast(self, msg):
        data = json.dumps(msg)
        for q in list(self.listeners):
            q.put_nowait(data)

    # ---------------------------------------------------------- lifecycle
    async def start(self, params: dict):
        async with self.lock:
            await self._stop()
            await self._start(params)

    async def stop(self):
        async with self.lock:
            await self._stop()

    async def _start(self, params: dict):
        p = dict(C.DEFAULTS)
        p.update({k: v for k, v in params.items() if k in C.DEFAULTS})
        for k in ("seed", "hours", "drones", "boats", "groups"):
            p[k] = int(p[k])
        p["tick_seconds"] = float(p["tick_seconds"])
        p["rain"] = float(p["rain"])
        mode = params.get("mode", "explore")
        perturb = params.get("perturb", "drone_late")
        self.counter += 1
        outdir = os.path.join(self.outroot, f"run{self.counter:03d}_{mode}")
        os.makedirs(outdir, exist_ok=True)
        clock = Clock(p["tick_seconds"])
        self.clock = clock
        self.mode = mode
        self.params = p
        self.outdir = outdir
        self.div_hist = []
        if mode == "butterfly":
            specs = [("reference", None), ("control", None), ("perturbed", perturb)]
        else:
            specs = [("explore", None)]
        self.runs = [WorldRun(lbl, f"r{self.counter}{lbl[0]}", p, pert, clock, outdir) for lbl, pert in specs]
        self.state = "starting"
        self.broadcast({"type": "status", "state": "starting", "text": f"starting {sum(1 for _ in self.runs)} world(s)..."})
        for r in self.runs:
            await r.start()
        clock.t0 = time.time() + 1.0
        w0 = self.runs[0].world
        self.meta = dict(type="meta", mode=mode, params=p, perturb=perturb if mode == "butterfly" else None,
                         perturb_text=C.PERTURBATIONS.get(perturb) if mode == "butterfly" else None,
                         static=w0.static(), shelters=C.SHELTERS, outdir=outdir,
                         launch=LAUNCH_BY_ZONE, worlds=[r.label for r in self.runs])
        self.broadcast(self.meta)
        self.state = "running"
        with open(os.path.join(outdir, "params.json"), "w") as fh:
            json.dump(dict(mode=mode, perturb=perturb, **p), fh, indent=2)
        self.tasks = [asyncio.create_task(self.environment()), asyncio.create_task(self.observer())]

    async def _stop(self):
        for t in self.tasks:
            t.cancel()
        self.tasks = []
        for r in self.runs:
            await r.stop()
        if self.runs:
            self.write_summary()
        self.runs = []
        if self.state != "idle":
            self.state = "idle"
            self.broadcast({"type": "status", "state": "idle", "text": "stopped"})

    async def environment(self):
        ticks = self.runs[0].world.ticks
        for t in range(ticks):
            await self.clock.sleep_until(t, 0.0)
            for r in self.runs:
                r.world.advance(t)
                for name, when in sorted(r.reopen.items()):
                    if t >= when:
                        del r.reopen[name]
                        r.agents[name].closed = False
                        r.rec.event("environment", "shelter_open", t, f"☀ water drained at {name}: it accepts people again")

    async def observer(self):
        ticks = self.runs[0].world.ticks
        for t in range(ticks):
            await self.clock.sleep_until(t, 0.985)
            snaps = {r.label: r.snapshot(t) for r in self.runs}
            msg = {"type": "tick", "tick": t, "worlds": snaps}
            if self.mode == "butterfly":
                msg["divergence"] = self.divergence(t)
                snaps.pop("control", None)      # control world: only its difference count is shown
            self.broadcast(msg)
        summary = self.write_summary()
        self.broadcast({"type": "end", "summary": summary})
        self.state = "finished"
        for r in self.runs:
            await r.stop()
        self.runs = []

    # ---------------------------------------------------------- butterfly
    def divergence(self, t):
        ref, ctl, per = (next(r for r in self.runs if r.label == l) for l in ("reference", "control", "perturbed"))

        def diff(a, b):
            da, db = a.decisions(), b.decisions()
            keys = set(da) | set(db)
            return sorted(k for k in keys if da.get(k) != db.get(k))

        dp, dc = diff(ref, per), diff(ref, ctl)
        mr, mp, mc = ref.world.metrics(t), per.world.metrics(t), ctl.world.metrics(t)
        first, order = None, []
        for tick, gid, boat, _ in per.world.assign_log:
            if gid in dp and gid not in order:
                order.append(gid)
                if first is None:
                    first = (tick, gid, boat)
        # a few concrete differences, earliest first: who rescued them and where they went, in each world
        da, db = ref.decisions(), per.decisions()
        path = lambda d, gid: dict(boats=[x for x in d.get(gid, []) if not x.startswith("@")],
                                   shelter=next((x[1:] for x in reversed(d.get(gid, [])) if x.startswith("@")), None))
        examples = [dict(group=gid, people=per.world.groups[gid].people, a=path(da, gid), b=path(db, gid))
                    for gid in (order + [g for g in dp if g not in order])[:3]]
        keep = ("sheltered", "stranded", "unseen", "risk_hours", "mean_wait_h")
        row = dict(tick=t, groups_changed=len(dp), control_changed=len(dc), changed=dp,
                   sheltered_gap=mp["sheltered"] - mr["sheltered"], risk_gap=round(mp["risk_hours"] - mr["risk_hours"], 1),
                   first=first, examples=examples,
                   worlds={"reference": {k: mr[k] for k in keep}, "perturbed": {k: mp[k] for k in keep},
                           "control": {k: mc[k] for k in keep}})
        self.div_hist.append({k: v for k, v in row.items() if k not in ("changed", "examples", "worlds")})
        return row

    # ------------------------------------------------------------ pause
    def pause(self):
        if self.runs:
            self.clock.pause()
            self.broadcast({"type": "status", "state": "paused", "text": "paused"})

    def resume(self):
        if self.runs:
            self.clock.resume()
            self.broadcast({"type": "status", "state": "running", "text": "running"})

    # ------------------------------------------------------------ controls
    async def control(self, action, p):
        if self.mode != "explore" or not self.runs:
            return "controls work in Explore mode while a run is going"
        r = self.runs[0]
        t = self.clock.tick()
        rec = r.rec
        if action == "crash":
            a = r.agents.get(p.get("agent"))
            if not a or not a.is_alive():
                return "that agent is not running"
            if isinstance(a, BoatAgent) and a.onboard:
                r.world.boat_lost([j["group"] for j in a.onboard], a.pos_at(self.clock.tick_float()))
            await a.stop()
            rec.count("crashes")
            rec.event("experimenter", "crash", t, f"💥 {a.short} crashed (no goodbye)")
            return f"{a.short} crashed"
        if action == "crash_busy_boat":
            busy = sorted((-(sum(j["people"] for j in a.onboard) * 10 + len(a.queue)), n) for n, a in r.agents.items()
                          if isinstance(a, BoatAgent) and a.is_alive() and (a.onboard or a.queue or a.leg))
            if not busy:
                return "no boat is on a rescue yet - try again once boats are moving (about hour 8)"
            return await self.control("crash", {"agent": busy[0][1]})
        if action == "drone_leaves":
            drones = sorted((n for n, a in r.agents.items() if isinstance(a, DroneAgent) and a.is_alive()), reverse=True)
            if len(drones) < 2:
                return "keep at least one drone"
            return await self.control("leave", {"agent": drones[0]})
        if action == "leave":
            a = r.agents.get(p.get("agent"))
            if not a or not a.is_alive() or a.short in ("directory", "coordination"):
                return "that agent cannot leave"
            if isinstance(a, BoatAgent) and (a.onboard or a.leg or a.queue):
                return f"{a.short} is busy; it leaves after its jobs (try again later)"
            await a.leave()
            rec.count("left")
            rec.event("experimenter", "leave", t, f"{a.short} left the operation politely (deregistered)")
            return f"{a.short} left"
        if action == "add_boat":
            zone = p.get("zone", "kolonnawa")
            n = 1 + sum(1 for k in r.agents if k.startswith("boat_"))
            short = f"boat_{n}"
            await r.add(BoatAgent(short, n - 1, r.ctx, LAUNCH_BY_ZONE.get(zone, (15, 5)), volunteer=True))
            rec.count("joined")
            rec.event("experimenter", "join", t, f"🚤 volunteer {short} joined at {zone} (registers with the directory)")
            return f"{short} joined"
        if action == "add_drone":
            n = 1 + sum(1 for k in r.agents if k.startswith("drone_"))
            short = f"drone_{n}"
            await r.add(DroneAgent(short, n - 1, r.ctx))
            rec.count("joined")
            rec.event("experimenter", "join", t, f"🛸 {short} joined the search")
            return f"{short} joined"
        if action == "close_shelter":
            a = r.agents.get(p.get("agent"))
            if not isinstance(a, ShelterAgent):
                return "pick a shelter"
            if a.closed:
                return f"{a.short} is already flooded"
            a.closed = True
            r.reopen[a.short] = t + SHELTER_FLOOD_TICKS
            hours = SHELTER_FLOOD_TICKS * C.TICK_MINUTES // 60
            rec.event("environment", "shelter_closed", t,
                      f"🌊 water reached {a.short}: it stops accepting people for {hours} hours")
            return f"{a.short} flooded for {hours} hours"
        if action == "rain":
            r.world.surge += 0.15
            rec.event("environment", "rain", t, f"🌧 heavier rain: peak water +{round(r.world.surge * 100)}%")
            return "rain increased"
        raise ValueError(action)

    # ------------------------------------------------------------ summary
    def write_summary(self):
        out = {"mode": getattr(self, "mode", None), "params": getattr(self, "params", None), "worlds": {}}
        for r in self.runs:
            t = max(0, min(r.world.ticks - 1, self.clock.tick()))
            m = r.world.metrics(t)
            m["messages"] = sum(r.rec.perf.values())
            m["by_performative"] = dict(r.rec.perf)
            m["counters"] = dict(r.rec.counters)
            out["worlds"][r.label] = m
        if self.div_hist:
            out["divergence"] = self.div_hist[-1]
            out["divergence_history"] = self.div_hist
        try:
            with open(os.path.join(self.outdir, "summary.json"), "w") as fh:
                json.dump(out, fh, indent=2)
        except Exception:
            pass
        return out
