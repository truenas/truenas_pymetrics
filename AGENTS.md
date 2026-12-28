# Rules for agents

Read `README.md` first. It gives the check commands and points to the documentation.

## Toolchain

- Use Python 3.13 or later.
- The code runs only on Linux. On macOS, run mypy with `--platform linux`.

## Code

- Use only the Python standard library, `truenas_pydisk`, `truenas_pynetif` and
  `truenas_pylibzfs`.
- From 28.0.0-BETA.1 on, never remove or rename a table, a column or a metric
  name. Systems keep their history for years, and other programs use the names.
- Before 28.0.0-BETA.1, fix a name or a shape that is not good. Do not write code
  that keeps older development versions working.
- Keep each file at 500 lines or less. If a file has too many lines, split the code.
- Do not start the name of a module level variable, constant, function or method
  with an underscore.
- Write the name of a module level constant in capitals. A logger and a type alias
  are exceptions.
- Give each module that has public names an `__all__` tuple. Put every name that
  the module defines in it, and every name that other modules import from it.
  Test modules do not need an `__all__` tuple.
- Give each module level variable that is not a string or number constant an
  immutable type. Use a tuple, a frozenset or a MappingProxyType.
- Make each dataclass frozen, slotted and keyword-only.
- Export the public names of each package from its `__init__.py`. Other projects
  import from the package and not from its modules.
- Inside the library, import a name from the module that defines it and not from a
  package `__init__.py`. This prevents import cycles between packages.
- Do not put a docstring at the top of a module.
- Use absolute imports, also in the same package.
- Do not define a function inside another function. This does not apply to tests.
- Use `from __future__ import annotations` in each file. Use `dict`, `list`, `set`
  and `X | None` in annotations.
- Before you rename or remove a public name, search `middleware` for it.

## Tests

- Test the collectors with saved kernel text and not with the live system.
- Before each commit, run `ruff check`, `ruff format --check`, `mypy`,
  `mypy --platform linux` and `pytest`.
- The version in `pyproject.toml` and the version of the first entry in
  `debian/changelog` must be the same. `tests/test_version.py` checks this.

## Documentation

- When you change how a part works, change its file in `docs/` in the same commit.
- Give the reason for each rule that looks strange.

## Writing

Use ASD-STE100 Simplified Technical English and plain English in comments, docstrings, commit messages and documentation.

- Write few comments. Write a comment only for complex logic or a decision
  that is not clear.
- Use plain words.
- Keep each thought in one complete sentence rather than breaking it into
  short sentences or fragments.
- Do not glue separate thoughts into one sentence with commas, colons or
  semicolons.
- Leave out asides and clauses that the reader does not need.
- Do not repeat what the code says. Leave out history and figures from a
  single run.
- Do not use colons, semicolons or em dashes in commit messages and pull
  request descriptions.
