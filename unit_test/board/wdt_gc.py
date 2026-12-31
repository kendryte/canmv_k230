"""Run on a test board only: check_gc() ends in a watchdog reset.

A pass is the line "WDT_GC expect reset" followed by the reset. A reset without
that line is a failure too: an exception also leaves the watchdog running.
main checks close() and then GC with auto_close=False; run check_gc(True) from
the REPL after the reset for the default.

Soft reboot, by hand from the REPL. Run one of these, then press Ctrl-D at once:
    from machine import WDT; WDT(1, 4, auto_close=False)
        the board must reset within about 5 s of the first line
    from machine import WDT; WDT(1, 4)
        the board must not reset; wait at least 10 s
"""

import gc
import time
from machine import WDT

TIMEOUT = 4


def overwrite_stack(depth=30):
    # GC scans the C stack: a stale pointer there would keep the object alive and
    # hide that the driver does not.
    if depth:
        return overwrite_stack(depth - 1)
    return [bytearray(32) for _ in range(200)]


def start_and_forget(auto_close):
    WDT(1, TIMEOUT, auto_close=auto_close).feed()


def check_close(auto_close):
    wdt = WDT(1, TIMEOUT, auto_close=auto_close)
    wdt.close()
    wdt.close()
    try:
        wdt.feed()
    except OSError:
        pass
    else:
        raise AssertionError("fed a closed watchdog")
    time.sleep(TIMEOUT * 2)
    print("WDT_GC close passed, auto_close =", auto_close)


def check_gc(auto_close):
    # The finaliser of a closed object must not close the next one.
    closed = WDT(1, TIMEOUT, auto_close=auto_close)
    closed.close()
    start_and_forget(auto_close)
    del closed
    for _ in range(3):
        overwrite_stack()
        gc.collect()

    try:
        WDT(1, TIMEOUT).close()
    except ValueError as exc:
        assert "already in use" in str(exc)
    else:
        raise AssertionError("GC released the active watchdog")

    print("WDT_GC expect reset, auto_close =", auto_close)
    time.sleep(TIMEOUT * 2)
    raise AssertionError("the watchdog did not reset the board")


if __name__ == "__main__":
    check_close(True)
    check_close(False)
    check_gc(False)
