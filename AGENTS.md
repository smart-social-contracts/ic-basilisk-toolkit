# Agent rules

- **Size:** max 103 files and 21,549 lines of code in the whole repo. Files are all files in git. Lines are code and tests, without blank lines, comments, lockfiles and generated files.
- **Tests:** `pytest tests/ --ignore=tests/test_canister` and `./run_linters.sh`. The canister tests are in `.github/workflows/test-ic.yml`.
