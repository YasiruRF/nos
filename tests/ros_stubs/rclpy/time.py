import time as _time


class Time:
    def __init__(self, *, seconds=0, nanoseconds=0, clock_type=None):
        self.nanoseconds = int(seconds * 1e9) + int(nanoseconds)

    def seconds_nanoseconds(self):
        return divmod(self.nanoseconds, 10**9)


class Clock:
    def now(self):
        return Time(nanoseconds=_time.time_ns())
