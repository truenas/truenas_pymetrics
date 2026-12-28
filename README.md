# truenas_pymetrics

Records system metrics on TrueNAS, such as disk, network and CPU use, and keeps their history.

It runs only on TrueNAS. It uses the Python standard library and the TrueNAS libraries `truenas_pydisk`,
`truenas_pynetif` and `truenas_pylibzfs`.

## Documentation

The files in `docs/` explain how each part works and why. The file of a part is added together with its code.

## Checks

```sh
ruff check
ruff format --check
mypy
mypy --platform linux
pytest
```

`truenas_pylibzfs` only builds with the ZFS of TrueNAS. The tests use the replacement in `tests/fakes/`. For mypy, copy
the directory `stubs` of that library into the site packages as `truenas_pylibzfs`, as `tests.yml` does.

## License

LGPL-3.0-or-later. See `LICENSE`.
