"""
FloodNet - multi-agent flood search and rescue (SPADE), prototype 2

  python run.py                 start the web UI at http://127.0.0.1:8770
  python run.py --headless explore            one world, printed summary
  python run.py --headless butterfly --perturb drone_late
                                perturbations: drone_late | boat_slow | rain | group_shift
Options: --seed N --hours H --tick-seconds S --drones N --boats N --rain X --port P --no-browser
"""
import argparse
import asyncio
import json
import logging

import spade

logging.basicConfig(level=logging.CRITICAL)
for n in ("spade", "slixmpp", "aiohttp", "asyncio", "pyjabber"):
    logging.getLogger(n).setLevel(logging.CRITICAL)

from floodnet import config as C  # noqa: E402
from floodnet.sim import Lab  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--headless", choices=["explore", "butterfly"])
    ap.add_argument("--perturb", default="drone_late", choices=list(C.PERTURBATIONS))
    ap.add_argument("--seed", type=int, default=C.DEFAULTS["seed"])
    ap.add_argument("--hours", type=int, default=C.DEFAULTS["hours"])
    ap.add_argument("--tick-seconds", type=float, default=C.DEFAULTS["tick_seconds"])
    ap.add_argument("--drones", type=int, default=C.DEFAULTS["drones"])
    ap.add_argument("--boats", type=int, default=C.DEFAULTS["boats"])
    ap.add_argument("--rain", type=float, default=C.DEFAULTS["rain"])
    ap.add_argument("--port", type=int, default=8770)
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args()
    params = dict(seed=a.seed, hours=a.hours, tick_seconds=a.tick_seconds, drones=a.drones, boats=a.boats,
                  rain=a.rain, perturb=a.perturb)

    async def headless():
        lab = Lab()
        q = asyncio.Queue()
        lab.listeners.add(q)
        await lab.start(dict(params, mode=a.headless))
        while True:
            msg = json.loads(await q.get())
            if msg["type"] == "tick" and msg["tick"] % 8 == 0:
                line = f"tick {msg['tick']:3d} "
                for lbl, s in msg["worlds"].items():
                    m = s["metrics"]
                    line += f"| {lbl}: sheltered {m['sheltered']:3d} stranded {m['stranded']:3d} risk {m['risk_hours']:7.1f} "
                if "divergence" in msg:
                    d = msg["divergence"]
                    line += f"| changed {d['groups_changed']} (control {d['control_changed']})"
                print(line, flush=True)
            if msg["type"] == "end":
                print(json.dumps(msg["summary"]["worlds"], indent=1)[:3000])
                if "divergence" in msg["summary"]:
                    print("divergence:", msg["summary"]["divergence"])
                break

    async def server():
        from floodnet.server import serve
        await serve(Lab(), a.port, open_browser=not a.no_browser)

    spade.run(headless() if a.headless else server(), embedded_xmpp_server=True)


if __name__ == "__main__":
    main()
