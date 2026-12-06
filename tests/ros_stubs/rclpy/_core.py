"""Global state of the rclpy test double."""

import sys

_state = {"initialized": False}
LOG = []  # (level, logger_name, message)
BUS = {}  # topic -> list of subscriptions


class RCLError(RuntimeError):
    pass


class NotInitializedException(RuntimeError):
    pass


def ok(context=None):
    return _state["initialized"]


def init(*, args=None, context=None, domain_id=None, signal_handler_options=None):
    if _state["initialized"]:
        raise RuntimeError("Context.init() must only be called once")
    _state["initialized"] = True
    LOG.clear()
    BUS.clear()


def shutdown(*, context=None, uninstall_handlers=None):
    if not _state["initialized"]:
        raise RCLError("failed to shutdown: rcl_shutdown already called on the given context")
    _state["initialized"] = False


def try_shutdown(*, context=None, uninstall_handlers=None):
    if _state["initialized"]:
        shutdown()


def log(level, name, message):
    LOG.append((level, name, str(message)))
    print(f"[{level}] [{name}]: {message}", file=sys.stderr, flush=True)
