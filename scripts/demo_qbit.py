"""A fake qBittorrent with a varied library, for screenshots and UI work.

Serves `tests/fake_qbit.FakeQbit` over real HTTP so stallarr can be run
against it with no client, trackers or network. Nothing here is used by the
app or the test suite.

    PYTHONPATH=src:tests .venv/bin/python scripts/demo_qbit.py --port 8099 --data ./demo-data
    DATA_DIR=./demo-data PYTHONPATH=src .venv/bin/python -m stallarr

`--data` writes a config.json (dry run on, three `generic` trackers) when the
directory has none. The library is seeded deterministically, so screenshots
are comparable between runs.
"""

from __future__ import annotations

import argparse
import json
import random
import time
from pathlib import Path

import httpx
import uvicorn
from fake_qbit import FakeQbit
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

TRACKERS = {
    "aurora": "tracker.aurora.example",
    "lantern": "lantern.example",
    "quarry": "announce.quarry.example",
}
SHOWS = ["Harbor.Lights", "Night.Shift", "The.Long.Road", "Static.Fields", "Copper.Hill",
         "Paper.Moons", "Glass.Garden", "Iron.Valley", "Quiet.Hours", "Salt.Line"]


def seed(fake: FakeQbit, count: int) -> None:
    rnd = random.Random(7)
    now = int(time.time())
    hosts = list(TRACKERS.values())
    for i in range(count):
        infohash = f"{i:04x}".ljust(40, "a")
        host = hosts[i % len(hosts)]
        name = f"{rnd.choice(SHOWS)}.S0{rnd.randint(1, 6)}.1080p.WEB-DL.x264-GRP{i}"
        size = rnd.randint(1, 40) * 1024**3
        fields: dict = {"name": name, "size": size, "downloaded": size,
                        "uploaded": int(size * rnd.uniform(0, 4)),
                        "added_on": now - rnd.randint(2, 200) * 86400,
                        "upspeed": rnd.choice([0, 0, 0, 40_000, 900_000]),
                        "last_activity": now - rnd.randint(10, 3 * 86400)}
        fields["ratio"] = fields["uploaded"] / size
        msg, status, seeds, leechs = "", 2, rnd.randint(1, 40), rnd.randint(0, 5)
        roll = i % 20
        if roll == 3:  # stalled download
            fields.update(state="stalledDL", progress=0.42, amount_left=int(size * 0.58),
                          downloaded=int(size * 0.42), last_activity=now - 20 * 3600, dlspeed=0)
            seeds = 0
        elif roll == 7:  # unregistered
            msg, status = "Unregistered torrent", 4
            fields.update(state="stalledUP")
        elif roll == 11:  # stalled upload with demand
            fields.update(state="stalledUP", upspeed=0, last_activity=now - 9 * 3600)
            seeds, leechs = 2, 4
        elif roll == 13:  # tracker error
            msg, status = "Connection timed out", 4
            fields.update(state="stalledUP")
        elif roll == 17:  # stopped by stallarr? left as a user pause
            fields.update(state="stoppedUP")
        elif roll == 19:  # actively downloading
            fields.update(state="downloading", progress=0.7, amount_left=int(size * 0.3),
                          dlspeed=4_000_000)
        fake.add(infohash, **fields)
        fake.trackers[infohash] = [{
            "url": f"https://{host}/announce/PASSKEY", "status": status, "msg": msg,
            "num_peers": seeds + leechs, "num_seeds": seeds, "num_leeches": leechs,
        }]


def app_for(fake: FakeQbit) -> Starlette:
    async def handle(request: Request) -> Response:
        body = await request.body()
        req = httpx.Request(request.method, str(request.url), headers=request.headers.raw,
                            content=body)
        if request.cookies.get("QBT_SID_8080") == "abc123":
            fake.cookie_valid = True
        resp = fake.handle(req)
        return Response(resp.content, status_code=resp.status_code,
                        headers={k: v for k, v in resp.headers.items()
                                 if k.lower() not in ("content-length", "content-encoding")})

    return Starlette(routes=[Route("/{path:path}", handle, methods=["GET", "POST"])])


def write_config(data: Path, port: int) -> None:
    data.mkdir(parents=True, exist_ok=True)
    cfg = data / "config.json"
    if cfg.exists():
        return
    cfg.write_text(json.dumps({
        "scan_interval_minutes": 1,
        "qbittorrent": {"url": f"http://127.0.0.1:{port}", "username": "u", "password": "p"},
        "recovery": {"dry_run": True},
        "trackers": {tid: {"enabled": True, "plugin": "generic", "name": tid.title(),
                           "hosts": [host]} for tid, host in TRACKERS.items()},
    }, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8099)
    parser.add_argument("--count", type=int, default=120)
    parser.add_argument("--data", type=Path)
    args = parser.parse_args()
    fake = FakeQbit("5.2.3")
    seed(fake, args.count)
    if args.data:
        write_config(args.data, args.port)
    uvicorn.run(app_for(fake), host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
