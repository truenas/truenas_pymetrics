# Collectors

A collector reads one source and returns its values. It calculates no rates, and it does not know about the database or
the daemon.

Each size is in bytes. The kernel counts some sizes in sectors of 512 bytes or in KiB, and the collector multiplies
these, which loses nothing. A client then needs no rule for each collector.

## Contract

The module of a collector has a `CollectorSpec` with:

- the name, which is also the start of its table names
- the interval of 5, 60 or 300 seconds
- the fields, each with a kind, a unit and a description. A `total` only goes up until the kernel starts it again, and a
  `gauge` is a value at one moment.
- the peaks, which are the highest rates between two reads
- the reset fields. A lower value in one of them means that the kernel started the totals again.
- the source fields. A change between null and a value in one of them means that the totals now come from another
  counter, which is also a reset.
- `exported_as`, which tells if an exporter uses the key or the name of an entity
- where it runs, which is `main`, `thread` or `early`. A read in the main thread must not block. The other two have
  their own thread, and an early read starts 1 minute before its row is due. See `daemon.md`.
- a class with `open()`, `read()` and `close()`

The interval is not a setting, because it decides the names of the tables and the times that a query looks up.

A new kernel must not stop the recording. A collector ignores values that it does not know and gives null for values
that the kernel does not have.

## How to add a collector

1. Write the module and a test with saved kernel text.
2. Add the `CollectorSpec` to `COLLECTORS` in `collectors/__init__.py`.

The tables and the queries come from the field list and need no change.

## Disk

The source is `/proc/diskstats`, and the entities are the disks from `truenas_pydisk`. The kernel gives the six times in
milliseconds with only 32 bits, and the daemon extends them to 64 bits.

The history of a disk belongs to a key and never to a name such as `sda`, because names can change at each boot and are
different on each controller. The key is the first of these that a disk has:

| Key | Disks |
|-----|-------|
| `{serial_lunid}` or `{serial}` | Almost all disks |
| `{uuid}` of its ZFS partition | A disk without a serial, or one that shares its serial and lunid with another disk, as behind some USB hubs |
| `{devicename}` | A disk that has none of these, or a copy with the same UUID. Its history can continue with another disk after a reboot. |

- `disks.py` gives the key and the current name of each disk. Use it to find a disk, and never the name in the database.
- The identities are read again when the list of devices changes, one minute after that because udev can be late, and
  when a total goes down. The last case is a swap that uses the same name again.
- The UUID needs a read of the disk, which can hang. Each such read has its own thread, and the disk has no row until
  the answer is there.
- The first read waits up to 1 second for the UUIDs and reads the counts after that. The time of a read is its end, so
  counts from before the wait would make the next rate too high.
- After a change, the counts can be from the old disk and the key from the new one, so this disk has no row for one
  tick.

## Network

The entities are physical ports, bonds, bridges and VLANs. Interfaces of containers and virtual machines are left out,
and also the names in the setting `ignore_interfaces`. These are complete names, because `eno1` as a prefix would also
hide `eno10`.

The kernel needs a lock for the answer that a driver can hold for many seconds, so this collector has its own thread.

### RDMA

RDMA traffic does not go through the network stack, so the normal counters of an interface do not have it. The MAC of
the port counts all traffic.

- `rx_bytes`, `tx_bytes`, `rx_packets` and `tx_packets` come from the MAC when the driver gives its counters. The mlx5
  driver does. The counters of the network stack are then in the fields that begin with `stack_`, and the difference is
  about the RDMA traffic.
- The MAC counters come from `get_mac_stats` of `truenas_pynetif`, which needs one register read and about 0.1 ms for
  each port. `ethtool -S` has the same counters, but the driver updates about 20 groups of counters for it, which takes
  1.4 to 3 ms.
- The difference is not exact. The MAC also counts the 4 bytes of the checksum of each frame and the traffic of virtual
  functions.
- When the request for a port fails, the traffic is null. The counters of the stack are much lower, so they would look
  like a reset and then like a large peak.
- The kernel adds up a bond from the counters of the stack. When a member has MAC counters, the collector adds up the
  traffic of the members, and a change of the members is a reset.
- A VLAN or a bridge shows only the traffic of the network stack. RDMA on a VLAN is in the traffic of its port or bond.

## CPU

The source is `/proc/stat`, with one entity for the whole system and one for each thread. There are no reset fields,
because `iowait` can go down.

## Memory

The source is `/proc/meminfo`. The only entity has the key `memory`, and all fields are gauges.

- The names of the fields are the ones of the kernel in lower case, for example `mem_available` for `MemAvailable`.
- The kernel writes `kB` for units of 1,024 bytes. The counts of huge pages have no unit and stay counts.
- `mem_available` does not include the ARC, although ZFS can free most of it. The kernel does not know about this.

## System

The sources are `/proc/loadavg`, `/proc/uptime` and `/proc/stat`. The only entity has the key `system`.

- The load averages are in hundredths, because all values are integers.
- `intr`, `ctxt`, `processes` and `procs_blocked` have the names that they have in `/proc/stat`. `processes` also counts
  threads.
- The kernel adds up `intr` from counts for each CPU, and some of these have only 32 bits. The total goes down by 2^32
  when one of them starts again at zero, so the daemon extends it like the times of a disk.
- `procs_running` is not a field, because it is the same number as `threads_running`.
- There are no reset fields, because the totals start again only at a boot.

## ARC

The source is `/proc/spl/kstat/zfs/arcstats`, which `truenas_pylibzfs` reads. The only entity has the key `arc`.

- The fields have the names of the kernel.
- `meta`, `pd` and `pm` are shares and not sizes. The kernel stores them as a number from 0 to 2^32.
- Some gauges are sums of a count for each CPU. The kernel does not read these counts at the same moment, so a sum can
  be below zero, and the kernel then prints a number near 2^64. The database has null for it.
- `memory_available_bytes` can really be below zero.
- There are no reset fields, because the totals start again only at a boot.

## Pool usage

The values are `used` and `available` of the root dataset of each pool, as `zfs list` shows them. The size of the pool
is not the same, because it includes the parity and the space that ZFS keeps for itself.

- The key is the GUID of the pool, because a pool can get another name when it is imported. Exporters use the name,
  because a user cannot know the GUID.
- ZFS gives no values for a pool whose I/O is suspended. They are null then, and the pool keeps its name.
- The read can wait for the disks of a pool, so it starts early. While it hangs, no pool has a new row.

## Pool I/O

The source is `iostat(extended=True)` of `truenas_pylibzfs`. `pool_io` has the pools, and `vdev_io` has the top-level
vdevs of the kinds data, special, dedup, log and cache. Both have the same fields. They are separate, so that an
exporter can send only the pools, and because an exporter uses the name of a pool and the key of a vdev.

- The key is the GUID. The name of a vdev is `<pool>/<kind>/<vdev>`, for example `tank/log/sdb`. When the vdev is one
  disk, ZFS has only the name or the UUID of its partition, so the collector looks up the name of the disk.
- The totals are the sums of the disks. They have the parity, all copies of a mirror and the I/O of a scrub, so they are
  not what a client wrote. ZFS does not add the cache vdevs to the totals of a pool.
- The fields such as `rd_total_131us` are the latency histograms of ZFS. The number is the lower limit in µs, and the
  limit of the next field is the upper one. The first field has all faster requests, and the last one has all slower
  ones. A client can calculate a percentile for any time range from the changes of these totals, and it is exact to a
  factor of 2.
- `rd_total` and `wr_total` have the time from the queue of ZFS to the end, and `rd_disk` and `wr_disk` have only the
  time in the disk. The difference of the averages is the wait in the queue. This is not true for percentiles.
- ZFS always has 0 for the fragmentation of a pool in this source. The collector calculates it from the data vdevs, as
  ZFS does for `zpool list`. A cache vdev has null.
- The totals of a pool start again when it is imported. The sums also go down when a disk is replaced or removed, which
  is a reset. A new disk starts at 0, so it is not a reset. All totals are reset fields, because the four totals of the
  I/O can go up in the same minute while some buckets go down.
- A vdev that is one disk gets another GUID when it becomes a mirror or when its disk is replaced. Its history then
  starts again with the new key.
- The single disks of a vdev are not here, because the disk collector has them.
- The time of a read grows with the number of disks, so these collectors have their own threads.

## CPU temperature

The source is `/sys/class/hwmon`. The entities have the keys of the CPU collector, so each thread has the temperature of
its core, and `cpu` has the average of all cores. A system without a sensor, such as a virtual machine, has no rows.
`cpu_sensors.py` finds the sensor of each core.

- An Intel chip has a sensor for each core, and the labels have the numbers of the package and of the core.
- An AMD chip has a sensor for each CCD, which is a die with some of the cores. The kernel does not say which cores
  these are. The order of the labels is the order of the core numbers, and the cores of a CCD share their L3 cache. A
  load on one CCD after the other of an EPYC 7513 has shown this.
- The numbers of the CCDs can have gaps. The labels of an EPYC 7513 are `Tccd1`, `Tccd3`, `Tccd5` and `Tccd7`.
- The NUMA node of an AMD chip does not give its package, because it is 0 for the chips of all packages. The order of
  the PCI addresses is the order of the packages.
- Some AMD CPUs have only `Tctl`, and all cores of the package get it. When the CCDs do not fit the L3 caches, `Tctl` is
  used too, because a value of the wrong cores would be worse.
- `Tdie` comes first when a chip has it. The kernel shows it only for CPUs whose `Tctl` is too high.
- The sensors are searched again when a driver loads or when a CPU goes offline.

## Disk temperature

The values come from `read_temperature` of `truenas_pydisk`, and the keys are the ones of the disk collector. A disk
without a sensor has null.

- Each read is a command to the disk. A SATA disk runs it alone, so it waits until the requests before it have ended.
  This is why the interval is 5 minutes, and why `metrics.live` does not have this collector.
- 8 disks are read at the same time. A read that takes longer than 2 seconds makes room for another one, so that disks
  that hang do not stop the others. There are at most 128 threads.
- The read ends after 50 seconds. A disk that has not answered has no row, and it is not read again until it answers.
- A disk that gets another key during the read has no row, because its temperature can be from the old disk.

## Containers

The entities are the running containers, and the key is the UUID of the container. The collector finds them by their
cgroups in `machine.slice`. Virtual machines and apps are not part of it. Not every value in a cgroup is right for a
container on ZFS, so these were compared with programs that do a known amount of work.

- Memory in use is `memory_current` minus `memory_file` plus `memory_shmem`. `memory_current` also has the pages of
  mapped files, which stay there after the program ends, and the kernel frees them when it needs memory. Other tools
  subtract only `inactive_file`, but ZFS keeps all of its pages in `active_file`.
- The kernel adds up `memory_file` and `memory_shmem` with a delay of up to 2 seconds, so the result can be wrong for a
  moment. Data in the ARC belongs to no container.
- `threads` comes from `pids.current`, which counts threads and not processes. It includes `libvirt_lxc`, the process of
  the host that starts the container.
- `disk_rd_bytes` and `disk_rd_ios` come from `io.stat`. They count each read from a disk that is not in the ARC, also for a
  folder of the host in the container.
- `io.stat` also has fields for writes, but these are always 0. ZFS writes in its own threads, and the kernel does not
  know for whom. They are not stored, because a wrong 0 is worse than no value.
- The fields that begin with `dataset_` come from the ZFS counters of the dataset that is the root directory of the
  container. They also count data that is in the ARC. They do not have the I/O of a folder of the host, because other
  programs can use the same dataset. Writes to such a folder are in no field.
- The I/O pressure has the time that waits for reads. It leaves out most of the time that waits for synced writes,
  because ZFS does not mark it as I/O.
- The totals of a cgroup start again with the container. The ones of the dataset continue when it stays mounted.
- The first process of a container has the root directory of the host for a moment, so the first row of a container can
  have null in the fields that begin with `dataset_`.
- The files are opened for each read. Open files would make a read one third faster, but each subscription of
  `metrics.live` would then keep 9 files open for each container, and middleware can have 1,024.
- The search for the dataset of a new container can wait for ZFS, so this collector has its own thread.

## UPS

The source is the server of Network UPS Tools (NUT) at the `ups_host`, `ups_port` and `ups_identifier` of the
configuration. It runs on TrueNAS or on another system that has the UPS. The only entity has the key `ups`, and its name
is the identifier.

- The collector sends `LIST VAR <identifier>` over TCP. This needs no password.
- All fields are gauges. The names are the ones of NUT without the dots, but `ups.load` is `load` and `ups.temperature`
  is `temperature`. Many UPSes have only some of the values, and the others are null.
- There is no row when the server cannot be reached, does not know the UPS or has only old values. This is no error in
  the log, because the service can be stopped and middleware has alerts for a UPS that is lost.
- The server has 0.8 seconds for its answer, which is less than a tick waits. The search for the address of a host name
  has no time limit, so this collector has its own thread.

## Rates

A client calculates each rate from two totals. `rates.py` has the rules, and a client in another language can use the
same test cases.

There is no rate between two points in these cases:

- One of the values is null.
- The second value is lower.
- A reset is after the first point and not after the second one.

A row can be missing, for example after a late tick or a restart of the daemon. A point with a missing row is null, and
in a query over a year it stands for some hours. Do not show it as 0, because that looks like a stop of all traffic:

- For a total, leave out the points that are null and calculate the rate between the points around them. Use this rate
  for each point between them too. It is right, because the difference of two totals is exact for any time.
- For a gauge, use the value of the point before when only one point is missing. Nobody knows the values in a longer
  gap.
- Points before the first value and after the last one stay null.

`rates` and `gauges` in `rates.py` do this for the points of a query.

CPU use is a share and not a rate:

```
busy  = user + nice + system + irq + softirq + steal
total = busy + idle + iowait
share = change of busy / change of total
```

Leave out `guest` and `guest_nice`, because the kernel already counts them in `user` and `nice`. Use the change of
`iowait` also when it is negative, because `idle` goes up by the same amount.

`busy_shares` does this for the points of a query, with the same rules for missing rows and resets.
