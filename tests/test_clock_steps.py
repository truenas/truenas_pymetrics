from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from tests.machine import Machine
from tests.specs import T0


@pytest.fixture
def machine(path: Path) -> Machine:
    return Machine(path, T0 + 1000)


def test_ticks_are_multiples_of_5_seconds(machine: Machine) -> None:
    clock = machine.daemon.clock
    machine.wall = T0 + 2.5
    ticks = [clock.next() for _ in range(3)]
    assert [tick.ts for tick in ticks if tick] == [T0 + 5, T0 + 10, T0 + 15]
    # The work of a tick can take almost 5 seconds
    machine.sleep(4.9)
    tick = clock.next()
    assert tick is not None and (tick.ts, list(tick.missed)) == (T0 + 20, [])
    machine.sleep(12)
    tick = clock.next()
    assert tick is not None and (tick.ts, list(tick.missed)) == (T0 + 35, [T0 + 25, T0 + 30])


def test_a_tick_that_starts_late_is_skipped(machine: Machine, monkeypatch: pytest.MonkeyPatch) -> None:
    clock = machine.daemon.clock
    clock.next()
    sleep, delays = machine.sleep, [1.5]
    monkeypatch.setattr(machine, "sleep", lambda seconds: sleep(seconds + (delays.pop() if delays else 0)))
    tick = clock.next()
    assert tick is not None and len(tick.missed) == 1


def test_a_small_correction_of_the_clock_does_not_repeat_a_tick(machine: Machine) -> None:
    clock = machine.daemon.clock
    first = clock.next()
    machine.wall -= 0.8
    second = clock.next()
    assert first is not None and second is not None
    assert (second.ts - first.ts, second.before_step) == (5, None)


def test_stop_ends_the_wait(machine: Machine) -> None:
    machine.stop_event.set()
    assert machine.daemon.clock.next() is None


def test_a_normal_run_has_all_rates(machine: Machine) -> None:
    machine.run(3600)
    machine.daemon.stop()
    # Two entities with 719 rates of 5 seconds, 59 of 1 minute and 11 of 5 minutes
    assert machine.check_rates() >= 2 * (718 + 58 + 10)


STEPS: dict[str, Callable[[Machine], None]] = {
    "back": lambda machine: setattr(machine, "wall", machine.wall - 700),
    "forward": lambda machine: setattr(machine, "wall", machine.wall + 700),
    "far back": lambda machine: setattr(machine, "wall", machine.wall - 90000),
    "far forward": lambda machine: setattr(machine, "wall", machine.wall + 90000),
    "restart": lambda machine: machine.restart(),
    "kill": lambda machine: machine.restart(kill=True),
    "reboot": lambda machine: machine.restart(reboot=True, off=100),
    "reboot with a slow clock": lambda machine: machine.restart(reboot=True, off=100, wall_change=-900),
    "power cut with a slow clock": lambda machine: machine.restart(kill=True, reboot=True, wall_change=-900),
    "stopped while the clock goes forward": lambda machine: machine.restart(wall_change=600),
    "killed while the clock goes forward": lambda machine: machine.restart(kill=True, wall_change=600),
    "stopped while the clock goes back": lambda machine: machine.restart(wall_change=-600),
    "tick skipped": lambda machine: machine.sleep(17),
}


@pytest.mark.parametrize("second", STEPS)
@pytest.mark.parametrize("first", STEPS)
def test_no_clock_step_gives_a_false_rate(machine: Machine, first: str, second: str) -> None:
    machine.run(1500)
    for step in (first, second):
        STEPS[step](machine)
        machine.run(333)
        machine.check_rates()
    machine.run(1500)
    machine.daemon.stop()
    assert machine.check_rates() > 700


@pytest.mark.parametrize("case", ["collector fails", "entity is gone", "tick skipped"])
def test_old_rows_do_not_stay_between_new_ones(machine: Machine, case: str) -> None:
    machine.run(1500)
    machine.wall -= 900
    machine.run(200)
    if case == "entity is gone":
        machine.entities.remove("b")
        machine.run(200)
        machine.entities.append("b")
    elif case == "tick skipped":
        machine.sleep(23)
    else:

        def fail() -> None:
            raise OSError("broken")

        machine.hooks["fast"] = fail
        machine.run(200)
        del machine.hooks["fast"]
    machine.run(100)
    machine.check_rates()
    machine.run(1500)
    machine.daemon.stop()
    machine.check_rates()
