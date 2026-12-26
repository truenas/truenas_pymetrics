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

## License

LGPL-3.0-or-later. See `LICENSE`.
