{%- if cookiecutter.__pure_python == 'yes' %}
{%- set interfaces = 'operator, port, parameter, or Python name' %}
{%- elif cookiecutter.__python_bindings == 'yes' %}
{%- set interfaces = 'operator, port, parameter, header, C++ declaration, or Python name' %}
{%- else %}
{%- set interfaces = 'operator, port, parameter, header, or C++ declaration' %}
{%- endif -%}
# Contributing to {{ cookiecutter.project_name }}

Contributions are accepted under this project's {{ cookiecutter._license }} license (see
[LICENSE](LICENSE)). [README.md](README.md) covers setup and [DEVELOPER.md](DEVELOPER.md) covers the
layout and build. Run `holoscan lint` and `holoscan test` before you open a pull request.

## Sign off your commits

Every commit needs a `Signed-off-by` trailer. It certifies the
[Developer Certificate of Origin](https://developercertificate.org/): you wrote the change, or have
the right to submit it under this project's license. Add it with `git commit -s`.

## Commit messages

Follow [Conventional Commits](https://www.conventionalcommits.org/): a `type(scope): summary` line
in the imperative mood, about 72 characters at most, then a body that explains why. Common types are
`feat`, `fix`, `docs`, `test`, `build`, `ci`, and `refactor`.

```text
fix(operators): reject empty input tensors

Signed-off-by: Your Name <your.email@example.com>
```

## Breaking changes and deprecation

A breaking change makes code that worked with the previous release fail to build, fail to run, or
behave differently, for example by renaming or removing an
{{ interfaces }}. Mark it with `!` after the type
(`feat(operators)!: ...`) and a `BREAKING CHANGE:` footer that tells users how to migrate.

Keep a shipped interface working for one release in a deprecated form, then remove it in the next
release:
{% if cookiecutter.__pure_python != 'yes' %}
- **Moved C++ header:** leave a forwarding header at the old path that emits
  `#warning "<old/path.hpp> is deprecated; include <new/path.hpp>"` and includes the new header.
- **Replaced C++ declaration:** keep the old name, marked `[[deprecated("Use NewName instead")]]`,
  and forward it to the replacement.
{%- endif %}
{%- if cookiecutter.__pure_python == 'yes' or cookiecutter.__python_bindings == 'yes' %}
- **Renamed Python name:** resolve the old name in a module-level `__getattr__`
  ([PEP 562](https://peps.python.org/pep-0562/)) that emits a `DeprecationWarning`:

  ```python
  def __getattr__(name):
      if name == "OldName":
          import warnings

          warnings.warn("OldName is deprecated; use NewName", DeprecationWarning, stacklevel=2)
          return NewName
      raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
  ```
{%- endif %}
