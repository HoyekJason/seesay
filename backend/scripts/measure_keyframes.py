"""Measure the keyframe pipeline next to the live stream (no phone needed).

Run from `backend/` while the backend is up (HTTPS, port 8000):

    .\\.venv\\Scripts\\python.exe -m scripts.measure_keyframes --mode baseline --seconds 40
    .\\.venv\\Scripts\\python.exe -m scripts.measure_keyframes --mode hybrid --seconds 60
    .\\.venv\\Scripts\\python.exe -m scripts.measure_keyframes --mode server_only --seconds 60

What it does — through the real endpoints only:
- plays the phone: creates a session and publishes FFmpeg's moving `testsrc2` pattern
  (1280x720 @ 30) over WebRTC;
- plays one dashboard: an aiortc viewer that counts the frames it receives (stream fps);
- samples the backend's CPU from /api/system/status every 3 s;
- `hybrid`: also uploads 2 keyframes per second to POST /api/frames, like the phone's filter
  would. Every 5th is blurred and every 8th darkened on purpose, so the server-side quality
  check has something to reject;
- `server_only`: uploads nothing (start the backend with STRATEGY=server_only: it samples the
  stream itself);
- `baseline`: stream only, to compare against.
Then it reads this session's `pipeline_events` and prints per-step timings (median, p95),
kept vs rejected and JPEG sizes.

The pattern is synthetic (no faces, always sharp): the numbers describe the machine and the
pipeline cost, not real-world keep rates — those need the phone.
"""

import argparse
import asyncio
import contextlib
import json
import statistics
import time
from datetime import UTC, datetime

import av
import cv2
import httpx
import numpy as np
from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription
from aiortc.contrib.media import MediaPlayer
from aiortc.mediastreams import MediaStreamError
from sqlalchemy import text

from app.core.config import get_settings
from app.database.session import create_engine

PATTERN = "testsrc2=size=1280x720:rate=30"


def pattern_frames():
    """Endless BGR frames of the same test pattern (for the uploads)."""
    container = av.open(PATTERN, format="lavfi")
    for frame in container.decode(video=0):
        yield frame.to_ndarray(format="bgr24")


def encode(image: np.ndarray, quality: int = 85) -> bytes:
    ok, data = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, quality])
    assert ok
    return data.tobytes()


async def negotiate(client: httpx.AsyncClient, pc: RTCPeerConnection, path: str, **extra) -> None:
    await pc.setLocalDescription(await pc.createOffer())
    body = {"sdp": pc.localDescription.sdp, "type": pc.localDescription.type, **extra}
    res = await client.post(path, json=body)
    res.raise_for_status()
    await pc.setRemoteDescription(RTCSessionDescription(**res.json()))


async def upload_loop(client: httpx.AsyncClient, session_id: str, stop: asyncio.Event, out: dict):
    frames = pattern_frames()
    index = 0
    next_at = time.monotonic()
    while not stop.is_set():
        for _ in range(15):  # advance the pattern by half a second
            image = next(frames)
        index += 1
        if index % 5 == 0:
            image = cv2.GaussianBlur(image, (0, 0), 9)
        elif index % 8 == 0:
            image = (image // 10).astype(np.uint8)
        jpeg = await asyncio.to_thread(encode, image)
        metadata = {"session_id": session_id, "captured_at": datetime.now(UTC).isoformat()}
        started = time.perf_counter()
        res = await client.post(
            "/api/frames",
            files={"image": ("frame.jpg", jpeg, "image/jpeg")},
            data={"metadata": json.dumps(metadata)},
        )
        out["round_trip_ms"].append((time.perf_counter() - started) * 1000)
        out["sent"] += 1
        out["bytes_sent"] += len(jpeg)
        out["status"][res.status_code] = out["status"].get(res.status_code, 0) + 1
        next_at += 0.5
        await asyncio.sleep(max(0.0, next_at - time.monotonic()))


async def cpu_loop(client: httpx.AsyncClient, stop: asyncio.Event, samples: list[float]):
    await client.get("/api/system/status")  # reset the counter window
    while not stop.is_set():
        await asyncio.sleep(3)
        status = (await client.get("/api/system/status")).json()
        samples.append(status["resources"]["process_cpu_percent"])


def pct(values: list[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(q * (len(ordered) - 1)))]


async def report_events(session_id: str) -> None:
    engine = create_engine(get_settings().database_url)
    try:
        async with engine.connect() as conn:
            steps = (
                await conn.execute(
                    text(
                        "SELECT step, count(*) AS n, "
                        "percentile_cont(0.5) WITHIN GROUP (ORDER BY duration_ms) AS median, "
                        "percentile_cont(0.95) WITHIN GROUP (ORDER BY duration_ms) AS p95 "
                        "FROM pipeline_events WHERE session_id = CAST(:s AS uuid) "
                        "AND duration_ms IS NOT NULL GROUP BY step ORDER BY min(id)"
                    ),
                    {"s": session_id},
                )
            ).all()
            outcomes = (
                await conn.execute(
                    text(
                        "SELECT kept, detail->>'reason' AS reason, count(*) AS n "
                        "FROM pipeline_events WHERE session_id = CAST(:s AS uuid) "
                        "AND step = 'total' GROUP BY 1, 2 ORDER BY 1 DESC, 3 DESC"
                    ),
                    {"s": session_id},
                )
            ).all()
            sizes = (
                await conn.execute(
                    text(
                        "SELECT count(*) AS n, avg(size_bytes) AS mean, min(size_bytes) AS lo, "
                        "max(size_bytes) AS hi, sum(faces_blurred) AS blurred FROM frames "
                        "WHERE session_id = CAST(:s AS uuid)"
                    ),
                    {"s": session_id},
                )
            ).one()
    finally:
        await engine.dispose()

    print("\npipeline steps (ms)        n   median      p95")
    for step, n, median, p95 in steps:
        print(f"  {step:<20} {n:>5} {median:>8.1f} {p95:>8.1f}")
    print("\noutcome")
    for kept, reason, n in outcomes:
        print(f"  {'kept' if kept else 'rejected: ' + str(reason):<32} {n}")
    if sizes.n:
        print(
            f"\nstored JPEG bytes per keyframe: mean {sizes.mean:,.0f} "
            f"(min {sizes.lo:,}, max {sizes.hi:,}) over {sizes.n} frames; "
            f"regions blurred: {sizes.blurred}"
        )


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="https://localhost:8000")
    parser.add_argument("--mode", choices=["baseline", "hybrid", "server_only"], required=True)
    parser.add_argument("--seconds", type=float, default=60)
    args = parser.parse_args()

    # verify=False: localhost with the mkcert development certificate
    # keepalive_expiry below uvicorn's 5 s keep-alive timeout, so no stale connection is reused
    limits = httpx.Limits(keepalive_expiry=2)
    async with httpx.AsyncClient(
        base_url=args.base, verify=False, timeout=30, limits=limits
    ) as client:
        config = (await client.get("/api/system/config")).json()
        status = (await client.get("/api/system/status")).json()
        print(f"backend strategy={config['strategy']} models={status['models_loaded']}")
        if args.mode != "baseline" and config["strategy"] != args.mode:
            raise SystemExit(f"backend runs STRATEGY={config['strategy']}, expected {args.mode}")
        session = (await client.post("/api/sessions", json={"label": "measure"})).json()

        player = MediaPlayer(PATTERN, format="lavfi")
        publisher = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        publisher.addTransceiver(player.video, direction="sendonly")
        await negotiate(client, publisher, "/api/stream/offer", session_id=session["id"])

        viewer = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        received: list[float] = []

        @viewer.on("track")
        def on_track(track) -> None:
            async def read() -> None:
                with contextlib.suppress(MediaStreamError):
                    while True:
                        await track.recv()
                        received.append(time.monotonic())

            viewer_tasks.append(asyncio.create_task(read()))

        viewer_tasks: list[asyncio.Task] = []
        viewer.addTransceiver("video", direction="recvonly")
        await negotiate(client, viewer, "/api/stream/watch")

        await asyncio.sleep(5)  # let the stream settle before measuring
        stop = asyncio.Event()
        cpu: list[float] = []
        uploads = {"sent": 0, "bytes_sent": 0, "status": {}, "round_trip_ms": []}
        tasks = [asyncio.create_task(cpu_loop(client, stop, cpu))]
        if args.mode == "hybrid":
            tasks.append(asyncio.create_task(upload_loop(client, session["id"], stop, uploads)))
        measure_start = time.monotonic()
        await asyncio.sleep(args.seconds)
        stop.set()
        measure_end = time.monotonic()
        await asyncio.gather(*tasks)

        frames_in_window = [t for t in received if measure_start <= t <= measure_end]
        print(f"\nmode={args.mode} duration={args.seconds:.0f}s session={session['id']}")
        print(
            f"viewer fps (target 15): {len(frames_in_window) / (measure_end - measure_start):.1f}"
        )
        print(
            f"backend CPU % of all cores: median {statistics.median(cpu):.1f} "
            f"(min {min(cpu):.1f}, max {max(cpu):.1f}, {len(cpu)} samples)"
        )
        if uploads["sent"]:
            trips = uploads["round_trip_ms"]
            print(
                f"uploads: {uploads['sent']} sent, HTTP {uploads['status']}, "
                f"mean {uploads['bytes_sent'] / uploads['sent']:,.0f} bytes sent per frame, "
                f"round trip median {statistics.median(trips):.0f} ms p95 {pct(trips, 0.95):.0f} ms"
            )
        for pc in (viewer, publisher):
            await pc.close()
        player.video.stop()

    if args.mode != "baseline":
        await report_events(session["id"])


if __name__ == "__main__":
    asyncio.run(main())
