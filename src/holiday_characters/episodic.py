"""Asynchronous episode summarization shared with the local benchmark."""

import logging
import os
import sqlite3
import threading
import time
from contextlib import contextmanager

import httpx

from holiday_characters.ollama import OllamaClient

SUMMARY_MODEL = "gemma3:4b"
SUMMARY_OPTIONS = {"temperature": 0, "seed": 17, "num_predict": 180}
EPISODE_SIZE = 24
RECENT_WINDOW = 12
SUMMARY_PROMPT = """Summarize the following conversation into a short list of bullet points for future conversational context.

Preserve meaningful details, ongoing activities, and important developments.

Distinguish information about the user from information about other people and fictional character storytelling.

Preserve corrections and uncertainty. Do not present hypothetical events as established facts.

Do not invent information or infer personal details that were not established in the conversation.

Christmas wishes discussed in conversation are not necessarily confirmed Christmas-list entries. The application's authoritative memory records determine actual list membership.

Omit incidental small talk and unnecessary sensitive information.

Return only concise bullet points, with no introduction or conclusion. Aim for 3–6 bullets and no more than approximately 120 words."""


class InferenceCoordinator:
    """Give active character requests priority over starting background inference."""

    def __init__(self):
        self._condition = threading.Condition()
        self._inference_lock = threading.Lock()
        self._interactive = 0
        self._summarizing = False

    @contextmanager
    def interactive(self):
        with self._condition:
            self._interactive += 1
        try:
            with self._inference_lock:
                yield
        finally:
            with self._condition:
                self._interactive -= 1
                self._condition.notify_all()

    def begin_summary(self, stop_event):
        with self._condition:
            if self._interactive or stop_event.is_set():
                return False
            self._summarizing = True
        self._inference_lock.acquire()
        if stop_event.is_set():
            self._inference_lock.release()
            with self._condition:
                self._summarizing = False
                self._condition.notify_all()
            return False
        return True

    def end_summary(self):
        self._inference_lock.release()
        with self._condition:
            self._summarizing = False
            self._condition.notify_all()


INFERENCE_COORDINATOR = InferenceCoordinator()


def enabled():
    return os.getenv("EPISODIC_MEMORY_ENABLED", "true").strip().lower() not in {
        "0",
        "false",
        "no",
        "off",
    }


class EpisodeWorker:
    """One lightweight poller; episode ranges are discovered from SQLite."""

    def __init__(self, store, client, interval=60, coordinator=None, logger=None):
        self.store = store
        self.client = client
        self.interval = interval
        self.coordinator = coordinator or INFERENCE_COORDINATOR
        self.logger = logger or logging.getLogger(__name__)
        self.stop_event = threading.Event()
        self._thread = None
        self._last_failure = {}

    def start(self):
        if self._thread and self._thread.is_alive():
            return self
        self._thread = threading.Thread(
            target=self._run, name="episode-worker", daemon=True
        )
        self._thread.start()
        return self

    def stop(self, timeout=None):
        self.stop_event.set()
        if self._thread:
            if timeout is None:
                timeout = float(os.getenv("OLLAMA_TIMEOUT", "120")) + 5
            self._thread.join(timeout)

    def process_one(self):
        now = time.monotonic()
        delayed = {
            conversation_id
            for (conversation_id, _), retry_at in self._last_failure.items()
            if retry_at > now
        }
        episode = self.store.next_eligible_episode(EPISODE_SIZE, RECENT_WINDOW, delayed)
        if not episode:
            return False
        key = (episode["conversation_id"], episode["start_sequence"])
        if not self.coordinator.begin_summary(self.stop_event):
            return False
        try:
            response = self.client.chat(
                [
                    {"role": "system", "content": SUMMARY_PROMPT},
                    {"role": "user", "content": episode["transcript"]},
                ],
                SUMMARY_OPTIONS,
            )
            if not isinstance(response, str):
                raise TypeError("Summary response was not plain text")
            summary = response.strip()
            if not summary or not any(
                line.lstrip().startswith(("-", "•", "*"))
                for line in summary.splitlines()
            ):
                raise ValueError("Summary was empty or not a bullet list")
            self.store.save_episode(
                episode["conversation_id"],
                episode["start_sequence"],
                episode["end_sequence"],
                summary,
                os.getenv("EPISODIC_SUMMARY_MODEL", SUMMARY_MODEL),
                "v1",
            )
            self._last_failure.pop(key, None)
            return True
        except (
            OSError,
            RuntimeError,
            ValueError,
            TypeError,
            KeyError,
            TimeoutError,
            httpx.HTTPError,
            sqlite3.Error,
        ) as error:
            self._last_failure[key] = time.monotonic() + max(self.interval, 60)
            self.logger.warning(
                "Episode summarization failed (%s)", type(error).__name__
            )
            return False
        finally:
            self.coordinator.end_summary()

    def _run(self):
        while not self.stop_event.is_set():
            try:
                self.process_one()
            except (
                OSError,
                RuntimeError,
                ValueError,
                TypeError,
                KeyError,
                TimeoutError,
                httpx.HTTPError,
                sqlite3.Error,
            ) as error:
                self.logger.warning(
                    "Episode worker poll failed (%s)", type(error).__name__
                )
            self.stop_event.wait(self.interval)


def shared_worker(store, client):
    """Return the process-wide worker for this persistent store/client pair."""
    key = store.path
    with _worker_lock:
        worker = _workers.get(key)
        if worker is None or (worker._thread and not worker._thread.is_alive()):
            model = os.getenv("EPISODIC_SUMMARY_MODEL", SUMMARY_MODEL)
            summary_client = OllamaClient(
                client.base_url, model, float(os.getenv("OLLAMA_TIMEOUT", "120"))
            )
            worker = EpisodeWorker(
                store,
                summary_client,
                interval=int(os.getenv("EPISODIC_POLL_SECONDS", "60")),
            )
            _workers[key] = worker
        return worker


_worker_lock = threading.Lock()
_workers = {}
