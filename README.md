<p align="center">
  <img src="web/assets/mark.svg" width="68" alt="">
</p>

<h1 align="center">Shrinkarr</h1>

<p align="center">
  Find the biggest files in your media library, compare quality, and make smaller copies.
  Pick a quality profile and apply it selectively across your library.
  CPU profiles use Constant Rate Factor (CRF) to keep visual quality consistent as the bitrate varies from scene to scene.
</p>

<p align="center">
  Shrinkarr flags audio and video errors detected during encoding.
  <strong>Library Health</strong> also checks for missing audio and files with only descriptive audio.
  Request replacement episodes and movies through the Sonarr and Radarr APIs.
</p>

<p align="center">
  Run a single Docker container or distribute the work across multiple Docker hosts.
</p>

<p align="center">
  <a href="https://github.com/flashdancee/Shrinkarr/releases/latest"><strong>Latest release</strong></a> ·
  <a href="CHANGELOG.md"><strong>Changelog</strong></a> ·
  <a href="#library-health"><strong>Library Health</strong></a> ·
  <a href="#docker-compose-on-linux"><strong>Docker Compose</strong></a> ·
  <a href="#encoding"><strong>Encoders</strong></a> ·
  <a href="docs/guide.md#encoder-workers"><strong>Encoder workers</strong></a> ·
  <a href="docs/guide.md"><strong>User guide</strong></a> ·
  <a href="docs/guide.md#troubleshooting"><strong>Logs</strong></a>
</p>

[![Shrinkarr dashboard showing storage savings and two simultaneous encodes](docs/images/dashboard.png)](docs/images/dashboard.png)

<p align="center"><em>Two machines encoding from one queue. The screenshots use fictional media and sample statistics. Select any image to enlarge it.</em></p>

| Library | Profiles | Queue |
| :--- | :--- | :--- |
| [![Library sorted by title with estimated savings](docs/images/library.png)](docs/images/library.png) | [![Profile cards and hardware encoder availability](docs/images/profiles.png)](docs/images/profiles.png) | [![Two active workers and three waiting titles](docs/images/queue.png)](docs/images/queue.png) |
| Filter by resolution, bitrate or codec. Expand a show to choose episodes. | Detect hardware and set separate defaults for movies and shows. | Track each encode, combined FPS and estimated finish time. |

## Library Health

Check your library for corruption and unintended audio tracks without re-encoding or changing your files. Run a [read-only check](docs/guide.md#library-health) on demand or schedule idle workers to check recent additions.

- **Find missing or descriptive-only audio.** A Metadata check reads track labels and flags. If the only English track includes audio description, Shrinkarr flags the file for review. A standard English track alongside a descriptive track is fine. [Review audio](docs/guide.md#descriptive-audio) lets you switch tracks and listen to the same scene. Untagged narration can go undetected.
- **Check for playback errors.** Sample checks six short clips per file. Deep decodes the entire video and every audio track. During normal encodes, Shrinkarr also records decoder warnings so you can compare the original and encoded clips near the affected timestamps.
- **Request a replacement.** For eligible MKV files, [choose a release](#replacement-requests) through Sonarr for an episode or Radarr for a movie. Shrinkarr rechecks the imported file. For manual imports, select **Recheck file** to refresh an audio flag.

[![Library Health showing an episode with only descriptive audio and a movie with timestamped video and audio errors](docs/images/library-health.png)](docs/images/library-health.png)

## What's new in [v1.2.2](https://github.com/flashdancee/Shrinkarr/releases/tag/v1.2.2)

Library Health now sends each worker its next metadata check as soon as it finishes a file. Follow each worker’s speed over the last 30 seconds and limit how many workers can read from your NAS at once. [Upgrade the coordinator and workers together](docs/guide.md#upgrades-and-rollback) to use the faster checks across the pool.

## Your first encode

[Create the administrator account](docs/guide.md#first-sign-in-and-setup) with the one-time code from the coordinator. The setup wizard walks you through encoder options and the output location. Reopen it or [back up your configuration](docs/guide.md#configuration-backup-and-restore) in **Settings → Administration**.

**Start with separate copies.** The default Docker configuration mounts your media read-only. Keep the dashboard on loopback because the built-in server uses unencrypted HTTP. Review the [security and privacy notes](SECURITY.md) before enabling LAN access or replacing originals.

1. **Choose a folder.** In Library, select **Browse & scan**. Use **Previously scanned folders** to revisit indexed results.
2. **Queue a title.** Choose a profile, add the title to the queue, and select **Preview**. When the clip is ready, open **Compare → Wipe view** and drag the divider to inspect fine details.
3. **Choose a [queue destination](docs/guide.md#queue-destination).** Separate copies default to `data/output/` on the Docker host. Optional replacement keeps the original in an archive you manage.
4. **Approve the encode.** Follow progress on the dashboard. Check History for the output and archive paths.

[Choose artwork sources](docs/guide.md#optional-artwork) in Settings. Shrinkarr can use TMDB, Jellyfin, video frames, or any combination.

## Compare quality, track savings and automate

- [Quality Lab](docs/guide.md#quality-lab) compares two to four profiles on matching scenes with VMAF and blind playback.
- [Analytics](docs/guide.md#analytics) tracks storage savings and accounts for archived originals.
- [Automation](docs/guide.md#automation) offers scheduled scans and queue rules. It starts disabled.

## Docker Compose on Linux

Docker Compose on Linux amd64 is the supported installation. A CPU is sufficient. Download [compose.yaml](https://raw.githubusercontent.com/flashdancee/Shrinkarr/v1.2.2/compose.yaml) and [compose.registry.yaml](https://raw.githubusercontent.com/flashdancee/Shrinkarr/v1.2.2/compose.registry.yaml) into the same directory, or extract the [v1.2.2 source archive](https://github.com/flashdancee/Shrinkarr/releases/download/v1.2.2/Shrinkarr-v1.2.2.tar.gz). The [public image](https://github.com/flashdancee/Shrinkarr/pkgs/container/shrinkarr) works without a GitHub login. Replace the media path below and run the commands from that directory.

```bash
mkdir -p data
export JT_UID="$(id -u)" JT_GID="$(id -g)"
export JT_MEDIA_PATH=/absolute/path/to/media
export JT_IMAGE=ghcr.io/flashdancee/shrinkarr JT_TAG=v1.2.2
docker compose -f compose.yaml -f compose.registry.yaml up -d --no-build
docker compose -f compose.yaml -f compose.registry.yaml exec transcodes cat /app/data/.lab/setup-code
```

The last command shows the one-time code for a fresh installation. This example pins v1.2.2. Save the variables above in your private Compose `.env` as literal values without `export` to reuse them. The [`latest` image follows successful builds of `main`](docs/guide.md#container-images) and can include changes since the last numbered release. Use `dev` for testing. Keep test data separate. To build from a full source checkout, set the same media path and user IDs and run `docker compose up -d --build` with the base file alone.

Compose mounts media read-only and keeps settings, logs and output under `./data/`. The optional [LAN configuration](docs/guide.md#private-dashboard-access) allows one private IPv4 subnet. The default remains local-only.

Open the [local dashboard](http://127.0.0.1:8765/#dashboard) and browse to `/media` inside the container. [Get the first sign-in code](docs/guide.md#first-sign-in-and-setup). Keep it bound to loopback and use an [SSH tunnel](docs/guide.md#docker-hosts-and-mounts) for remote access.

**Deployment** · [SMB or NFS](docs/guide.md#nas-mounts) · [Private proxy or custom port](docs/guide.md#private-proxies-and-custom-ports) · [Intel or AMD](docs/guide.md#intel-or-amd) · [NVIDIA](docs/guide.md#nvidia) · [Custom bind mounts](docs/guide.md#docker-hosts-and-mounts)

## Encoding

**Profiles → Detect hardware** runs a short test encode and verifies the result with ffprobe. Use **+** to create a profile from an existing one, or the pencil to edit it.

In **Profiles**, edit or copy a profile and select **Make standard for shows**, **Make standard for movies**, or both. Save to update the Library immediately. Existing installations keep Standard TV and Standard Movie until you choose a different profile.

| Encoder | Video | Quality control |
| --- | --- | --- |
| x265 on CPU | HEVC Main 10 | Slow preset, CRF |
| x264 on CPU | H.264 High, 8-bit | Slow preset, CRF |
| Intel Quick Sync | HEVC Main 10, up to 720p | `hevc_qsv`, veryslow, ICQ |
| AMD Radeon VA-API | HEVC Main 10, up to 720p | `hevc_vaapi`, CQP |
| NVIDIA NVENC | HEVC Main 10, up to 720p | `hevc_nvenc`, P6, high quality, CQ |

Automatic sampling measures short scenes to find a quality setting near your bitrate range. The video bitrate varies with the scene. Use fixed quality to skip sampling.

[Quality and audio settings](docs/guide.md#encoding) · [Storage and recovery](docs/guide.md#media-and-storage) · [Troubleshooting](docs/guide.md#troubleshooting) · [Running tests](docs/guide.md#tests) · [Release checklist](docs/release.md)

## Replacement requests

In Settings → Media integrations, enter the Sonarr or Radarr base URL as reachable
from the coordinator, plus its API key. Test and save each connection separately.
Only configure this on a trusted dashboard. Anyone with dashboard access can
request downloads. Keys stay in the coordinator's private data directory.

For a flagged file, open **Library Health → Needs review → Find replacement**.
For a completed Archive & replace job with playback warnings, open History →
Job details → Request replacement. Searching does not download anything.
Shrinkarr matches the library folder name and relative filename even when
container mount prefixes differ. Refresh the title in Sonarr or Radarr if its
file record is stale. Choose a single episode or movie. Multi-episode files and packs are
excluded. Check the release title carefully since damaged releases can be
reposted under other names. Choices expire after five minutes.

When you confirm a release, Shrinkarr saves a safety copy of the current file
in the configured archive and verifies its checksum. Leave enough space for
the entire file, especially when replacing an original from Library Health.
Shrinkarr then requests that specific release from the media manager. Check
Activity there for download and import results, including manual import if
required. If a request times out, check Activity before retrying elsewhere.
Verify playback before manually removing the safety copy. The next normal
library scan can pick up the imported file.

### Verification after import

The release picker favors a different source, particularly WEB-DL after HDTV.
It uses quality metadata and release names. The source label is a suggestion,
since different packages can contain identical audio.

For up to 24 hours after a request, the coordinator checks the manager for a
new file about once a minute. The imported file must match the episode or movie
and be visible in the same directory. Use **Check import now** to resume checks.
For an audio flag, Shrinkarr checks the imported tracks for standard English
audio and updates Library Health. For playback warnings, History and Logs
show whether decoding produced warnings around the recorded
times and whether SHA-256 hashes of the first compressed audio tracks match.
The hashes cover the complete first audio streams, so checking large files
can take time and read significant data from network storage. A clean spot
check or different audio hash cannot rule out an audible problem.

After verification, Compare plays the archived original and imported file.
Try another release reopens the picker, excluding previously requested titles.
Every download requires confirmation and gets its own safety copy. Verification
does not start downloads, scans, or encodes.

### Clear reviewed jobs and application logs

In **History**, select jobs and choose **Clear selected**, or use **Clear all**.
With **Playback warnings** open, **Clear all shown** applies only to those
warnings. Jobs with pending imports or checks stay visible. Confirming moves
jobs to **Cleared** and dismisses their warnings from the dashboard and sidebar.
You can restore them while they remain in the latest 100 jobs. Clearing leaves
statistics, media, and safety copies intact. Requesting another replacement
returns a cleared job to Recent jobs.

In **Logs → Application logs**, clearing events permanently removes them from
the application log and its download. Filters limit **Clear all shown** to
matching events. This leaves job history unchanged.

### History statistics

Overall starts with successful encodes in the retained history at upgrade,
including cleared jobs. New totals persist beyond the 100-job limit.
Last completed run covers successful encodes from starting a queue until
it drains, including jobs added while running. With automatic advancement
off, one encode is a run. Stopping the queue preserves the previous completed
run. Until the first run completes, History shows the latest completed job
when available.

Encode time adds individual job durations across nodes. Elapsed time
measures the run from start to finish. Average FPS is the mean of reported
job averages. Size reduction compares source and output sizes. Archived
originals and safety copies still occupy storage.

## License

Shrinkarr is licensed under the [GNU General Public License, version 3 only](LICENSE)
(`GPL-3.0-only`). The included [Adwaita Sans font](web/assets/font-license/LICENSE)
retains its own license. Third-party trademarks and bundled dependencies
remain subject to their respective terms.
