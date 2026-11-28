"""
FloodNet static configuration: the map, the agent population, the timing.

Study area: a schematic of the lower Kelani river basin (Sri Lanka). The map is
a 30 x 18 grid of ~250 m cells; north (top) is high ground, the river meanders
across the south. It is a teaching model, not a hydrological forecast.
"""

GRID_W, GRID_H = 30, 18
TICK_MINUTES = 15                 # one simulated tick = 15 minutes

DEFAULTS = dict(
    seed=11,
    hours=24,                     # length of the flood episode
    tick_seconds=0.8,             # real seconds per tick (speed)
    drones=4,
    boats=4,
    rain=1.0,                     # rainfall multiplier (1.0 = Ditwah-like scenario)
    groups=38,                    # stranded households hidden on the map
)

# Community (Grama Niladhari-style zone) agents: name, x-range of their zone
ZONES = [
    ("kelaniya", 0, 10),
    ("kolonnawa", 10, 20),
    ("biyagama", 20, 30),
]

# Shelters on high ground: name, (x, y), capacity (people)
SHELTERS = [
    ("temple", (4, 2), 70),
    ("school", (15, 1), 80),
    ("hall", (26, 3), 60),
]

DRONE_BASE = (15, 2)
DRONE_SPEED = 6                   # cells per tick
DRONE_BATTERY = 24                # ticks of flight (6 hours)
DRONE_RECHARGE = 4                # ticks to recharge at base

BOAT_SPEED = 7.0                  # cells per tick
BOAT_SEATS = 14
BOAT_QUEUE = 2                    # a boat accepts at most this many waiting jobs
BOAT_LAUNCH = [(3, 6), (11, 6), (19, 6), (27, 6), (7, 5), (23, 5), (15, 5), (2, 4)]

# Tick schedule: the fraction of each tick at which each role acts.
# Roles act in their own slots, like shifts at an operations centre.
# This keeps every run exactly reproducible, which the butterfly
# experiment depends on.
SLOT_DRONES = 0.03
SLOT_COMMUNITY = [0.24, 0.38, 0.52]          # one per community
SLOT_BOATS = [0.66, 0.70, 0.74, 0.78, 0.82, 0.85, 0.88, 0.91]
SLOT_HOUSEKEEPING = 0.95

# protocol timeouts (real seconds)
T_SIGHTING = 0.12
T_CNP = 0.15
T_ACK = 0.12
T_DF = 0.25
T_DRONE_WAIT = 0.1               # how long a drone waits for lower-numbered drones to announce their move
DRONE_RIGHT_OF_WAY = True        # drones decide in number order each tick (False: all at once, from last tick's news)

PASSWORD = "floodnet"
DOMAIN = "localhost"

DRONE_LATE_MINUTES = 20           # the "drone_late" nudge

PERTURBATIONS = {
    "drone_late": f"drone_2 launches {DRONE_LATE_MINUTES} minutes late",
    "boat_slow": "boat_3 is 2% slower",
    "rain": "1% more rain",
    "group_shift": "one household (G07) is one cell further east",
}
