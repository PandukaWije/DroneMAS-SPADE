# FloodNet – multi-agent flood search and rescue (SPADE, prototype 2)

Drones, community agents, rescue boats and shelters coordinate a flood rescue in a
schematic of the lower Kelani basin, entirely through FIPA-ACL messages. Nobody assigns
the work. A browser UI lets you set the inputs, inject shocks, and watch the butterfly
effect and emergent behaviour as they happen.

## Run it

Python 3.10–3.13.

```bash
pip install -r requirements.txt
python run.py            # opens http://127.0.0.1:8770 (embedded XMPP server, nothing else to install)
```

The start page is the **viva demo**: one map, seven numbered MAS features, a plain-English caption and a
live proof for each, a Pause button, and the agents' messages translated into sentences. See `VIVA.md`
for the demonstration script and likely questions. The full lab view (every counter, both modes) is at
http://127.0.0.1:8770/lab:

1. **Explore tab.** Set the seed, flood length, drones, boats, rainfall and speed, then press **Start**.
   While it runs, use **Live shocks**: crash any agent, let a boat or drone leave, add a volunteer boat
   or a drone, flood a shelter, make it rain harder.
2. **Butterfly lab tab.** Pick a tiny nudge and press **Start**. Three worlds run in parallel
   from the same seed: *reference*, an identical *control* and the *perturbed* one. The reference and
   perturbed maps are shown side by side, and households whose rescue differs get a red ring.
   The control badge must stay at 0 ✓; that proves the runs are reproducible.

Headless (no browser), useful for the report:

```bash
python run.py --headless butterfly --perturb drone_late     # drone_late | boat_slow | rain | group_shift
python run.py --headless explore --rain 1.2 --boats 3
```
Every run writes `runs/runNNN_<mode>/trace_<world>.jsonl` (every message and decision) and `summary.json`.

## Agents (16 per world with the defaults)

| Agent | Count | Architecture | Role |
|---|---|---|---|
| Drone | 4 | utility-based, belief map | searches cells; shares where it scanned and where it is heading; reports sightings |
| Community (Kelaniya, Kolonnawa, Biyagama) | 3 | light BDI | collects sightings, ranks requests, runs a Contract Net for boats, re-tenders overdue jobs |
| Rescue boat | 4 (+ volunteers) | utility-based | bids an ETA from its own plan; after pickup negotiates a shelter |
| Shelter (temple, school, hall) | 3 | utility-based | offers beds priced by distance and crowding; can relax its limit by 15% |
| Directory Facilitator | 1 | reactive | register, deregister, search (cached by everyone) |
| Coordination centre | 1 | model-based reflex | watches heartbeats, reports silent agents to the directory; assigns nothing |

## Protocols (FIPA-ACL)

| Protocol | Who | Performatives |
|---|---|---|
| search-coordination | drone → drones | inform (position, heading, cells scanned) |
| sighting-report | drone → community | request → agree; no answer → try the neighbouring community |
| rescue-cnp | community → boats | cfp → propose / refuse → accept-proposal / reject-proposal → inform / failure |
| shelter-negotiation | boat → shelters | cfp → propose / refuse → accept → inform; then request(overflow) → agree / refuse |
| rescue-status | boat → community, shelter | inform (picked up, delivered) |
| fipa-request-df, heartbeat | everyone → directory, coordination | request / agree / inform |

## Where each MAS feature shows

| Feature | Where to look |
|---|---|
| Communication | "MAS features, live" panel: message counts by performative; `trace_*.jsonl` |
| Coordination | Contract Net counters; feed lines such as "G14 → boat_4, ETA 15 min (vs boat_3 30m …)" |
| Negotiation | shelter refusals, over-capacity agreements (constraint relaxation) |
| Butterfly effect | Butterfly lab: divergence chart, red rings, the "first changed rescue", control 0 ✓ |
| Emergence | drone territories (map tint + shares), shelter load balancing, boat service areas (colour by boat) |
| Resilience | crash a boat carrying people, a community, the coordination centre or the directory: re-tenders, rerouted reports |
| Loose coupling | add volunteer boats or drones, let agents leave; counters under "Loose coupling" |

## Results with the defaults (seed 11, 24 h, 4 drones, 4 boats)

| Nudge | Households rescued differently | Control world | Final outcome |
|---|---|---|---|
| 1% more rain | 31 of 38 | 0 | everyone rescued; +53 person-hours at risk |
| drone_2 launches 20 min late | 33 of 38 | 0 | everyone rescued in both; the late world was up to 21 people *ahead* (hour 8.75) and had 126 fewer person-hours at risk |
| boat_3 2% slower | 27 of 38 | 0 | everyone rescued; +8 person-hours at risk |
| one household one cell east | 0 | 0 | absorbed |

The drone_late row was measured with the drone right-of-way rule (drones decide in number order each
tick, `DRONE_RIGHT_OF_WAY` in `config.py`); the other rows were measured before it was added and will
differ in detail. With the rule, drones flying in pairs dropped from 62 to 3 pair-ticks per run (seed 11).

Findings worth reporting: tiny nudges change most individual rescue paths after a few hours
(sensitivity at near-tie decisions), while the overall outcome stays robust (everyone is rescued).
Some nudges are absorbed completely. Two design discoveries along the way: identical drones with
identical information flocked together (symmetric deadlock) until a "give way to lower numbers"
convention and small individual habits were added; and drones that waited for the water could not
be affected by a launch delay, so they now pre-patrol flood-prone areas.

## How runs stay reproducible

Each 15-minute tick has fixed slots: environment update → drones → each community in turn →
each boat in turn → housekeeping. Agents use only messages from earlier ticks or replies inside
their own slot, sort every candidate list, and draw randomness from seeded streams. Several worlds
can then run in one process and stay identical unless nudged. (In a real deployment agents would
act whenever messages arrive; the slots are a laboratory device for the butterfly experiment.)

## SPADE notes for the framework study

* No built-in Directory Facilitator or Contract Net: both are written here (`agents/platform.py`, `community.py`).
* `agent.stop()` is cooperative; `send_acl` checks `is_alive()` so a crashed agent is mute.
* Agents in one process are delivered messages directly by SPADE's container, not through XMPP.
* Naming an attribute `start` on a behaviour silently breaks it (it shadows `Behaviour.start()`); found while building this.
* `OneShotBehaviour` is abstract in SPADE 4: patching `run` onto a bare instance fails, so subclass it.
* One asyncio loop per process: slots must leave time for every conversation in them.

## Code map

```
run.py                      CLI: web UI or headless
floodnet/config.py          map, population, slots, perturbations
floodnet/world.py           environment: terrain, water, households, metrics
floodnet/acl.py             FIPA-ACL helpers, ontology, recorder
floodnet/base.py            FloodAgent: send_acl, converse, directory client, TickLoop
floodnet/agents/            drone, community, boat, shelter, platform (directory + coordination)
floodnet/sim.py             lab: worlds, butterfly divergence, live controls, snapshots
floodnet/server.py          aiohttp server (SSE stream + controls)
floodnet/ui/index.html      the UI (single file)
```
