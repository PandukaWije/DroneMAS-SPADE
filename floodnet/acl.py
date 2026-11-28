"""
FIPA-ACL over SPADE: performatives, protocols, message helpers, run recorder.
"""
import json
import threading
import time
import uuid
from collections import Counter

from spade.message import Message

from . import config as C

ONTOLOGY = "flood-rescue"

CFP, PROPOSE, ACCEPT, REJECT, REFUSE = "cfp", "propose", "accept-proposal", "reject-proposal", "refuse"
INFORM, REQUEST, AGREE, FAILURE = "inform", "request", "agree", "failure"

P_DRONES = "search-coordination"   # drone <-> drone: where I am, where I'm going, what I scanned
P_SIGHTING = "sighting-report"     # drone -> community: request / agree
P_RESCUE = "rescue-cnp"            # community -> boats: Contract Net
P_SHELTER = "shelter-negotiation"  # boat -> shelters: cfp / propose / refuse / accept
P_STATUS = "rescue-status"         # boat -> community, boat -> shelter: picked up, delivered
P_DF = "fipa-request-df"
P_HEARTBEAT = "heartbeat"

CONCEPTS = {
    "Cell": ["x", "y"],
    "Sighting": ["group", "cell", "people", "injured", "tick"],
    "RescueRequest": ["group", "cell", "people", "injured"],
    "RescueBid": ["eta_ticks", "seats"],
    "ShelterOffer": ["cost", "free"],
    "Status": ["group", "status", "tick"],
}


def jid(full_name):
    return f"{full_name}@{C.DOMAIN}"


def localpart(j):
    return str(j).split("@")[0]


def conv(prefix):
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


def make(to_full, perf, proto, content, conversation):
    return Message(to=jid(to_full), body=json.dumps(content), thread=conversation,
                   metadata={"performative": perf, "protocol": proto, "ontology": ONTOLOGY, "language": "json"})


def parse(msg):
    try:
        content = json.loads(msg.body) if msg.body else {}
    except json.JSONDecodeError:
        content = {}
    return localpart(msg.sender), msg.get_metadata("performative"), msg.get_metadata("protocol"), content, msg.thread


class Recorder:
    """Per-world lab notebook. Agents write to it; no agent reads it."""

    def __init__(self, path, world_label):
        self.label = world_label
        self.fh = open(path, "a", buffering=1)
        self.lock = threading.Lock()
        self.perf = Counter()
        self.proto = Counter()
        self.links = Counter()
        self.counters = Counter()      # feature counters (contracts, counter-offers, re-tenders...)
        self.pending_events = []       # drained by the UI each tick
        self.recent_msgs = []          # drained by the UI each tick

    def msg(self, sender, receiver, perf, proto, content, tick, cv=None):
        if proto != P_HEARTBEAT:
            self.perf[perf] += 1
            self.proto[proto] += 1
            self.links[(sender, receiver)] += 1
            short = {k: v for k, v in content.items() if k in ("group", "people", "eta", "cost", "free", "status",
                                                               "reason", "action", "role", "name", "target", "cell")}
            self.recent_msgs.append([sender, receiver, perf, proto, short, (cv or "")[-8:]])
            if len(self.recent_msgs) > 400:
                self.recent_msgs = self.recent_msgs[-400:]
        with self.lock:
            self.fh.write(json.dumps(dict(k="msg", w=self.label, t=tick, s=sender, r=receiver, p=perf,
                                          proto=proto, c=content)) + "\n")

    def event(self, agent, etype, tick, text=None, **data):
        rec = dict(k="event", w=self.label, t=tick, a=agent, type=etype, **data)
        if text:
            rec["text"] = text
            self.pending_events.append(rec)
        with self.lock:
            self.fh.write(json.dumps(rec) + "\n")

    def count(self, key, n=1):
        self.counters[key] += n

    def drain(self):
        ev, self.pending_events = self.pending_events, []
        return ev

    def drain_msgs(self):
        m, self.recent_msgs = self.recent_msgs, []
        return m

    def close(self):
        with self.lock:
            self.fh.close()
