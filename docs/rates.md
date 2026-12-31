# Rates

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
