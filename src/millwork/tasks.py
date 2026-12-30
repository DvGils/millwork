"""Tasks: long-running work owned by the session, reported through ``progress()``.

A ``Task`` is an asyncio task wrapped in an object that
is also state: a page renders it like any other value. Sync callables run
in a thread with the session context copied in, so ``progress()`` works
there too; reports marshal onto the loop and schedule a coalesced render.
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import inspect
import logging
import secrets
import threading
from collections.abc import Callable, Iterator
from contextvars import ContextVar, copy_context
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, GetCoreSchemaHandler
from pydantic_core import core_schema

from millwork.context import says_whose

if TYPE_CHECKING:
    from millwork.scope import Timer
    from millwork.session import Session

log = logging.getLogger("millwork.tasks")

Status = Literal["pending", "running", "done", "failed", "cancelled"]
StepStatus = Literal["pending", "running", "done", "failed", "cancelled", "skipped"]
MAX_STEP_LINES = 200


class Cancelled(Exception):
    """Raised inside sync work by ``progress().check()`` after ``task.cancel()``."""


class Failed(Exception):
    """Raised by the work of a task to end it as failed, with what went
    wrong in words for the person. It is for a failure the app expected,
    such as a file that is not what it should be, and the log has one line
    for it."""


class TaskError(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: str
    message: str


class Step(BaseModel):
    """One step of ``ui.Steps(items=)``, and of a task's ``steps``. Its
    ``children`` are the steps under it, and ``lines`` what it logged."""

    model_config = ConfigDict(extra="forbid")

    id: str
    label: str
    status: StepStatus = "pending"
    note: str | None = None
    lines: list[str] = Field(default_factory=list)
    children: list[Step] = Field(default_factory=list)
    started_at: dt.datetime | None = None
    finished_at: dt.datetime | None = None


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


class Task[T]:
    """What ``s.task()`` returns. Serialises to a snapshot the page can render."""

    def __init__(self, session: Session[Any], label: str, key: str | None, quiet: bool) -> None:
        self.id = secrets.token_urlsafe(8)
        self.key = key
        self.label = label
        self.status: Status = "pending"
        self.progress: float | None = None
        self.message: str | None = None
        self.steps: list[Step] = []
        self.started_at: dt.datetime | None = None
        self.finished_at: dt.datetime | None = None
        self.error: TaskError | None = None
        # Whether the words of the error are for the person: what the work
        # raised as ``Failed``, and the task's own for work that ran out of
        # its time.
        self._said_why = False
        self.quiet = quiet

        self._session = session
        self._result: T | None = None
        self._future: asyncio.Future[T] = session._loop.create_future()
        self._observed = False
        # Someone is awaiting the task, and gets what it raises.
        self._awaited = False
        self._cancel_flag = threading.Event()
        # While it waits to start: the timer, and the work it will run.
        self._timer: Timer | None = None
        self._waiting: Any = None
        self._child: asyncio.Task[Any] | None = None
        self._on_done: Callable[..., Any] | None = None

    @classmethod
    def __get_pydantic_core_schema__(
        cls, source: Any, handler: GetCoreSchemaHandler
    ) -> core_schema.CoreSchema:
        """A field typed ``mw.Task | None`` holds the task itself; a JSON dump
        of the model gets the snapshot the page renders."""
        return core_schema.is_instance_schema(
            cls,
            serialization=core_schema.plain_serializer_function_ser_schema(
                lambda task: task.__millwork_wire__(), when_used="json"
            ),
        )

    # ------------------------------------------------------------- reading

    @property
    def done(self) -> bool:
        """Finished, one way or another: done, failed or cancelled."""
        return self.status in ("done", "failed", "cancelled")

    @property
    def ok(self) -> bool:
        """Finished with a result."""
        return self.status == "done"

    @property
    def result(self) -> T:
        """What the work returned; raises unless ``ok``."""
        if not self.ok:
            raise RuntimeError(f"task {self.label!r} is {self.status}")
        return self._result  # type: ignore[return-value]

    @property
    def cancelled(self) -> bool:
        """Whether ``cancel()`` was called; the work sees it through ``progress().check()``."""
        return self._cancel_flag.is_set()

    @property
    def future(self) -> asyncio.Future[T]:
        self._observed = True
        return self._future

    def __await__(self) -> Any:
        """Awaiting from a handler lets renders through (the handler lends its turn)."""
        self._observed = True
        self._awaited = True
        return self._session.wait_for_task(self).__await__()

    async def _in_thread(self, fn: Callable[[], Any]) -> Any:
        """Run the work in a thread. In debug mode, state that changed while
        no code of the app began on the loop, and none went on after a wait
        of the session's, was changed by the thread, which is the one thing
        a sync task may not do. Code that was running already and writes
        after a wait of its own is not told apart from the thread."""
        session = self._session
        watch = session.app.debug
        before = _snapshot(session.state) if watch else None
        runs = session._runs
        reporter = _reporter.get()
        try:
            result = await asyncio.to_thread(fn)
        except Exception:
            # What the work reported before it raised is part of how the
            # task ended, the step it failed in most of all.
            if reporter is not None:
                await reporter.drain()
            raise
        if reporter is not None:
            await reporter.drain()
        if watch and before is not None and runs == session._runs:
            if _snapshot(session.state) != before:
                session.warn(
                    f"thread-state:{self.label}",
                    f"task {self.label} changed session state from its thread; report "
                    "through progress() and return a result instead",
                )
        return result

    def __millwork_wire__(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "key": self.key,
            "label": self.label,
            "status": self.status,
            "progress": self.progress,
            "message": self.message,
            "steps": [s.model_dump(mode="json") for s in self.steps],
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
            "error": shown.model_dump() if (shown := self._error_shown()) else None,
        }

    def _error_shown(self) -> TaskError | None:
        """The error as the person gets it, on the page and in a toast. The
        words of ``Failed`` are meant for them, and those for work that ran
        out of its time are the task's own. The words of any other
        exception are for whoever runs the app: they can name a table, a
        host or a path. The person gets the theme's own line for those, and
        the log has the rest. In debug mode the person is the developer,
        and gets the words."""
        if self.error is None or self._said_why or self._session.app.debug:
            return self.error
        return TaskError(type="Error", message=self._session.text("something_went_wrong"))

    # ------------------------------------------------------------- control

    def cancel(self) -> None:
        """Stop the work; what it already wrote stays."""
        if self.done:
            return
        self._cancel_flag.set()
        if self.status == "pending":
            # Not started yet: there is nothing to stop but the wait.
            if self._timer is not None:
                self._timer.cancel()
            self._never_ran()
        elif self._child is not None:
            self._child.cancel()

    # ------------------------------------------------------------- internals

    def _begin(
        self,
        work: Any,
        args: tuple[Any, ...],
        kwargs: dict[str, Any],
        timeout: float | None,
        delay: float | None,
    ) -> None:
        """Start the work in the session's scope, now or after ``delay``. On
        a session that is over the scope starts nothing, and the task ends
        as cancelled there and then."""
        self._waiting = work
        if self._session.over:
            self._never_ran()
        elif delay:
            self._timer = self._session.scope.later(
                delay, self._start, work, args, kwargs, timeout, dropped=self._never_ran
            )
        else:
            self._start(work, args, kwargs, timeout)

    def _start(
        self, work: Any, args: tuple[Any, ...], kwargs: dict[str, Any], timeout: float | None
    ) -> None:
        self._timer = None
        self.status = "running"
        self.started_at = _now()
        self._child = self._session.scope.start(
            self._run(work, args, kwargs, timeout),
            f"task {self.label}",
            done=lambda _: self._never_ran(),
        )
        self._session.refresh()

    def _never_ran(self) -> None:
        """A task that was dropped before it started, or cancelled in the
        moment it was started, never gets to run a line, so nothing in it can
        say that it ended. It is said here: the task is cancelled, and whoever
        waits on it hears so."""
        work, self._waiting, self._timer = self._waiting, None, None
        if self.done:
            return
        if inspect.iscoroutine(work):
            work.close()
        self._cancel_flag.set()
        self._finish("cancelled")

    async def _run(  # noqa: ASYNC109
        self, work: Any, args: tuple[Any, ...], kwargs: dict[str, Any], timeout: float | None
    ) -> None:
        from millwork import context

        token = context.bind(self._session)
        reporter_token = _reporter.set(Reporter(self))
        # The time the work has, when it has one.
        limit = asyncio.timeout(timeout) if timeout else None
        try:
            coro: Any
            if inspect.iscoroutine(work):
                self._session._code_runs()
                coro = work
            elif inspect.iscoroutinefunction(work):
                self._session._code_runs()
                coro = work(*args, **kwargs)
            elif callable(work):
                coro = self._in_thread(_in_context(copy_context(), work, *args, **kwargs))
            else:
                raise TypeError(
                    f"task work is a coroutine or a callable, not {type(work).__name__}"
                )
            async with limit or contextlib.nullcontext():
                result = await coro
                if inspect.iscoroutine(result):
                    # A plain function that hands over an async one's work, as
                    # `lambda: work(s)` does. That is the work.
                    self._session._code_runs()
                    result = await result
        except asyncio.CancelledError:
            # However the cancellation came, work in a thread is told too.
            self._cancel_flag.set()
            self._finish("cancelled")
            raise
        except Cancelled:
            self._finish("cancelled")
            return
        except TimeoutError as exc:
            if limit is None or not limit.expired():
                # The work's own, from a wait or a socket inside it.
                self._fail(exc)
                return
            # A worker thread cannot be interrupted: the flag makes its next check() stop it.
            self._cancel_flag.set()
            self._fail(TimeoutError(f"task {self.label!r} exceeded {timeout} s"), ours=True)
            return
        except Exception as exc:
            self._fail(exc)
            return
        finally:
            _reporter.reset(reporter_token)
            context.unbind(token)
        self._result = result
        self._finish("done")

    def _fail(self, exc: BaseException, *, ours: bool = False) -> None:
        """End as failed with what was raised. ``ours`` says the words of
        ``exc`` are the task's own and not the work's."""
        if isinstance(exc, Failed):
            # The work ended itself this way, and said why.
            log.info("task %s (%s) failed: %s", self.label, self.id, exc)
        elif self._awaited:
            # Whoever awaits the task gets the exception, to handle it or to
            # let it through, and a handler that lets it through is logged
            # as one that raised. A failure the app expected is no error.
            log.info("task %s (%s) failed: %s: %s", self.label, self.id, type(exc).__name__, exc)
        else:
            log.exception("task %s (%s) failed", self.label, self.id, exc_info=exc)
        self.error = TaskError(type=type(exc).__name__, message=str(exc) or type(exc).__name__)
        self._said_why = ours or isinstance(exc, Failed)
        self._finish("failed", exc)

    def _finish(self, status: Status, exc: BaseException | None = None) -> None:
        if self.done:
            return
        self.status = status
        self.finished_at = _now()
        for step in _walk_steps(self.steps):
            if step.status == "running":
                step.status = (
                    "cancelled"
                    if status == "cancelled"
                    else "failed"
                    if status == "failed"
                    else "done"
                )
                step.finished_at = self.finished_at
        if not self._future.done():
            if status == "done":
                self._future.set_result(self._result)  # type: ignore[arg-type]
            elif status == "cancelled":
                self._future.cancel()
            else:
                self._future.set_exception(
                    exc or RuntimeError(self.error.message if self.error else "failed")
                )
                # The toast is the report for a failure nobody awaits; mark the
                # exception seen so the loop does not log it again at collection.
                self._future.exception()
        if status == "failed" and not self._observed:
            # An unobserved failure is never silent: a toast unless the task is
            # quiet, and a report to whoever listens for failures, the test
            # harness most of all. One the work raised as ``Failed`` is told
            # to the person and is nothing that went wrong in the app.
            if not self.quiet:
                shown = self._error_shown()
                say = self._session.text
                why = shown.message if shown else say("something_went_wrong")
                self._session.toast(
                    say("task_failed", label=self.label, why=why), tone="destructive"
                )
            if not isinstance(exc, Failed):
                self._session._failed(
                    f"the task {self.label!r}",
                    exc or RuntimeError(self.error.message if self.error else "failed"),
                )
        self._session._task_finished(self)


def _in_context(ctx: Any, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Callable[[], Any]:
    return lambda: ctx.run(fn, *args, **kwargs)


def _walk_steps(steps: list[Step]) -> Iterator[Step]:
    for s in steps:
        yield s
        yield from _walk_steps(s.children)


# ------------------------------------------------------------------ the reporter


class Reporter:
    """What ``progress()`` returns inside a task. Every report schedules a render."""

    def __init__(self, task: Task[Any]) -> None:
        self._task = task
        self._loop = task._session._loop
        # Reports handed over from a worker thread and not yet applied on the
        # loop. The loop may resume the task before it runs them, so the task
        # drains them before it finishes.
        self._queued = 0
        self._lock = threading.Lock()

    def _touch(self, fn: Callable[[], None]) -> None:
        """Run a mutation on the loop thread, then render. Safe from a worker thread.

        A report that arrives after the task ended (a thread running on past a
        timeout or a cancel) changes nothing.
        """
        try:
            on_loop = asyncio.get_running_loop() is self._loop
        except RuntimeError:
            on_loop = False
        if on_loop:
            if self._task.done:
                return
            fn()
            self._task._session.refresh()
        else:
            with self._lock:
                self._queued += 1
            self._loop.call_soon_threadsafe(self._handed_over, fn)

    def _handed_over(self, fn: Callable[[], None]) -> None:
        with self._lock:
            self._queued -= 1
        self._touch(fn)

    async def drain(self) -> None:
        """Wait until every report a thread handed over has been applied."""
        while True:
            with self._lock:
                pending = self._queued
            if not pending:
                return
            await asyncio.sleep(0)

    def set(self, value: float | None = None, message: str | None = None) -> None:
        """How far along, 0 to 1, and the line shown under the bar."""

        def apply() -> None:
            if value is not None:
                self._task.progress = max(0.0, min(1.0, float(value)))
            if message is not None:
                self._task.message = message

        self._touch(apply)

    def log(self, line: str) -> None:
        """A line of output. It goes under the step that is open, which keeps
        the last two hundred, or under the bar when no step is."""
        stack = _steps.get()
        current = stack[-1] if stack else None

        def apply() -> None:
            if current is not None:
                current.lines.append(line)
                del current.lines[:-MAX_STEP_LINES]
            else:
                self._task.message = line

        self._touch(apply)

    def check(self) -> None:
        """Raise ``Cancelled`` after ``task.cancel()``; sync work calls this at sensible points."""
        if self._task.cancelled:
            raise Cancelled(self._task.label)

    def plan(self, labels: list[str]) -> None:
        """Declare steps ahead; ``step(label)`` then opens the one with that label."""
        stack = _steps.get()
        parent = stack[-1].children if stack else self._task.steps

        def apply() -> None:
            for label in labels:
                if not any(s.label == label for s in parent):
                    parent.append(Step(id=secrets.token_urlsafe(6), label=label))

        self._touch(apply)

    @contextlib.contextmanager
    def step(self, label: str) -> Iterator[StepHandle]:
        """``with p.step("Fetch") as step:`` runs the step; it is done when the
        block ends, failed when it raises, and ``step.note()`` adds a line."""
        # The open steps live in a context variable, not on the reporter: work run
        # in parallel under one step (asyncio.gather, a thread) each sees its own
        # branch, so sibling steps never nest into each other.
        stack = _steps.get()
        parent = stack[-1].children if stack else self._task.steps
        step = Step(id=secrets.token_urlsafe(6), label=label)

        def open_() -> None:
            # Mutations are applied in order on the loop, so a planned placeholder
            # with this label (if any) is visible here and is taken over.
            planned = next((s for s in parent if s.label == label and s.status == "pending"), None)
            if planned is not None:
                parent[parent.index(planned)] = step
            else:
                parent.append(step)
            step.status = "running"
            step.started_at = _now()

        self._touch(open_)
        token = _steps.set((*stack, step))
        try:
            yield StepHandle(self, step)
        except BaseException as exc:
            cancelled = isinstance(exc, Cancelled | asyncio.CancelledError)
            self._close(step, "cancelled" if cancelled else "failed")
            raise
        else:
            self._close(step, "done")
        finally:
            _steps.reset(token)

    def _close(self, step: Step, status: StepStatus) -> None:
        def apply() -> None:
            step.status = status
            step.finished_at = _now()

        self._touch(apply)

    def callback(self) -> Callable[..., None]:
        """A ``(value, message)`` callable for code that already takes a progress callback."""

        def report(value: float | None = None, message: str | None = None) -> None:
            self.set(value, message)

        return report


class StepHandle:
    def __init__(self, reporter: Reporter, step: Step) -> None:
        self._reporter = reporter
        self._step = step

    def note(self, text: str) -> None:
        """A line under the step, replacing the last one."""
        step = self._step

        def apply() -> None:
            step.note = text

        self._reporter._touch(apply)

    def log(self, line: str) -> None:
        self._reporter.log(line)


class _NoReporter:
    """Outside a task every call does nothing, so library code reports unconditionally."""

    def set(self, value: float | None = None, message: str | None = None) -> None:
        pass

    def log(self, line: str) -> None:
        pass

    def check(self) -> None:
        pass

    def plan(self, labels: list[str]) -> None:
        pass

    @contextlib.contextmanager
    def step(self, label: str) -> Iterator[Any]:
        yield _NoStep()

    def callback(self) -> Callable[..., None]:
        def report(value: float | None = None, message: str | None = None) -> None:
            return None

        return report


class _NoStep:
    def note(self, text: str) -> None:
        pass

    def log(self, line: str) -> None:
        pass


_reporter: ContextVar[Reporter | None] = says_whose(ContextVar("millwork_progress", default=None))
_steps: ContextVar[tuple[Step, ...]] = says_whose(ContextVar("millwork_steps", default=()))
_none = _NoReporter()


def progress() -> Reporter | _NoReporter:
    """The current task's reporter, or a reporter that does nothing."""
    return _reporter.get() or _none


def _snapshot(state: Any) -> Any:
    """A comparable picture of the session state, or None when it cannot be taken."""
    try:
        if hasattr(state, "model_dump"):
            return repr(state.model_dump(mode="python"))
        return repr(state)
    except Exception:
        return None
