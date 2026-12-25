"""TaskManager arms each task once, under CPython with a stand-in ic.

- run() leaves a task alone whose timer is set; it arms again only a task
  that is RUNNING with no timer in this canister (lost at an upgrade).
- A task due on several schedules gets one timer.
- A recurring task gets one timer for its next run, however many schedules
  repeat, and none from a disabled schedule.
"""

import pytest
from ic_python_db import Database, MemoryStorage

from ic_basilisk_toolkit import task_manager as tm
from ic_basilisk_toolkit.entities import Call, Task, TaskSchedule, TaskStep
from ic_basilisk_toolkit.status import TaskStatus

NOW_S = 1_700_000_000


class FakeIc:
    def __init__(self):
        self.timers = []
        self.now_s = NOW_S

    def time(self):
        return self.now_s * 1_000_000_000

    def set_timer(self, delay, callback):
        self.timers.append((delay, callback))
        return len(self.timers)


@pytest.fixture(autouse=True)
def setup(monkeypatch):
    try:
        db = Database.get_instance()
    except Exception:
        db = Database.init(db_storage=MemoryStorage())
    db.clear()
    fake = FakeIc()
    monkeypatch.setattr(tm, "ic", fake)
    monkeypatch.setattr(tm, "_armed", set())
    yield fake
    db.clear()


def _task(name, schedules, steps=1):
    task = Task(name=name)
    for i in range(steps):
        TaskStep(task=task, call=Call(is_async=False), run_next_after=0)
    for kwargs in schedules:
        TaskSchedule(task=task, name=f"{name}-{len(list(task.schedules))}", **kwargs)
    return task


def test_run_twice_arms_a_task_once(setup):
    task = _task("once", [{"run_at": 0, "repeat_every": 60, "last_run_at": 0}])
    tm.TaskManager().run()
    assert len(setup.timers) == 1 and task.status == TaskStatus.RUNNING
    # Its step still runs when run() comes again, after the interval.
    setup.now_s += 61
    tm.TaskManager().run()
    assert len(setup.timers) == 1
    assert task.status == TaskStatus.RUNNING


def test_a_running_task_with_no_timer_is_armed_again(setup):
    """After an upgrade: RUNNING in the database, no timer in this canister."""
    task = _task("lost", [{"run_at": 0, "repeat_every": 60, "last_run_at": 0}])
    task.status = TaskStatus.RUNNING
    task.step_to_execute = 1
    tm.TaskManager().run()
    assert len(setup.timers) == 1
    assert str(task._id) in tm._armed


def test_a_task_due_on_two_schedules_gets_one_timer(setup):
    _task(
        "two",
        [
            {"run_at": 0, "repeat_every": 0, "last_run_at": 0},
            {"run_at": NOW_S - 5, "repeat_every": 0, "last_run_at": 0},
        ],
        steps=2,
    )
    tm.TaskManager().run()
    assert len(setup.timers) == 1


def test_a_recurring_task_gets_one_timer_for_its_next_run(setup):
    task = _task(
        "every",
        [
            {"repeat_every": 60, "last_run_at": NOW_S - 60},
            {"repeat_every": 30, "last_run_at": NOW_S - 30},
            {"repeat_every": 10, "disabled": True},
        ],
    )
    task.status = TaskStatus.RUNNING
    task.step_to_execute = 1
    tm._check_and_schedule_next_step(task)
    assert len(setup.timers) == 1
    assert setup.timers[0][0] == 60
    assert task.status == TaskStatus.RUNNING and task.step_to_execute == 1


def test_only_disabled_repeats_completes_the_task(setup):
    task = _task("off", [{"repeat_every": 10, "disabled": True}])
    tm._armed.add(str(task._id))
    task.status = TaskStatus.RUNNING
    task.step_to_execute = 1
    tm._check_and_schedule_next_step(task)
    assert setup.timers == []
    assert task.status == TaskStatus.COMPLETED
    assert str(task._id) not in tm._armed
