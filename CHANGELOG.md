# Shrinkarr changelog

## Unreleased

### Added

- GitHub Actions runs the Python and JavaScript tests and validates Compose configurations before publishing an image.
- Successful pushes to `dev` publish the development image. Successful pushes to `main` update `latest`. Release tags keep their own versioned images.
- The Docker quick start includes a prebuilt image and instructions for choosing a release.

## v1.0 — 2026-12-18

First public release for Linux and Docker Compose. The coordinator and workers report version 1.0.0 and use worker protocol 1.

- Scan folders, filter movies and episodes by resolution, codec and bitrate, and estimate potential savings.
- Preview clips, compare them with the source, and choose CPU or GPU encoding profiles.
- Share a queue across machines and reuse sampled settings for compatible episodes.
- Review playback warnings at the affected timestamps. Optionally request and verify replacements with Sonarr or Radarr.
- Set up a local administrator, run the setup wizard and back up configuration in Settings.

### Install and upgrade

Follow the [Linux](README.md#linux-quick-start) or [Docker Compose](README.md#docker-compose-on-linux) instructions. The default setup keeps originals and writes separate copies. Optional online artwork and media integrations require configuration.

Before upgrading an earlier build, let the queue finish and back up the entire data directory. Keep the previous build and its matching data together for [rollback](docs/guide.md#upgrades-and-rollback). An installation without a login will prompt for the [one-time setup code](docs/guide.md#first-sign-in-and-setup).

### Known limitations

Use a trusted network or an SSH tunnel. The built-in server uses HTTP. If a worker disconnects during an automatic run, another compatible worker can retry the job from the beginning. If the coordinator loses power, [review interrupted jobs and restart the queue manually](docs/guide.md#scheduling-and-recovery).
