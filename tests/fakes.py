"""Offline scripted consent and one-turn provider."""
from contextlib import contextmanager
import json
from pathlib import Path
from threading import Event

from crossreview.acp import Reply
from crossreview.contracts import Blocked
from crossreview.provider import MODEL, PROVIDER, ProviderStatus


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
