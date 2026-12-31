# Storage

All metrics are in one SQLite file. One process writes it, and any number of processes can read it.

## Sample tables

A collector has up to three tables with the same counters. Its interval decides which ones.

| Interval | Tables |
|----------|--------|
| 5 seconds | `_5s`, `_5m` and `_1h` |
| 60 seconds | `_1m`, `_5m` and `_1h` |
| 300 seconds | `_5m` and `_1h` |

- Each row has the values of one entity, for example a disk, at one time. The primary key is `(ts, entity_id)`, and
  there is no other index, because each index adds writes at each tick.
- `ts` is in epoch seconds and is always a multiple of the interval of the table. A query can thus look up each time
  that it needs and does not have to search.
- The values are the ones of the kernel. The coarse tables have the same totals and no averages, because the difference
  between two totals is exact for any time between them.
- Each value can be null, so that a new column needs no change to old rows. A value that does not fit in a signed 64-bit
  integer is also null, because SQLite cannot store it.

## Shared tables

| Table | Contents |
|-------|----------|
| `entities` | The collector, the key and the name of each entity. Rows are never deleted, because old samples need them. |
| `runs` | The time, the boot ID, the time of the boot and the controller of each start of the daemon. The last run is the one with the highest `id` and not the highest `ts`, because the clock can be wrong. |
| `resets` | The times when the totals of an entity started again. An `entity_id` of 0 means all entities. |

The key of an entity identifies its history. The name is only a label, and it can be old. A disk that is `sda` before a
reboot can be `sdc` after it, so never use the name to find a disk.

## Changes to the schema

From 28.0.0-BETA.1 on, tables and columns are only added and never removed or renamed. Before that, change them when
another shape is better, and delete the database of a test system by hand.

The writer adds what is missing when it opens the database. Each `INSERT` names its columns, so an older version can
still write to the database after a rollback. A reader treats a missing file, table or column as no data.

## Peaks

The `_5m` and `_1h` tables also have the highest rate between two ticks for some values. Without it, a short burst is
not visible in a graph of a month. The peak in a `_1h` row is the highest one of its twelve `_5m` rows.

A peak at a time covers the interval that ends at that time. This is true for a row and also for a point of a query.

## Writes

- All writes go into one transaction, and the daemon commits it each minute. A commit at each tick would write the same
  pages many times.
- `page_size` is set before `journal_mode`. In the other order, a new database gets pages of 4096 bytes without an
  error, and this cannot be changed later.
- `synchronous` is off. ZFS commits the writes of a process in order, so after a power cut the file is as it was a few
  seconds earlier. This is not true on other filesystems, so do not keep the file on one.
- The automatic checkpoint is off, because it would run in the middle of a tick. The daemon runs a checkpoint each 5
  minutes.
- After an SQLite error, the open transaction is gone, and with it the new entities. The writer must then be closed and
  opened again. Otherwise it would use an `entity_id` that does not exist.
- A reader that opens the database while no writer runs leaves an empty `-wal` file and a `-shm` file. The next writer
  uses them and removes them when it closes the database.

## Retention

| Table | Default limit | Most that one pass deletes |
|-------|---------------|----------------------------|
| `_5s` and `_1m` | 7 days | 1 hour of rows |
| `_5m` | 30 days | 6 hours of rows |
| `_1h` and `resets` | 5 years | 1 day of rows |

- The daemon runs a pass each 5 minutes. The limit of a pass keeps it short after a user lowers a limit, and it limits
  the damage when the clock is wrong.
- `resets` has the same limit for a pass as the `_1h` tables. Otherwise a pass with a wrong clock could delete all
  resets and only one day of rows, and graphs would then show false rates.
- Rows from the future are never deleted, because the clock can be wrong at boot.
- SQLite uses the space of deleted rows again, so the file does not grow because of retention, but it also never gets
  smaller. `incremental_vacuum` would raise the writes by 21% to 31% and make reads about 5 times slower.

## Queries

A query has a start, an end and a maximum number of points.

1. Find the first row at or after the start in each table of the collector. Use the finest table whose first row is at
   most 1 hour after the earliest of these. This also works for a new system, for a system that was off for a long time
   and after a limit was raised.
2. Use the smallest step that is a multiple of the interval of the table and gives at most the maximum number of points.
3. When the step is at least the interval of a coarser table that also has the start, use that table and round the step
   up to a multiple of its interval. The rows of these times are the same, but they are much closer together on the
   disk.
4. Look up the rows of each point with the primary key. A scan of the range would read the rows of all entities.

SQLite returns all rows of a statement as one JSON text. Python gives up the GIL for each row that it gets from SQLite.
While another thread of the process is busy, it then waits up to 5 ms for each row, and a large query takes minutes.

A query for a peak uses only the `_5m` or the `_1h` table and reads each row of the range, because a step must not skip
a peak. Each point has the highest peak since the point before it.

A point without a row is null. The result also has the resets of each entity and the times of the failovers, because a
client must not draw a rate across them.

## Expected size

These sizes are for the default limits, with `lz4` and without the parity of raidz.

| System | After 7 days | After 1 year | After 5 years |
|--------|--------------|--------------|---------------|
| 8 disks, 8 threads | 0.2 GB | 0.2 GB | 0.3 GB |
| 60 disks, 64 threads, 5 containers | 1.0 GB | 1.1 GB | 1.5 GB |
| 14 SSDs, 128 threads | 0.8 GB | 0.9 GB | 1.3 GB |
| 1,200 disks, 128 threads, 20 containers | 12 GB | 14 GB | 18 GB |

After 30 days only the `_1h` tables grow.

The table does not include `pool_io` and `vdev_io`. A pool or a vdev needs 1.4 MB after 7 days, 4 MB after 1 year and
10 MB after 5 years. This is 6 GB for 600 mirrors after 5 years. These numbers come from a simulation with the counters
of real pools.

## Page size and record size

These measurements have 1,200 simulated disks with 11 counters. The writes include the parity of raidz.

| Page / record | HDD writes per day | NVMe writes per day |
|---------------|--------------------|---------------------|
| 16K / 16K | 9.1 GB | 11.9 GB |
| 64K / 64K | 8.0 GB | 11.4 GB |
| 16K / 128K | 7.2 GB | 10.9 GB |

Pages of 16K in records of 128K write the least. The dataset must set `recordsize=128K`. Otherwise it can inherit 1M
from the pool, and each point of a query then reads 8 times more data.

## Read times

These are the times for a graph of one disk on a system with 1,200 disks, when no data is in memory. The pools are
raidz1.

| Graph | Table | HDD | NVMe |
|-------|-------|-----|------|
| 24 hours with 2,880 points | `_5s` | 9.4 s | 2.8 s |
| 7 days with 673 points | `_5m` | 1.2 s | 0.5 s |

The rows of one tick are together in the file, because each tick is then one write in one place. A graph of one disk
needs one row from each of many ticks. With 1,200 disks, the ticks are so far apart that a hard disk must seek for each
point. Rows in the order of the disks would make such a graph fast, but each commit would then write to 1,200 places.

Most graphs are faster than this. New rows stay in the ARC, and the first graph then needs 0.6 s on the HDD system. More
connections at the same time do not help much, because all disks of a raidz group seek together.

`python3 -m tests.benchmark_store` measures the writes and the reads with all counters of a disk.
