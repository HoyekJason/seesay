"""YOLO-World in its own process, limited to ONE thread (0.13.0).

In the server process YOLO-World shared the torch / OpenMP threads of the live filter's YOLO and
live blur p95 went from 592 to 1572 ms. Here it runs in a child process whose thread pools are
all set to 1 BEFORE torch, OpenCV or NumPy load (OMP / MKL / OpenBLAS environment variables,
then `torch.set_num_threads(1)` and `cv2.setNumThreads(1)`), so it uses an otherwise idle core
instead of the live filter's threads.

Protocol over a multiprocessing Pipe: the parent sends the stored, face-blurred JPEG bytes; the
child decodes them, runs `WorldDetector` and answers with plain tuples
(label, confidence, x, y, w, h) and the image size. Nothing else crosses the boundary.

Fail-soft: if the child dies or does not answer in time, `detect_jpeg` raises (the worker
records a failed `world` step) and the child is restarted on the next call.
"""

import contextlib
import logging
import multiprocessing as mp
import os
import threading
from pathlib import Path
from typing import Any

from app.processing.faces import Box, Detection

logger = logging.getLogger(__name__)

THREAD_VARS = ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS", "NUMEXPR_NUM_THREADS")
START_TIMEOUT_S = 180.0  # loading torch + the model on a busy PC
ANSWER_TIMEOUT_S = 30.0


def _serve(conn, model_path: str, min_confidence: float, imgsz: int) -> None:  # child process
    for name in THREAD_VARS:
        os.environ[name] = "1"
    os.environ["YOLO_OFFLINE"] = "1"
    try:
        import cv2
        import numpy as np
        import torch

        torch.set_num_threads(1)
        with contextlib.suppress(RuntimeError):  # only allowed before any parallel work
            torch.set_num_interop_threads(1)
        cv2.setNumThreads(1)
        from app.processing.world import WorldDetector

        detector = WorldDetector(Path(model_path), min_confidence, imgsz)
        # Importing Ultralytics resets torch's and OpenCV's thread counts: set them again.
        torch.set_num_threads(1)
        cv2.setNumThreads(1)
        detector.detect(np.zeros((360, 640, 3), np.uint8))  # warm up
        torch.set_num_threads(1)
        conn.send(("ready", torch.get_num_threads()))
    except Exception as exc:
        conn.send(("error", f"{type(exc).__name__}: {exc}"))
        return
    while True:
        try:
            jpeg = conn.recv()
        except EOFError:
            return
        if jpeg is None:
            return
        try:
            image = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
            if image is None:
                raise ValueError("stored JPEG cannot be decoded")
            found = detector.detect(image)
            if torch.get_num_threads() != 1:  # never let anything raise it again
                torch.set_num_threads(1)
            height, width = image.shape[:2]
            rows = [(d.label, d.confidence, d.box.x, d.box.y, d.box.w, d.box.h) for d in found]
            conn.send(("ok", rows, (width, height)))
        except Exception as exc:
            conn.send(("error", f"{type(exc).__name__}: {exc}"))


class WorldProcess:
    """Parent side. `detect_jpeg` is blocking: call it from the world worker's thread."""

    def __init__(self, model_path: Path, min_confidence: float, imgsz: int = 640) -> None:
        if not model_path.is_file():
            raise FileNotFoundError(f"YOLO-World model not found: {model_path}")
        self._args = (str(model_path), min_confidence, imgsz)
        self._lock = threading.Lock()
        self._proc: Any = None
        self._conn: Any = None
        self.child_threads: int | None = None
        self._start()

    def _start(self) -> None:
        ctx = mp.get_context("spawn")
        parent, child = ctx.Pipe()
        proc = ctx.Process(target=_serve, args=(child, *self._args), name="yolo-world", daemon=True)
        proc.start()
        child.close()
        waited = 0.0
        while not parent.poll(1.0):  # stop waiting at once if the child died
            waited += 1.0
            if not proc.is_alive():
                raise RuntimeError(f"YOLO-World process exited at start ({proc.exitcode})")
            if waited >= START_TIMEOUT_S:
                proc.kill()
                raise TimeoutError("YOLO-World process did not start in time")
        kind, value = parent.recv()
        if kind != "ready":
            proc.join(timeout=5)
            raise RuntimeError(f"YOLO-World process failed to start: {value}")
        self._proc, self._conn, self.child_threads = proc, parent, value
        logger.info("YOLO-World process started (pid %s, %s thread)", proc.pid, value)

    @property
    def alive(self) -> bool:
        return self._proc is not None and self._proc.is_alive()

    def detect_jpeg(self, jpeg: bytes) -> tuple[list[Detection], tuple[int, int]]:
        with self._lock:
            if not self.alive:
                self.close()
                self._start()  # restart after a crash
            self._conn.send(jpeg)
            if not self._conn.poll(ANSWER_TIMEOUT_S):
                self._kill()
                raise TimeoutError("YOLO-World process did not answer")
            reply = self._conn.recv()
        if reply[0] != "ok":
            raise RuntimeError(reply[1])
        _, rows, size = reply
        detections = [
            Detection(label, conf, Box(x, y, w, h, score=conf)) for label, conf, x, y, w, h in rows
        ]
        return detections, tuple(size)

    def detect(self, image_bgr) -> list[Detection]:
        """Same interface as `WorldDetector.detect` (tests, tools): encodes, then detects."""
        import cv2

        ok, encoded = cv2.imencode(".jpg", image_bgr, [cv2.IMWRITE_JPEG_QUALITY, 95])
        if not ok:
            raise ValueError("JPEG encode failed")
        return self.detect_jpeg(encoded.tobytes())[0]

    def _kill(self) -> None:
        if self._proc is not None:
            self._proc.kill()
            self._proc.join(timeout=5)
        self._proc = None

    def close(self) -> None:
        if self._conn is not None:
            with contextlib.suppress(Exception):
                self._conn.send(None)
            with contextlib.suppress(Exception):
                self._conn.close()
        if self._proc is not None:
            self._proc.join(timeout=5)
            if self._proc.is_alive():
                self._proc.kill()
        self._proc = self._conn = None
