# Daemon

The daemon reads the collectors each 5 seconds and writes the values to the database. It is the only writer.

## Ticks

A tick is a multiple of 5 seconds. The daemon reads each collector whose interval is due, writes the rows and commits
them each minute. Each 5 minutes it then deletes old rows and runs a checkpoint.

A tick that starts more than 1 second late is skipped. This is a gap in the graph and not an error, because totals stay
exact over a gap.

## Threads

The main thread reads most collectors and is the only one that uses the database. A collector that can block has its own
thread. The main thread waits at most 1 second for its answer. After that, it does not wait or ask again until the
answer is there, and it throws the late answer away. A driver that hangs thus delays only one tick.

A read that can take many seconds starts early, 1 minute before its row is due. No tick waits for it. The values in the
row are thus up to 1 minute older than its time. When the answer is not there in time, there is no row, and the daemon
does not ask again until the answer is there.

Each exporter also has its own thread. The main thread gives it rows and never waits for it. See `exporters.md`.

All of these are daemon threads, so a stop does not wait for them.

## Resets

A reset is a time when totals started again. The daemon records one in these cases:

| Case | Entities |
|------|----------|
| The boot ID is not the one of the last run. This is also true after a failover. | all |
| The clock stepped, also while the daemon was stopped | all |
| A reset field went down, or the source of the totals changed | this one |
| An entity comes back that was not in the last read. Its totals can be the same as before. | this one |

A restart of the daemon alone is not a reset. An entity of a collector that has only gauges gets no reset of its own.

## Clock steps

The clock stepped when it disagrees with the monotonic clock by more than 1 second. Each run also records the time of
the boot by the clock. Another value within the same boot means that the clock stepped while the daemon was stopped.

After a step back, new rows have the times of old ones. At each tick, the daemon first deletes the old rows of that
time, also for a tick that it skipped and for a collector that failed. Otherwise a client could draw a rate between a
new row and an old one.

Until the new rows reach the newest old one, each commit also has a reset after the last new row. It is in each commit
because the daemon can be killed at any time.

## Configuration

The file is `/etc/truenas_metrics.json`:

```json
{
    "controller": "A",
    "ignore_interfaces": ["ntb0"],
    "keep_fine_days": 7,
    "keep_5m_days": 30,
    "keep_1h_days": 1825,
    "ups_host": "localhost",
    "ups_port": 3493,
    "ups_identifier": "ups",
    "exporters": [
        {
            "type": "graphite",
            "name": "lab",
            "interval": 60,
            "collectors": [],
            "host": "192.0.2.10",
            "port": 2003,
            "prefix": "truenas",
            "namespace": "nas1"
        }
    ]
}
```

`controller` is empty on a system without HA, and `ups_host` is empty on a system without a UPS. `keep_fine_days` is
for the 5 second and the 1 minute rows. `config.py` writes and reads the file, so both sides agree on the format. An
exporter without a list of `collectors` sends all of them.

Each setting must be there. The daemon does not use a default value for a missing one, because a limit that is lower
than the one of the user would delete history.

## Start and stop

- The daemon exits with an error when the configuration is not valid or when the directory of the database is not a
  mount.
- It tells systemd that it is ready before it opens the database. Opening can take long after a crash, and a failover
  waits for the start.
- `SIGTERM` ends the wait for the next tick. The daemon then commits and closes the database.

## Service

The Debian package installs `truenas_metrics.service` and does not enable it. Middleware starts it, because it must run
only on the active controller of a system with HA.

- The service runs as root, because the key of a disk without a serial needs a read of the disk.
- `PrivateDevices` would hide the disks, and `PrivateNetwork` would hide the network interfaces, so do not set them.
- `TimeoutStopSec` is short, because a failover waits for the stop.
- There is no watchdog. When a pool hangs, a process that waits for it cannot be killed, and each restart would add one
  more.

## Failures

| Failure | Behavior |
|---------|----------|
| A collector raises an error | It has no rows at this tick and is opened again at the next one. |
| A write fails, for example on a full pool | The open transaction is lost. The database is opened again at the next tick. |
| The database is damaged | The three files are deleted, and an empty database starts. |
| Old rows cannot be deleted | The recording continues. |
| An exporter cannot send its rows | They wait for the next batch. The recording continues. |
| The main thread hangs for 60 seconds | Python writes the stacks of all threads to the journal one time. |

After a failed write, the daemon must open the database again. SQLite has dropped the whole transaction, which can
include new entities, and a number that was never stored could later belong to another disk.

A full quota on ZFS is an I/O error and not damage, so only `SQLITE_CORRUPT` and `SQLITE_NOTADB` delete the database.

The same error is logged again only after an hour. `systemctl status` shows the last tick, the number of skipped ticks,
the slowest collector and the size of the database or its error.
