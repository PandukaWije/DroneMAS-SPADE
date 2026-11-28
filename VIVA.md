# Viva demonstration script (about 10 minutes)

Open `python run.py` before the viva. The viva page is http://127.0.0.1:8770 (full lab view: /lab).
Use **Pause** whenever you want to explain; agents freeze and resume exactly where they were.

## 0. One-sentence opening (before pressing Start)
"FloodNet is a flood rescue in the lower Kelani basin where drones, community agents, boats and shelters
are SPADE agents. No agent is in charge: every decision is made by FIPA-ACL messages between peers."
Then press **Start the flood**. Water rises over 24 simulated hours (about 1.5 minutes).

## 1. Communication (at about hour 6, once red dots appear)
- Point at a line flashing on the map and read one sentence in the strip, e.g.
  "Kolonnawa → all 4 boats: who can rescue 9 people?" with its CFP chip.
- Say: "These are speech acts: CFP, PROPOSE, ACCEPT, INFORM. Peer to peer, not through a central server."
- Proof box: total messages and the count per performative.

## 2. Coordination
- Pause. Read one complete Contract Net from the strip: CFP → bids (PROPOSE / REFUSE) → ACCEPT → REJECT to the rest.
- Say: "This is the Contract Net protocol. It prevents chaos: two boats never race to the same roof."

## 3. Negotiation
- Press **Flood the school shelter (4 h)**. The school refuses new arrivals for four simulated hours, then drains and reopens.
- Read: "School → Boat 2: no, we are flooded and closed". Later in the run (usually after hour 18)
  "Boat 1 → all 3 shelters: everyone is full, could you squeeze in 8 people?" → "OK, we'll squeeze them in".
- Say: "Shelters price themselves by how full they are. When no one has space, a shelter relaxes its own
  limit by up to 15%: constraint relaxation."

## 4. Resilience (from about hour 8, once boats are moving)
- Press **Crash a busy boat** (a red X appears where it stopped).
- Within one tick the proof shows "kelaniya: boat_2 not answering for G12, re-tendering to other boats".
  If people were aboard, they are back in the water; a drone spots them and the proof shows
  "G21 spotted in the water again (boat_3 lost), re-tendering to other boats".
- Then **Crash Kolonnawa community**: proof shows sightings rerouted to a neighbour.
- Optional: **Crash the coordination centre**: nothing changes. "It only watches, it never assigns."
- Say: "Remove a part and it still works. No single point of failure."

## 5. Loose coupling
- Press **+ Volunteer boat**. Read in the strip "Boat 5 → Directory: please register me as a boat".
- After a few hours the proof shows "Boat 5 (volunteer) has rescued N people".
- Press **A drone leaves**. Say: "Like a meeting that starts with 7 of the 10 invited: it goes ahead with whoever is there."

## 6. Emergence
- Click the step: the map is coloured by which drone searched where.
- Say: "No drone is given an area. Each only avoids where lower-numbered drones say they are heading.
  Territories appear. Shelters fill evenly with no allocator. No single agent contains the pattern;
  it exists only in the whole system."

## 7. Butterfly effect (about 1 minute of run time)
- Press **Run the butterfly experiment**. Two maps appear: World A (no change) and World B (drone 2 launches 20 minutes late).
- Say while it runs: "There is also a hidden third world identical to A. Its difference count must stay 0."
- Point at the rescue chart in the proof box: two curves of people safe over time. They are identical until
  about hour 5, then split. With the defaults world B pulls ahead: up to 21 more people safe at hour 8.75.
- At the end point to: "Final: world A rescued 216 of 216, world B 216 of 216", "33 of 38 households rescued
  differently", the person-hours at risk (B about 126 fewer) and "control world: 0 ✓".
- The punchline: "A 20-minute delay of one drone changed who rescued 33 of 38 households and how fast people
  reached safety, yet in both worlds everyone is saved. You cannot even predict the direction: here the late
  world did better. Sensitive in detail, robust in outcome."

## Questions the panel is likely to ask

| Question | Short answer |
|---|---|
| Is this really MAS or a central program? | Decisions are made by negotiation between peers. The only central pieces are the directory (lookup) and the coordination centre (watches); crash either and the rescue continues. |
| Doesn't a MAS still need a coordinator? Where is yours? | The coordination centre: the "message agent" of a Request–Resource–Message architecture. It watches heartbeats and reports silent agents to the directory. It never assigns work. |
| Which are request agents and which are resource agents? | Drones and communities request; boats, shelters (and later hospitals) are resources. |
| Why 16 agents and not 100? | Every rescue costs one CFP to every boat; more boats or shelters add messages to every job (too many agents means too many messages). 16 gives real competition and redundancy with readable traffic. |
| What type of agent is each? | Drones and boats utility-based; communities light BDI; shelters utility-based; coordination centre model-based reflex; directory reactive. |
| Task environment? | Partially observable, stochastic, sequential, dynamic, discrete time steps, multi-agent. |
| Where is the butterfly effect coming from? | Winner-takes-all choices (one boat wins each job) and path dependence (where a boat ends up decides its next bids). A small change flips one near-tie bid, and the change spreads through the next tenders. |
| Why did the late drone make things better, not worse? | Nobody planned it, which is the point. Starting 20 minutes late, drone 2 takes a different first path, finds a different cluster of households first, so the communities tender different jobs and the boats end up in different places. In this flood that order happens to suit the boats better. It is not guaranteed: in an earlier version of the model a similar delay made things slightly worse (+33 person-hours at risk). The size and direction of the effect are not predictable from the nudge. |
| Why is the control world needed? | To prove the difference is caused by the nudge, not by random timing. Runs are reproducible: fixed time slots, sorted decisions, seeded randomness. |
| How does a community know a boat crashed? Nobody tells it. | It notices: the boat stops answering calls for proposals, or misses its promised pickup time, or a drone reports people in the water that the boat said it had picked up. Each is local evidence; the community then re-tenders the job. |
| Is it a mobile agent system? | No. Agents are bound to their place; they exchange messages, they do not migrate code. |
| What did you learn about SPADE? | No built-in directory or Contract Net (we wrote them); `stop()` is cooperative; same-process messages skip XMPP; a behaviour attribute named `start` silently breaks it; `OneShotBehaviour` cannot be instantiated directly, it must be subclassed. |

## If something goes wrong
- No red dots yet: the water arrives around hour 5; wait or use the Settings to speed up.
- A crash button says "no boat is on a rescue yet": try again once boats are moving (about hour 8).
- Close other heavy programs (and use the default speed) before the butterfly run: the worlds stay identical only
  if every agent gets its time slot. The control badge shows 0 ✓ when they do.
- To restart cleanly: **Restart**. To reset everything: Ctrl+C in the terminal and `python run.py` again.
