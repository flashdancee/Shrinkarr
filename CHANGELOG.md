# Shrinkarr changelog

## Unreleased

- Fixed probe cancellation hangs on remote workers, immediate sampling abort on FFprobe timeouts, and deleted movie/season folder isolation during queued runs.
- Fixed SMB/CIFS/non-POSIX publication failures on `fchmod`, added `SIGTERM` cleanup on the coordinator, moved 4 MB worker upload disk writes and scrypt password verification off global locks, and added a circuit breaker when a worker fails three distinct files in a row.
- Fixed English audio/subtitle matching for BCP-47 tags (`en`, `en-us`, `en-gb`), skipped unmuxable subtitle codecs in MKV output, tightened `AD` descriptive-track detection to uppercase, fixed Sonarr/Radarr ancestor folder collisions, hardened cgroup/state-file recovery, and added automatic pruning for long-unavailable catalog and health records.
- Fixed frontend search, sorting and double-escaping for titles containing quotes or ampersands, added `401` session-expiry handling and safe JSON parsing across all UI requests, fixed a tab-switch null error in Library Health track loading, removed dead code, and hardened the Docker healthcheck and CI syntax checks.
- Automatic queues retry timed-out FFprobe checks up to twice, preferring another available encoder. Encode probes now have a 90-second timeout. Update workers for timeout reporting and heartbeats during slow probes.
- Individual file failures appear in History and let other jobs continue. Use **Retry failed jobs** to review and requeue eligible files.
- Queue and Dashboard explain why assignments paused. Use **Resume queue** while other encodes are still running. Storage and publication failures pause new assignments.

## v1.2.2 — 2026-12-21

### Highlights since v1.0

- **Library Health** checks metadata, samples playback or decodes entire files. Schedule checks by folder and date, skip unchanged files and review the last 50 runs.
- **Audio review** flags missing or descriptive-only tracks. Listen to individual tracks, request replacements through Sonarr or Radarr and recheck imported files.
- **Quality Lab** compares two to four profiles on the same SDR scenes with VMAF and blind playback.
- **Analytics** shows savings by title, worker and encoder, accounting for archived originals and safety copies.
- **Automation** can scan and queue matching files on a schedule. It starts disabled and lets you preview the rules first.

### Changed in v1.2.2

- Metadata checks dispatch the next file immediately. Updated workers wake when assigned work and probe each health check file once.
- Library Health graphs show rolling 30-second metadata throughput, including time spent waiting for work.
- Limit concurrent health workers per manual, queued or scheduled scan. Existing schedules continue to use all available nodes.

### Upgrading from v1.0

Wait for the queue to finish and back up your data directory. Use Docker Compose on Linux amd64 for the coordinator and workers. The desktop launcher has been removed. Worker protocol 1 still supports ordinary encodes, but update every worker for distributed metadata and sample checks. The first library rescan can take longer while it reads missing audio tags.

## v1.2.1 — 2026-12-21

### Fixed

- Library Health now uses indexed file creation or modification dates when the first discovery date is missing. The preview shows how many files matched each date source.
- Keep each worker’s speed graph visible between files and when a health scan pauses.

## v1.2.0 — 2026-12-21

### Added

- Library Health now has its own opt-in schedule with daily, weekly and monthly checks. Turn it off without losing the rule.
- Choose Metadata, Sample or Deep, filter by indexed folder and date added, skip existing checks, and queue a follow-up scan.
- Track progress, worker speeds, remaining time and the last 50 runs. Older workers still support Deep checks. Update workers for the new scan modes and live speed reporting.

## v1.1.5 — 2026-12-21

### Added

- **Recheck file** in Library Health refreshes a single audio finding, including renamed episodes. Confirmed imports refresh automatically. Background checks also detect manual replacements without a full scan.

## v1.1.4 — 2026-12-21

### Changed

- Replacement requests show a spinner during search and safety copy verification, then a green confirmation when Sonarr or Radarr accepts the request. Unconfirmed requests have a separate warning.

## v1.1.3 — 2026-12-21

### Added

- Library Health shows audio track counts, formats, languages, channel layouts, default tracks and the metadata behind each track label.
- Review audio opens immediately with a loading indicator, track selector for multi-track files, scene shortcuts and a retry option. Switching tracks replays the same scene. Closing the window cancels preview generation.

## v1.1.2 — 2026-12-21

### Added

- Library and Library Health flag descriptive-only audio, missing audio and ambiguous release names. Review the audio, ignore a finding or choose a replacement for eligible MKV files.
- Automation skips flagged files and older entries awaiting a track check by default. The first rescan reads missing audio metadata and can take longer.
- Sonarr and Radarr searches mark possible descriptive releases and list them last. History checks the imported audio tracks after a replacement.
- Container tests verify that track titles, language and the visual impairment flag survive passthrough and AAC conversion.

## v1.1.1 — 2026-12-19

### Fixed

- Replacement checks use timestamps from the archived original when the encoder reported a warning of the same type without a time. Review shows millisecond timestamps and lets you recheck incomplete results without a new download.

## v1.1.0 — 2026-12-19

Worker protocol 1 remains compatible with v1.0 for ordinary encodes. Update all workers for distributed Quality Lab and Library Health checks.

### Added

- Quality Lab compares two to four profiles on the same SDR scenes with VMAF, synchronized playback and blind comparisons.
- Library Health runs read-only checks on idle nodes. Review flagged clips by timestamp and manually search for a replacement for MKV files.
- Analytics tracks size reductions across time, titles, media types, workers and encoders. Estimates account for known archived originals and safety copies.
- Automation adds an optional daily schedule, a preview of matching files, library checks and queue rules. It starts disabled. Automatic starts require separate copies and an empty queue.

- GitHub Actions runs the Python and JavaScript tests and validates Compose configurations before publishing an image.
- Successful pushes to `dev` publish the development image. Successful pushes to `main` update `latest`. Release tags keep their own versioned images.
- The Docker quick start includes a prebuilt image and instructions for choosing a release.

### Changed

- Docker Compose is the supported installation for coordinators and workers. Removed the desktop launcher. The optional Docker worker sleep lock is unchanged.
- The image bundles a dedicated VMAF scorer. Container publishing tests a real six-second comparison.
- Set `JT_PORT` for the published port and `JT_TRUSTED_ORIGINS` for explicit private dashboard URLs. Worker setup flags local-only browser addresses.

### Fixed

- Rescans retain matching files across changes to filesystem identifiers. Ambiguous matches go to **Excluded** for review. Replacement consent never carries over a changed file stamp.
- Scans and automation skip the configured output and archive directories. Workers check sample content and report mount mismatches before encoding.

## v1.0 — 2026-12-18

First public release for Linux and Docker Compose. The coordinator and workers report version 1.0.0 and use worker protocol 1.

- Scan folders, filter movies and episodes by resolution, codec and bitrate, and estimate potential savings.
- Preview clips, compare them with the source, and choose CPU or GPU encoding profiles.
- Share a queue across machines and reuse sampled settings for compatible episodes.
- Review playback warnings at the affected timestamps. Optionally request and verify replacements with Sonarr or Radarr.
- Set up a local administrator, run the setup wizard and back up configuration in Settings.

### Install and upgrade

Follow the [Docker Compose](README.md#docker-compose-on-linux) instructions. The default setup keeps originals and writes separate copies. Optional online artwork and media integrations require configuration.

Before upgrading an earlier build, let the queue finish and back up the entire data directory. Keep the previous build and its matching data together for [rollback](docs/guide.md#upgrades-and-rollback). An installation without a login will prompt for the [one-time setup code](docs/guide.md#first-sign-in-and-setup).

### Known limitations

Use a trusted network or an SSH tunnel. The built-in server uses HTTP. If a worker disconnects during an automatic run, another compatible worker can retry the job from the beginning. If the coordinator loses power, [review interrupted jobs and restart the queue manually](docs/guide.md#scheduling-and-recovery).
