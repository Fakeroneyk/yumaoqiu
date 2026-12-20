"""Keep one verified camera sample on its owning thread until revocation."""
import base64
from bisect import bisect_left
from dataclasses import dataclass
from fractions import Fraction
from threading import Condition, Event, Thread

from rl_library import LibraryError


_IDLE = 30
_LIFETIME = 120
_REPLY_TIMEOUT = 15
_REVIEW_LIFETIME = 120


def _ticks(value):
    exact = value * 60000
    if exact.denominator != 1 or not 0 <= exact < 2**63:
        raise LibraryError("INVALID", "format")
    return str(exact.numerator)


@dataclass(frozen=True)
class _Review:
    """Identity only. No sample, source, image or caller-provided time."""
    archive: str
    revision: int
    operation: str
    fingerprint: str
    clip: dict
    expires: float

    def matches(self, req):
        body = req["body"]
        return (req["archive"] == self.archive and req["rev"] == self.revision
                and body["sample"] == self.operation and body["fingerprint"] == self.fingerprint
                and body["clip"] == self.clip)


class _ObservedFrames:
    """A seen frame at start covers every tick from start through its last lookup."""

    def __init__(self):
        self.starts = [0]
        self.ends = {0: 0}
        self.held = 0

    def accepts(self, start, at, width, count):
        # At most 1024 distinct starts per sample, regardless of query count.
        i = bisect_left(self.starts, start)
        new = start not in self.ends
        if new and (len(self.starts) >= count or self.ends[self.starts[i - 1]] >= start):
            return False
        following = i if new else i + 1
        if following < len(self.starts) and at >= self.starts[following]:
            return False
        # Each known held tick excludes one possible start from the remaining
        # timeline. Even disjoint ranges can leave too few places for unseen frames.
        old = self.ends.get(start, start)
        held = self.held + max(0, at - old)
        if width - held < count:
            return False
        if new:
            self.starts.insert(i, start)
        self.ends[start] = max(old, at)
        self.held = held
        return True


class SampleJob:
    """One pipe reader, one worker. Only the worker touches the media context."""

    def __init__(self, db, req, clock):
        self._db = db
        self._clock = clock
        self._operation = req["id"]
        self._archive, self._revision = req["archive"], req["rev"]
        self._fingerprint = req["body"]["fingerprint"]
        self._position = req["body"]["positionMs"]
        self._stop = Event()
        self._changed = Condition()
        self._end = self._idle = None
        self._waiting = self._answer = None
        self._failure = None
        self._done = False
        self._clip = self._review = None
        self._observed = _ObservedFrames()
        self._read = self._first = self._invalid = False
        self.thread = Thread(target=self._run, name="camera-sample")

    def matches(self, req):
        return (req["archive"] == self._archive and req["rev"] == self._revision
                and req["body"]["operation"] == self._operation)

    def state(self, name, **values):
        return dict(values, state=name, operation=self._operation)

    def _expired(self):
        return self._end is not None and self._clock() >= min(self._end, self._idle)

    def _cancelled(self):
        return self._stop.is_set() or self._expired()

    def _cancel(self):
        self._stop.set()
        self._changed.notify_all()

    def cancel(self):
        with self._changed:
            self._review = None
            self._cancel()

    def take_review(self):
        with self._changed:
            if not self._done or self.thread.is_alive():
                return None
            review, self._review = self._review, None
            return review

    def _terminal(self, op):
        if op == "sample.close":
            if (not self._done and not self._stop.is_set() and not self._invalid
                    and self._read and self._first):
                now = self._clock()
                if now < min(self._end, self._idle):
                    self._review = _Review(self._archive, self._revision, self._operation,
                                           self._fingerprint, self._clip, now + _REVIEW_LIFETIME)
            self._cancel()
        elif op == "sample.poll":
            if self._failure and not self._stop.is_set():
                raise LibraryError(*self._failure)
        else:
            raise LibraryError("DENIED", "expired")
        # A closed reply promises the pipe can accept a new job immediately.
        return self.state("closing" if self.thread.is_alive() else "closed")

    def _observe(self, answer):
        # Only count successful handoffs to the pipe reader. Poll also looks up
        # the first frame internally, which is not itself a caller's frame check.
        if answer["state"] == "ready":
            clip = {k: answer[k] for k in ("stream", "startTicks", "stopTicks", "firstPts", "frames")}
            if self._clip is not None and self._clip != clip:
                self._cancel()
                raise LibraryError("INVALID", "format")
            self._clip = clip
        elif self._clip is not None:
            if answer["state"] == "block":
                self._read = True
            elif answer["state"] == "frame":
                # Source ticks are twice as long as preview ticks. Clamp the
                # endpoint to the final in-range tick, allowing held frames
                # only when the remaining duration can fit the other starts.
                width = int(self._clip["stopTicks"]) - int(self._clip["startTicks"])
                frames, ticks = self._clip["frames"], answer["ticks"]
                at = min(ticks // 2, width - 1)
                offset = int(answer["pts"]) - int(self._clip["firstPts"])
                if not (answer["stream"] == self._clip["stream"] and 0 <= ticks <= width * 2
                        and 0 <= offset <= at and (frames > 1 or offset == 0)
                        and offset >= frames - (width - at)
                        and self._observed.accepts(offset, at, width, frames)):
                    self._cancel()
                    raise LibraryError("INVALID", "format")
                self._first |= offset == 0

    def exchange(self, req):
        op = req["op"]
        with self._changed:
            if op == "sample.close" or self._stop.is_set() or self._done:
                return self._terminal(op)
            if self._end is None:
                if op == "sample.poll":
                    return self.state("running")
                raise LibraryError("BUSY", "busy")
            if self._waiting is not None:
                raise LibraryError("BUSY", "busy")
            deadline = self._clock() + _REPLY_TIMEOUT
            self._waiting = (op, req["body"])
            self._changed.notify_all()
            try:
                # A ready predicate can be true even after a late lock reacquisition.
                answered = self._changed.wait_for(self._answered, max(0, deadline - self._clock()))
                now = self._clock()
                if self._stop.is_set():
                    raise LibraryError("DENIED", "cancelled")
                if now >= min(self._end, self._idle):
                    self._cancel()
                    raise LibraryError("DENIED", "expired")
                if not answered or now >= deadline:
                    self._cancel()
                    raise LibraryError("UNAVAILABLE", "timeout")
                if self._failure:
                    raise LibraryError(*self._failure)
                if isinstance(self._answer, LibraryError):
                    # A bad range needn't end playback, but cannot authorize a save.
                    self._invalid = True
                    raise self._answer
                if self._answer is None:
                    raise LibraryError("UNAVAILABLE", "archive")
                self._idle = now + _IDLE
                self._observe(self._answer)
                return self._answer
            finally:
                self._answer = self._waiting = None
                self._changed.notify_all()

    def _answered(self):
        return self._answer is not None or self._done or self._stop.is_set()

    def _execute(self, sample, op, body):
        if op == "sample.poll":
            info = sample.info
            first = sample.frame_at(Fraction())
            if first.fingerprint != self._fingerprint or first.time_base != Fraction(1, 60000):
                raise LibraryError("INVALID", "format")
            return self.state("ready", fingerprint=self._fingerprint, size=info.size, frames=info.frames,
                              stream=first.stream, startTicks=_ticks(info.start), stopTicks=_ticks(info.stop),
                              firstPts=str(first.pts))
        if op == "sample.read":
            offset, count = body["offset"], body["count"]
            data = sample.read(offset, count)
            if len(data) != count:
                raise LibraryError("UNAVAILABLE", "tool")
            return self.state("block", offset=offset, count=count,
                              data=base64.b64encode(data).decode("ascii"))
        if op == "sample.frame":
            ticks = body["ticks"]
            key = sample.frame_at(Fraction(ticks, 120000))
            if key.fingerprint != self._fingerprint or key.time_base != Fraction(1, 60000):
                raise LibraryError("INVALID", "format")
            return self.state("frame", fingerprint=key.fingerprint, stream=key.stream, pts=str(key.pts), ticks=ticks)
        raise LibraryError("INVALID", "invalid")

    def _serve(self, sample):
        with self._changed:
            now = self._clock()
            self._end, self._idle = now + _LIFETIME, now + _IDLE
        while True:
            with self._changed:
                while not self._cancelled():
                    if self._waiting is not None and self._answer is None:
                        break
                    self._changed.wait(max(0, min(self._end, self._idle) - self._clock()))
                if self._cancelled():
                    return
                op, body = self._waiting
            # No condition lock across archive replay, media reads or callbacks.
            try:
                answer = self._execute(sample, op, body)
                # Packing a full block can overlap a commit in a different window.
                # Recheck the owner's read lease after assembly, before handoff.
                _ = sample.info
            except LibraryError as exc:
                if (exc.code, exc.hint) != ("INVALID", "invalid"):
                    raise
                answer = LibraryError("INVALID", "invalid")
            with self._changed:
                if self._cancelled():
                    return
                self._answer = answer
                self._changed.notify_all()
            del answer

    def _run(self):
        failure = None
        released = False
        try:
            from rl_capture import open_sample
            end = self._position == "end"
            position = Fraction() if end else Fraction(self._position, 1000)
            with open_sample(self._db, self._archive, self._revision, self._fingerprint,
                             position, self._cancelled, at_end=end) as sample:
                self._serve(sample)
            released = True
        except Exception as exc:
            # Save fixed tokens only. The caller's normal problem mapper checks
            # the allowlist; never keep the traceback or media in the job.
            failure = getattr(exc, "code", "UNAVAILABLE"), getattr(exc, "hint", "archive")
        finally:
            with self._changed:
                if not released:
                    self._review = None
                self._done = True
                self._failure = ("DENIED", "expired") if self._expired() else failure
                self._changed.notify_all()
