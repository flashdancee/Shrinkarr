# Release checklist

## Development and releases

Work directly on `dev`. Record user-visible changes under [Unreleased](../CHANGELOG.md#unreleased) as you go. Before a release, set the software version in `pool.py`, move those notes under a dated version heading and start a new Unreleased section. Keep worker protocol changes separate from software version changes.

Open a pull request from `dev` to `main` when the development build is ready. Review the diff, wait for **Tests and Compose** and finish the integration checks below. Keep `dev` available after merging. Fast-forward it to the merged `main` before starting the next iteration.

GitHub Actions tests pull requests without publishing. On pushes to `dev`, `main` and version tags, passing tests and Compose checks allow the container job to run in the public repository. It checks a fresh install before publishing to GHCR. The [image tags](guide.md#container-images) distinguish the two branches and individual versions.

## Publish a version

1. Use a dated heading such as `## v1.2.2 — 2026-12-21` in the changelog. Include upgrade notes in that section. Update the README and guide examples to match. Preview the notes with `python3 .github/scripts/release_notes.py v1.2.2`, substituting the intended version.
2. Complete the checks below and confirm the image for the exact commit on `main` passed the container workflow. Tag that commit once. Substitute the new version and reviewed commit ID.

```bash
git tag -a vX.Y.Z REVIEWED_COMMIT_ID -m "Shrinkarr vX.Y.Z"
git push origin refs/tags/vX.Y.Z
```

3. Watch [GitHub Actions](https://github.com/flashdancee/Shrinkarr/actions). A version tag triggers tests and checks the tag against `SOFTWARE` and a single dated changelog section. Stable tags also require matching Compose version examples in the README and user guide. After the container tests and GHCR publication succeed, the release job publishes those notes, a tracked source archive and its SHA-256 checksum using the built-in Actions token. Branch pushes only update container channels. No additional connection from a Shrinkarr installation is needed.
4. Verify the [release](https://github.com/flashdancee/Shrinkarr/releases), check the downloads with `sha256sum -c Shrinkarr-vX.Y.Z.tar.gz.sha256` and compare the image digest with the tested commit image. For a transient failure rerun failed jobs. An existing published release is left intact. Inspect any draft and its assets before retrying. Never move a published tag.

For prereleases use a separate tag and changelog entry such as `v1.2.3-rc.1` with `SOFTWARE='1.2.3'`. The release job marks these as prereleases and keeps the previous stable release as Latest.

## Prepare a source snapshot

After UI changes, run `node tests/screenshots.cjs` with Playwright and its Chromium browser installed. It captures the current web interface using fictional data and artwork, without a running coordinator. Review the images in `docs/images/` alongside the README before publishing.

1. Review the tracked paths with `git ls-files`. Review the staged diff,
   documentation screenshots, file metadata, examples and test fixtures.
   Use fictional media, machine labels and network examples.
2. Inspect the revision with a secret scanner and review its findings.
   Include commit authors, messages and previous revisions if publishing
   any existing Git history. Revoke exposed credentials before distribution.
3. Build an archive of the reviewed tree from a clean checkout.

```bash
git status --short
git archive --format=tar.gz --prefix=Shrinkarr/ -o ../shrinkarr-source.tar.gz 'HEAD^{tree}'
tar -tzf ../shrinkarr-source.tar.gz
```

The tree archive omits Git metadata and untracked files. It includes every
tracked file unless marked for export exclusion. Review the extracted
archive again. Never distribute an entire development or runtime directory.

## Test the candidate

- Document the application license. Review rights, notices and source
  distribution requirements for the exact packaged dependencies and assets.
- Set the intended software version in `pool.py`. Check the protocol version
  separately. Document migrations, supported platforms and known issues.
- Run the [test suite](guide.md#tests) in an isolated checkout. Build the
  image from the archive. Test first launch with empty data and a read-only
  media mount, then upgrade and roll back using a disposable copy of state.
- On generated media, compare a preview, make a separate copy, interrupt a
  worker and verify recovery. Exercise archive and replace with a second
  backup. Check the original checksum. Test missing storage and full disks.
- Check the [security notes](../SECURITY.md), private reporting channel and
  default access settings. Verify the image contains no local state.
- Publish a prerelease for independent installs before promoting a stable
  tag. Check anonymous access to the intended release, pull by digest on
  a clean host and verify the displayed build. Publish checksums and a
  change log with rollback instructions.
