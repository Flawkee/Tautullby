# Tautullby release policy

Every commit that lands on `nightly` or `main` must advance the release version in `tautullby/version.py` and add a matching, nonempty entry at the top of `CHANGELOG.md`. Use the version format and build numbering in [RELEASING.md](RELEASING.md).

Open development pull requests against `nightly`. Promote to `main` only through a pull request from this repository's `nightly` branch. The promotion must carry a newer version and its corresponding notes into production. Run the release metadata check and the normal repository checks before merging.
