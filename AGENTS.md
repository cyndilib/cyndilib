# Agent quick start

- Most library code is Cython: `src/cyndilib/*.pyx` implements Python-facing
  modules, and `src/cyndilib/wrapper/*.pxd` declares NDI SDK interfaces.
  SDK headers and binaries are under `src/cyndilib/wrapper/include/` and `bin/`.
- Set up with `uv sync`; use `CYNDILIB_BUILD_PARALLEL=auto uv sync` to
  parallelize extension builds. Rebuild changed extensions with
  `python setup.py build_ext --inplace`.
- Tests live in `tests/`. Compile their Cython helpers with `python build_tests.py`
  after changing helpers or relevant `.pxd` files. For one helper, use its
  absolute path:
  `python -c "import build_tests, os; build_tests.do_cythonize(os.path.abspath('tests/<helper>.pyx'))"`.
  The build supplies `DISTUTILS_*` aliases to helpers that reference them in
  their distutils directives; see existing helpers for examples.
  `build_tests.py --help` still runs the build.
- Run a focused test with `pytest -o addopts='' tests/<test_file>.py -q`;
  the default pytest options enable parallel and doctest collection.
- `cyndilib.get_include()` returns the SDK header directory. Test helpers may
  have `.pyi` files; `stubgen-pyx` can generate them, but check inferred types.
- See `doc/source/development.rst` for fuller build and testing instructions.
