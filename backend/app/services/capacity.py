"""Bound active work AND waiting requests. One gate per ASGI worker."""
import asyncio
from fastapi import HTTPException
from starlette.concurrency import run_in_threadpool


def unavailable(message="Prediction temporarily unavailable. Try again shortly."):
    return HTTPException(503, message, headers={"Retry-After": "2", "Cache-Control": "no-store"})


class PredictionGate:
    def __init__(self, workers, waiting, queue_timeout, execution_timeout):
        if workers < 1 or waiting < 0 or min(queue_timeout, execution_timeout) <= 0:
            raise ValueError("Invalid prediction capacity")
        self.slots = asyncio.BoundedSemaphore(workers)
        self.limit = workers + waiting
        self.queue_timeout = queue_timeout
        self.execution_timeout = execution_timeout
        self.pending = 0
        self.running = set()

    def finished(self, task):
        self.running.discard(task)
        self.pending -= 1
        self.slots.release()
        if not task.cancelled():
            task.exception()  # Observe late failures even after a client disconnected.

    async def run(self, operation, *args, **kwargs):
        if self.pending >= self.limit:
            raise unavailable("Prediction capacity reached. Please retry shortly.")
        self.pending += 1
        try:
            async with asyncio.timeout(self.queue_timeout):
                await self.slots.acquire()
        except TimeoutError:
            self.pending -= 1
            raise unavailable("Prediction queue is busy. Please retry shortly.") from None
        except BaseException:
            self.pending -= 1
            raise

        # A timeout stops waiting, not the native model thread. Never recycle
        # its slot until the background task has actually finished.
        task = asyncio.create_task(run_in_threadpool(operation, *args, **kwargs))
        self.running.add(task)
        task.add_done_callback(self.finished)
        try:
            async with asyncio.timeout(self.execution_timeout):
                return await asyncio.shield(task)
        except TimeoutError:
            raise unavailable("Prediction took too long. Please retry shortly.") from None


def analyze(features, *, manual_review=False):
    from copy import copy
    from app.ml.loan_advisor import get_advisor
    # Weights are shared, per-request explanation state is not.
    result = copy(get_advisor()).analyze(features)
    if manual_review:
        result.update(decision="PENDING_REVIEW", decision_reason="Requires independent lender assessment.",
                      kyc_required=False, next_steps=["Request a lender assessment."])
    return result
