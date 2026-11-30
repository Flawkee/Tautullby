# Tautullby releases

`nightly` is the staging branch. Every pull request into `nightly` must advance `RELEASE_VERSION` and add a matching, nonempty top entry in `CHANGELOG.md`. Squash the pull request so the resulting commit carries its version and notes. `main` is the production update branch. Promote by merging a pull request from this repository's `nightly` branch after the source, release metadata, and test checks pass. The promotion carries the same version and notes into `main`, where that version must be newer than the current production version. The repository owner performs that merge.

When asked to publish a new version:

1. On `nightly`, use `YYYY.MMDD.BBBB`. Start the four-digit build number at the current hour and minute in the maintainer's timezone. If that number is already used or lower than an existing build that day, increment the day's highest build number.
2. Review every commit since the previous Tautullby version tag. Write concise, user-visible release notes under the top `## YYYY.MMDD.BBBB` heading in [CHANGELOG.md](CHANGELOG.md), replacing the `Unreleased` heading if present. For the first release, summarize changes since the Emby adaptation.
3. Set `RELEASE_VERSION` in [tautullby/version.py](tautullby/version.py) to the same number. Submit the version and notes in the same pull request as the changes to `nightly`.
4. Once the pull request lands on `nightly`, tag the resulting commit as `YYYY.MMDD.BBBB-nightly` and push the tag. The installer workflow publishes it as a GitHub prerelease.
5. For production, merge the checked `nightly` pull request into `main` and tag the resulting production commit as `YYYY.MMDD.BBBB`. The installer workflow publishes a stable GitHub Release with the same notes.

Use **Settings → General → Git Remote / Branch** to select the update channel. Git and source installs can follow new commits on a selected branch. Packaged installs use its GitHub Release or prerelease.

Docker release tags publish to GitHub Container Registry. Set the `DOCKER_USERNAME`, `DOCKER_TOKEN`, and `DOCKER_REPO` repository secrets to mirror them to Docker Hub. `DOCKER_REPO` accepts `namespace/repository` or `namespace`, which uses `tautullby` as the repository name.

To republish Docker images, open **Actions → Publish Docker → Run workflow** and select `nightly` or `main`. A manual run builds the latest release tag on that branch with the current Dockerfile and publishes both Docker tags for that channel.

Installer and Snap workflows build packages for version tags. Use **Run workflow** on a branch to test packaging and download the build artifacts. The installer workflow publishes a release when both package build matrices pass. Set `VT_API_KEY` to enable VirusTotal scans. Set `SNAP_LOGIN` only if you want tagged packages uploaded to the Snap Store.
