"""Offline scripted consent and one-turn provider."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
import json
from pathlib import Path
import sqlite3
from threading import Event
from time import monotonic, sleep

from crossreview.acp import Reply
from crossreview.contracts import Blocked
from crossreview.provider import MODEL, PROVIDER, ProviderStatus


def cancel_while_reader_blocks(path, cancel, write, *args, **kwargs):
    """Cancel only once SQLite is waiting for our reader to release its shared lock."""
    query = "SELECT count(*) FROM sqlite_schema"
    with ThreadPoolExecutor(max_workers=1) as pool:
        with closing(sqlite3.connect(path)) as reader, closing(sqlite3.connect(path, timeout=0)) as probe:
            reader.execute("BEGIN")
            reader.execute(query).fetchone()
            future = pool.submit(write, *args, **kwargs)
            deadline = monotonic() + 4
            # A pending exclusive lock prevents new readers, even before COMMIT.
            while not future.done() and monotonic() < deadline:
                try:
                    probe.execute(query).fetchone()
                except sqlite3.OperationalError as error:
                    if error.sqlite_errorcode != sqlite3.SQLITE_BUSY:
                        raise
                    cancel.set()
                    break
                sleep(0.001)
            else:
                raise AssertionError('writer did not wait for reader')
        return future.result(5)


class Decisions:
    def __init__(self, *answers):
        self.forms = []
        self.answers = iter(answers)

    def __call__(self, challenge):
        self.forms.append(challenge)
        return next(self.answers)


class Provider:
    def __init__(self):
        self.status = ProviderStatus(PROVIDER, 'test-account', MODEL, '1.0.0', True, ())
        replies = json.loads(Path(__file__).with_name('fixtures').joinpath('replies.json').read_text())
        self.text = json.dumps(replies['ordinary']['negative']['body']).replace('src.py', 'file.txt')
        self.prompt_count = 0
        self.exit_status = 0
        self.stop = Event()
        self.started = Event()
        self.silent = False
        self.read = self.allowed = False
        self.read_started = Event()
        self.before_prompt = self.before_return = lambda: None

    @property
    def terminated(self):
        return self.stop.is_set()

    def inspect_provider(self):
        return self.status

    @contextmanager
    def launch(self, root, destination, authorized):
        if not authorized():
            raise Blocked('authorization_withdrawn')
        yield self

    def shutdown(self):
        self.stop.set()

    def run_turn(self, process, destination, package, authorized, mark_submitted, **kwargs):
        self.before_prompt()
        if not authorized() or not mark_submitted() or not authorized():
            raise Blocked('authorization_withdrawn')
        self.prompt_count += 1
        self.started.set()
        if self.read:
            self.read_started.set()
            self.stop.wait(5)
            self.allowed = authorized()
        if self.silent and not self.stop.wait(5):
            raise TimeoutError('secret stderr')
        self.before_return()
        return Reply(self.text, MODEL, 'end_turn')
