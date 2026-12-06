from enum import IntEnum


class ReliabilityPolicy(IntEnum):
    SYSTEM_DEFAULT = 0
    RELIABLE = 1
    BEST_EFFORT = 2


class DurabilityPolicy(IntEnum):
    SYSTEM_DEFAULT = 0
    TRANSIENT_LOCAL = 1
    VOLATILE = 2


class HistoryPolicy(IntEnum):
    SYSTEM_DEFAULT = 0
    KEEP_LAST = 1
    KEEP_ALL = 2


class LivelinessPolicy(IntEnum):
    SYSTEM_DEFAULT = 0
    AUTOMATIC = 1
    MANUAL_BY_TOPIC = 3


class QoSProfile:
    def __init__(self, **kwargs):
        allowed = {"history", "depth", "reliability", "durability", "lifespan",
                   "deadline", "liveliness", "liveliness_lease_duration",
                   "avoid_ros_namespace_conventions"}
        unknown = set(kwargs) - allowed
        if unknown:
            raise TypeError(f"Invalid QoSProfile arguments: {sorted(unknown)}")
        if "history" not in kwargs and "depth" not in kwargs:
            raise TypeError("QoSProfile requires either 'history' or 'depth' to be set")
        self.history = kwargs.get("history", HistoryPolicy.KEEP_LAST)
        self.depth = kwargs.get("depth", 0)
        self.reliability = kwargs.get("reliability", ReliabilityPolicy.RELIABLE)
        self.durability = kwargs.get("durability", DurabilityPolicy.VOLATILE)
        for key in ("lifespan", "deadline", "liveliness", "liveliness_lease_duration"):
            setattr(self, key, kwargs.get(key))
