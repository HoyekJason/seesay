"""Play the phone without a phone: send still pictures to WS /ws/publish like the Expo app.

Run from `backend/` while the backend is up:

    .\\.venv\\Scripts\\python.exe -m scripts.publish_stills --seconds 60 --fps 2
    .\\.venv\\Scripts\\python.exe -m scripts.publish_stills --images tests/fixtures/faces --fps 2

It creates a session, sends JPEGs one at a time (the next picture only after the server's ack,
exactly like the app), connects one WebRTC viewer like a dashboard tab, samples the backend's
CPU, and prints: pictures per second, JPEG size, ack round trip, live-blur time, the delay from
"capture" to the viewer, and the storage pipeline's timings for this session.

Pictures: FFmpeg's moving `testsrc2` pattern by default (no faces), or the JPEG files of a
folder with `--images` (for example the local face fixtures, so the blur has real work).
If the backend has API_TOKEN set, set the same variable in this shell (it is read from the
environment, never from the command line).

This measures the server on this PC; it says nothing about what the iPhone's camera delivers.
"""

import argparse
import asyncio
import contextlib
import itertools
import json
import os
import ssl
import statistics
import struct
import time
from pathlib import Path

import av
import cv2
import httpx
import websockets
from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription
from aiortc.mediastreams import MediaStreamError
from sqlalchemy import text

from app.core.config import get_settings
from app.database.session import create_engine


def pattern_jpegs(width: int, height: int, quality: int, step: int):
    container = av.open(f"testsrc2=size={width}x{height}:rate=30", format="lavfi")
    for index, frame in enumerate(container.decode(video=0)):
        if index % step:
            continue
        ok, data = cv2.imencode(
            ".jpg", frame.to_ndarray(format="bgr24"), [cv2.IMWRITE_JPEG_QUALITY, quality]
        )
        assert ok
        yield data.tobytes()


def folder_jpegs(folder: Path):
    files = sorted(p for p in folder.iterdir() if p.suffix.lower() in {".jpg", ".jpeg"})
    if not files:
        raise SystemExit(f"no .jpg files in {folder}")
    return itertools.cycle([p.read_bytes() for p in files])


def pct(values: list[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(q * (len(ordered) - 1)))]


async def pipeline_report(session_id: str, elapsed_s: float) -> None:
    engine = create_engine(get_settings().database_url)
    try:
        async with engine.connect() as conn:
            rows = (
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
            # Time the analysis worker thread spent on this session: every step it runs
            # (not `store`, which is storage I/O on another thread, nor the `total` summary).
            busy_ms = (
                await conn.execute(
                    text(
                        "SELECT coalesce(sum(duration_ms), 0) FROM pipeline_events "
                        "WHERE session_id = CAST(:s AS uuid) "
                        "AND step NOT IN ('store', 'total', 'ocr', 'embedding', 'enriched', "
                        "'enrichment_skipped', 'ocr_skipped_unchanged', 'world', "
                        "'world_skipped')"
                    ),
                    {"s": session_id},
                )
            ).scalar_one()
            # YOLO-World (0.13.0): its own keyframe worker, `world` steps.
            world = (
                await conn.execute(
                    text(
                        "SELECT coalesce(sum(duration_ms) FILTER (WHERE step = 'world'), 0), "
                        "count(*) FILTER (WHERE step = 'world'), "
                        "count(*) FILTER (WHERE step = 'world_skipped'), "
                        "percentile_cont(0.5) WITHIN GROUP (ORDER BY duration_ms) "
                        "  FILTER (WHERE step = 'world') "
                        "FROM pipeline_events WHERE session_id = CAST(:s AS uuid)"
                    ),
                    {"s": session_id},
                )
            ).one()
            # Stage 2: the enrichment worker runs the `ocr` and `embedding` steps; `enriched`
            # holds the time from "frame stored" to "frame enriched".
            enrich = (
                await conn.execute(
                    text(
                        "SELECT "
                        "coalesce(sum(duration_ms) FILTER (WHERE step IN ('ocr','embedding')), 0), "
                        "count(*) FILTER (WHERE step = 'enriched'), "
                        "count(*) FILTER (WHERE step = 'enrichment_skipped'), "
                        "count(*) FILTER (WHERE step = 'total' AND kept), "
                        "percentile_cont(0.5) WITHIN GROUP (ORDER BY duration_ms) "
                        "  FILTER (WHERE step = 'enriched'), "
                        "percentile_cont(0.95) WITHIN GROUP (ORDER BY duration_ms) "
                        "  FILTER (WHERE step = 'enriched'), "
                        "count(*) FILTER (WHERE step IN ('ocr','embedding') AND NOT kept), "
                        "count(*) FILTER (WHERE step = 'ocr' AND kept), "
                        "count(*) FILTER (WHERE step = 'ocr_skipped_unchanged') "
                        "FROM pipeline_events WHERE session_id = CAST(:s AS uuid)"
                    ),
                    {"s": session_id},
                )
            ).one()
    finally:
        await engine.dispose()
    per_second = busy_ms / elapsed_s
    print(
        f"\npipeline worker busy: {per_second:.0f} ms per second "
        f"({per_second / 10:.0f} % of one worker)"
    )
    (
        enrich_ms,
        enriched,
        skipped,
        stored,
        wait_median,
        wait_p95,
        failed_steps,
        ocr_runs,
        ocr_unchanged,
    ) = enrich
    world_ms, world_runs, world_skipped, world_median = world
    if world_runs or world_skipped:
        print(
            f"YOLO-World keyframe worker busy: {world_ms / elapsed_s:.0f} ms per second "
            f"({world_ms / elapsed_s / 10:.0f} % of one worker); {world_runs} keyframes, "
            f"median {world_median or 0:.0f} ms, {world_skipped} replaced while waiting"
        )
    enrich_per_second = enrich_ms / elapsed_s
    print(
        f"enrichment worker busy: {enrich_per_second:.0f} ms per second "
        f"({enrich_per_second / 10:.0f} % of one worker)"
    )
    if stored:
        print(
            f"enrichment: {enriched} of {stored} stored frames enriched, {skipped} skipped "
            f"({100 * skipped / stored:.0f} %), {failed_steps} failed steps"
        )
        print(
            f"OCR: {ocr_runs} frames read, {ocr_unchanged} skipped as unchanged, "
            f"{skipped} skipped because the queue was full"
        )
    if wait_median is not None:
        print(
            f"frame stored -> frame enriched, seconds: median {wait_median / 1000:.2f}, "
            f"p95 {wait_p95 / 1000:.2f}"
        )
    print("\nstorage pipeline (ms)      n   median      p95")
    for step, n, median, p95 in rows:
        print(f"  {step:<20} {n:>5} {median:>8.1f} {p95:>8.1f}")
    for kept, reason, n in outcomes:
        print(f"  {'stored' if kept else 'rejected: ' + str(reason):<32} {n}")


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="https://localhost:8000")
    parser.add_argument("--seconds", type=float, default=30)
    parser.add_argument("--fps", type=float, default=2, help="target pictures per second")
    parser.add_argument("--width", type=int, default=1280)
    parser.add_argument("--height", type=int, default=720)
    parser.add_argument("--quality", type=int, default=70)
    parser.add_argument("--images", type=Path, help="send the .jpg files of this folder")
    parser.add_argument(
        "--language",
        choices=["auto", "en", "fr", "ar"],
        help="report this phone language, like the app (ar: the Arabic OCR pass runs, 0.13.1)",
    )
    args = parser.parse_args()

    token = os.environ.get("API_TOKEN", "")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    secure = args.base.startswith("https")
    ws_base = ("wss" if secure else "ws") + args.base[args.base.index("://") :]
    tls = ssl.create_default_context() if secure else None
    if tls is not None:  # localhost with the mkcert development certificate
        tls.check_hostname = False
        tls.verify_mode = ssl.CERT_NONE

    jpegs = (
        folder_jpegs(args.images)
        if args.images
        else pattern_jpegs(args.width, args.height, args.quality, max(1, round(30 / args.fps)))
    )

    limits = httpx.Limits(keepalive_expiry=2)
    async with httpx.AsyncClient(
        base_url=args.base, verify=False, timeout=30, headers=headers, limits=limits
    ) as client:
        res = await client.post("/api/sessions", json={"label": "publish_stills"})
        res.raise_for_status()
        session_id = res.json()["id"]

        viewer = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        viewer_frames: list[float] = []
        readers: list[asyncio.Task] = []

        @viewer.on("track")
        def on_track(track) -> None:
            async def read() -> None:
                with contextlib.suppress(MediaStreamError):
                    while True:
                        await track.recv()
                        viewer_frames.append(time.monotonic())

            readers.append(asyncio.create_task(read()))

        viewer.addTransceiver("video", direction="recvonly")
        await viewer.setLocalDescription(await viewer.createOffer())
        offer = {"sdp": viewer.localDescription.sdp, "type": viewer.localDescription.type}
        answer = await client.post("/api/stream/watch", json=offer)
        answer.raise_for_status()
        await viewer.setRemoteDescription(RTCSessionDescription(**answer.json()))

        cpu: list[float] = []
        stop = asyncio.Event()

        async def sample_cpu() -> None:
            await client.get("/api/system/status")  # reset the counter window
            while not stop.is_set():
                await asyncio.sleep(3)
                status = (await client.get("/api/system/status")).json()
                cpu.append(status["resources"]["process_cpu_percent"])

        sizes: list[int] = []
        trips: list[float] = []
        to_viewer: list[float] = []
        errors: dict[str, int] = {}
        url = f"{ws_base}/ws/publish?session_id={session_id}"
        async with websockets.connect(
            url, additional_headers=headers, ssl=tls, max_size=None
        ) as ws:
            await ws.send(json.dumps({"type": "hello", "now_ms": int(time.time() * 1000)}))
            print("hello:", await ws.recv())
            if args.language:  # the app reports its settings right after hello
                await ws.send(
                    json.dumps(
                        {"type": "settings", "settings": {"questionLanguage": args.language}}
                    )
                )
            cpu_task = asyncio.create_task(sample_cpu())
            started = time.monotonic()
            next_at = started
            while time.monotonic() - started < args.seconds:
                jpeg = next(jpegs)
                seen_before = len(viewer_frames)
                sent_mono = time.monotonic()
                sent = time.perf_counter()
                await ws.send(struct.pack(">Q", int(time.time() * 1000)) + jpeg)
                reply = json.loads(await ws.recv())  # one at a time: wait for the ack
                trips.append((time.perf_counter() - sent) * 1000)
                if reply["type"] == "ack":
                    sizes.append(len(jpeg))
                else:
                    reason = reply.get("reason", "?")
                    errors[reason] = errors.get(reason, 0) + 1
                next_at += 1 / args.fps
                await asyncio.sleep(max(0.0, next_at - time.monotonic()))
                # Delay from sending this picture to the viewer's next decoded frame.
                if len(viewer_frames) > seen_before:
                    to_viewer.append((viewer_frames[seen_before] - sent_mono) * 1000)
            elapsed = time.monotonic() - started
            stop.set()
            await cpu_task
            state = (await client.get("/api/stream/state")).json()

        # Let the last sample finish, then wait for the enrichment queue to empty (max 90 s).
        await asyncio.sleep(1.0)
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            status = (await client.get("/api/system/status")).json()
            if status["queue_depth"] == 0 and status.get("enrichment_queue_depth", 0) == 0:
                break
            await asyncio.sleep(1.0)
        await asyncio.sleep(4.0)  # the frame that is being enriched right now
        status = (await client.get("/api/system/status")).json()
        listing = (await client.get("/api/frames", params={"session_id": session_id})).json()
        await viewer.close()

    in_window = [t for t in viewer_frames if t >= started]
    source = f"folder {args.images}" if args.images else f"{args.width}x{args.height} pattern"
    print(f"\nsession {session_id}  {source}")
    rate = len(sizes) / elapsed
    print(f"pictures acknowledged: {len(sizes)} in {elapsed:.1f} s = {rate:.2f} per second")
    if sizes:
        print(
            f"JPEG bytes: mean {statistics.mean(sizes):,.0f} "
            f"(min {min(sizes):,}, max {max(sizes):,})"
        )
        print(f"ack round trip ms: median {statistics.median(trips):.1f}, max {max(trips):.1f}")
    print(f"errors: {errors or 'none'}")
    viewer_rate = len(in_window) / elapsed
    print(f"viewer (WebRTC) frames received: {len(in_window)} = {viewer_rate:.2f} per second")
    if cpu:
        print(
            f"backend CPU % of all cores: median {statistics.median(cpu):.1f} "
            f"(min {min(cpu):.1f}, max {max(cpu):.1f}, {len(cpu)} samples)"
        )
    print(
        f"live blur ms: median {state.get('live_blur_ms_median')}, "
        f"p95 {state.get('live_blur_ms_p95')}  "
        f"(privacy filter: {state.get('privacy_filter')}, withheld {state.get('frames_withheld')})"
    )
    print(
        f"capture -> blurred picture ready, ms: median {state.get('view_delay_ms_median')}, "
        f"p95 {state.get('view_delay_ms_p95')}"
    )
    if to_viewer:
        print(
            f"send -> frame decoded by the viewer, ms: median {statistics.median(to_viewer):.0f}, "
            f"p95 {pct(to_viewer, 0.95):.0f}  ({len(to_viewer)} pictures)"
        )
    print(
        f"stored frames for this session: {listing.get('total')}  "
        f"(queue depth {status['queue_depth']})"
    )
    await pipeline_report(session_id, elapsed)


if __name__ == "__main__":
    asyncio.run(main())
