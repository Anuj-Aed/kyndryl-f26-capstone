"""One presenter click releases exactly one announced demo step."""
from __future__ import annotations

import secrets
import threading
from uuid import uuid4


class DemoStopped(KeyboardInterrupt):
    """The guided run ended while a step was waiting."""


class StepControl:
    def __init__(self, events, *, workflow="purchase_and_payment"):
        self.workflow = workflow
        self.events = events
        self.token = secrets.token_urlsafe(32)
        self._condition = threading.Condition()
        self._number = 0
        self._revision = 0
        self._pending = None
        self._last = None
        self._phase = 'starting'

    def snapshot(self):
        with self._condition:
            return {'mode': 'manual', 'workflow': self.workflow, 'phase': self._phase, 'token': self.token, 'revision': self._revision,
                    'step': dict(self._pending or self._last) if self._pending or self._last else None}

    def wait(self, *, scenario, role, label, message, kind, receiver=''):
        with self._condition:
            if self._phase in {'complete', 'failed', 'stopped'}:
                raise DemoStopped()
            if self._pending is not None:
                raise RuntimeError('Only one simulation step may wait at a time')
            self._number += 1
            self._revision += 1
            step = {'id': str(uuid4()), 'number': self._number, 'scenario': scenario,
                    'role': role, 'label': label, 'message': message, 'kind': kind,
                    'receiver': receiver}
            self._pending = self._last = step
            self._phase = 'waiting'
            self.events.emit(scenario, 'Demo control', 'PAUSED', label + ': ' + message,
                             step_id=step['id'], step_number=step['number'])
            while self._pending is not None and self._phase == 'waiting':
                self._condition.wait(timeout=0.25)
            if self._phase in {'complete', 'failed', 'stopped'}:
                raise DemoStopped()
            return True

    def continue_step(self, step_id):
        with self._condition:
            if self._phase in {'complete', 'failed', 'stopped'}:
                return 410
            if self._phase != 'waiting' or not self._pending or self._pending['id'] != step_id:
                return 409
            step = self._pending
            self.events.emit(step['scenario'], 'Demo control', 'CONTINUED',
                             'Presenter continued the walkthrough at: ' + step['label'] + '. The companies still check permission before any write.',
                             step_id=step['id'], step_number=step['number'])
            self._pending = None
            self._phase = 'running'
            self._revision += 1
            self._condition.notify_all()
            return 200

    def finish(self, code):
        with self._condition:
            self._revision += 1
            self._phase = 'complete' if code == 0 else ('stopped' if code == 130 else 'failed')
            self._pending = None
            self._condition.notify_all()
