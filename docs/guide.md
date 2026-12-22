# Shrinkarr user guide

[Quick start](../README.md#docker-compose-on-linux) · [Storage](#media-and-storage) · [Encoding](#encoding) · [Previews](#library-and-previews) · [Logs](#troubleshooting) · [Artwork](#optional-artwork) · [Docker](#docker-hosts-and-mounts)

## First sign-in and setup

The coordinator requires a single administrator password. On a new install
or the first upgrade from a version without login, open the dashboard and
enter the one-time setup code from the coordinator. Use a private terminal.

Run `docker compose exec transcodes cat /app/data/.lab/setup-code` from the
Compose directory with the same Compose files used for startup. You can
also read `data/.lab/setup-code` directly on the coordinator host.

The code changes when an unconfigured coordinator restarts. Creating the
account removes the code from the server. Choose a unique password of at
least 4 characters. Use **Settings → Administration** to sign out or
change the password. Changing it signs out other sessions. A session lasts
up to 12 hours and ends when the coordinator restarts. Worker tokens are
independent of the dashboard password.

The wizard shows available encoders, the current destination, profile
defaults and the Library bitrate threshold. Review the defaults, then open
**Browse & scan** or finish without scanning. Setup leaves the destination
and queued assignments unchanged. **Skip setup** dismisses the wizard.
Reopen it from **Settings → Administration → Setup wizard**.

If you lose the password, stop the coordinator when idle. From a private
host terminal, move `data/.lab/admin.json`
to a protected backup outside the data directory. Restart the service
and use the newly generated code. Protect host access and backups.

## Configuration backup and restore

Choose **Settings → Administration → Download backup**. Store the JSON
privately. It includes profile names and settings, show and movie defaults,
library filters, sampling, minimum savings, automatic advancement, artwork
source preferences, cache limit and temporary cleanup interval.

To restore, finish the queue and wait for scans, previews and checks to end.
Download the current configuration first. Choose **Restore backup**, select
a trusted file and review the summary. Shrinkarr checks the schema and
selected default encoders. Existing profile overrides are matched by name.
Restore stops if a referenced profile is missing. A smaller artwork cache
can evict images and a shorter cleanup interval can remove older temporary
files. Reloaded artwork preferences may enable requests to configured sources.

This portable file excludes credentials, server addresses, media paths,
the destination, worker connections, library overrides, queue, history and
statistics. They stay with the installation. For disaster recovery use a
[full private backup](#upgrades-and-rollback).

## Version checks

The coordinator compares versions and protocol numbers reported by workers.
This needs no Git checkout or internet access. Shrinkarr does not poll
release services. Check published versions separately and follow the
[upgrade steps](#upgrades-and-rollback) when the cluster is idle.

## Media and storage

- Open **Library → Browse & scan**. Browse the server's directories or paste an absolute path and press Enter. Choose **Scan this folder** to include its subfolders. Use **Browse** to revisit the last ten successful scans or jump to the filesystem root. Filter the list to find a show or season.
- **Scan mode** applies once and defaults to **Quick scan** each time you open the picker. Every mode checks for new and changed files and reruns title and TV detection. Quick scan reuses technical details for unchanged videos. **Refresh artwork** adds new artwork lookups without probing unchanged videos. **Fresh scan** also runs FFprobe on every video to rebuild details such as duration, resolution and codec. This can take much longer on network storage.
- Both refresh modes retire cached images for successfully scanned titles when the scan completes. Images load again as titles come into view, using the sources selected in Settings. Episodes of a series share an image, even when scanning a single season. Cancelling keeps the previous index and skips the artwork refresh. Scans never rename, move or modify source media.
- Choose **Media type** before scanning. **Automatic** recognizes videos directly inside folders such as `Season 1`, `Season 01`, `S01` and `Specials` as TV and uses the parent folder as the show name. It also recognizes filenames containing `S01E02`, `3x08`, `Episode 13` or `Ep.37` outside those folders. Other videos count as movies. **TV Shows** treats every video as an episode. **Movies** lists each video separately, even in season folders. The app remembers the choice after a successful scan. Subfolders inherit it unless they have their own saved choice. Rescan with **Automatic** to apply detection to an existing library. Unchanged files reuse cached stream metadata. Waiting jobs keep their encoding settings.
- The picker uses the Linux account running the app. It lists directories only. Keep the app private and grant that account read access only to the media it needs. Scans skip symbolic links, hidden directories, system paths, the app tree (except `test-media/`) and the handbrake tools folder. The filesystem root is browse-only. Use a read-only media mount for separate copies. Replacing a file requires write access to its parent folder.
- Use `JT_MEDIA_TARGET` in Compose to set the container library path and starting shortcut. The default is `/media`. Only the bundled `test-media/` folder is checked on startup.
- While counting files, the scan banner shows titles from filenames and artwork when available. The moving highlight indicates activity. Once the count is known, the bar shows the percentage checked, with speed and estimated time remaining. The estimate can change when a scan switches between cached files and new videos. **Pause** takes effect after the current operation. **Resume** continues the scan. **Scan details** shows the full folder path and ready count.
- **LIVE** marks the media category being scanned. The underline marks the filter you are browsing. **Candidates** counts all matching files across pages, including each matching episode in a collapsed series.
- You can search and filter previously indexed results while a scan runs. Use **Movies** or **Shows** to narrow the list. Choose a source resolution beside search. Select the bitrate button (or **Filters** when the minimum is zero) to change bitrate and codec. Estimated savings cover the matching files when all have size estimates.
- Scans without readable videos leave the previous index intact. New files are eligible immediately. Empty files and files that change during probing count as unreadable. Rescan after transfers finish. Use **Previously scanned folders** to filter indexed results without starting a scan. **All scanned folders** shows the combined library. The **Browse** menu in **Browse & scan** also includes configured shortcuts that have never been scanned. Overlapping scans reuse existing entries. Queued files in other folders are unaffected.
- Verified copies default to `data/output/` on the host. The app checks source identity, duration, output dimensions, codec, bit depth, selected audio count and English subtitle count. Required free space is estimated. Plan for both original and encoded copies to exist.
- `data/.lab/` holds private settings, queue state, RF measurements, artwork, job scratch and logs. Keep this directory private. History holds 100 outcomes.
- Linux Docker workers can use [optional sleep protection](#desktop-docker-worker-sleep-protection). Stop deletes partial files. On relaunch interrupted jobs are recorded and partial files cleaned up. Restart the queue to encode again from the beginning.

In **Queue → Waiting**, **Clear queue** asks you to confirm the number of waiting files across all pages. Active jobs continue. Clearing the list keeps media files, title settings and history intact.

## Queue destination

Open **Queue** while the encoder and scanner are idle. Choose a mode under **After encoding**. Use **Browse**, or enter an existing writable directory on the server, then click **Save destination**. The mode and folders persist. Inside the picker, **Browse** lists the media mount, filesystem root, default destination and recent folders. The default folder also shows these locations when empty.

- **Save a separate copy** is the default. The worker writes a uniquely named MKV to the output folder and leaves the source in place. Use dedicated output and archive directories. Scans and automatic queue rules skip both configured trees. Keep old copies outside your scan roots when changing destinations.
- **Archive & replace original** requires confirmation when starting the queue or approving a preview. Confirmation covers the current run. Newly added files require another confirmation before replacement. Previews never change source files.

Replacement requires a smaller, verified encode. The worker stages the MKV alongside the source, copies the original into the archive and checks the copy with SHA-256 before publishing the replacement. The archive preserves the folder structure below the configured media root (`JT_MEDIA_ROOT`, or `JT_MEDIA_TARGET` in Compose). For example, `kids-movies/Film/Film.mkv` keeps that path inside the archive even if you scan just `Film`. Outside that root the archive includes the folder selected for scanning. The built-in test library keeps paths relative to `test-media/`. If the archive name exists, the worker adds a job ID. The current archive folder is excluded from scans. History records both paths. **Archived files remain until you manually delete them.**

MKVs keep their original names. Other formats change to `.mkv`, which can affect Jellyfin watch history. A conflicting MKV stops the job. If a non-MKV swap is interrupted, both formats may remain in the library. Review History and the archive before removing anything. Avoid editing source files or moving folders during a run.

Budget space for the local encode, a staged MKV on the source volume and a full original in the archive. This extra copy allows the archive to be on a different filesystem. The temporary files can take time to copy and verify on a NAS. Pause and stop controls apply during encoding. If the app restarts, it checks the recorded publication and cleans up matching temporary files where accessible.

## Encoding

Use **Profiles → Detect hardware** to try a short synthetic Main 10 encode on each accessible GPU backend and verify the result with ffprobe. Use **+** to copy a profile under a new name, or the pencil to edit one. Select **Video encoder**. Missing or unsupported hardware stays disabled. If a saved device is unavailable the job stays queued until you change the profile or fix device access.

Under **Library defaults**, select **Make standard for shows** or **Make standard for movies**. You can use one profile for both. Save the profile to update current and future candidates without rescanning. The cards mark each current default. To change it, edit the replacement profile.

One-time file choices take priority over saved series or movie settings, which take priority over the library defaults. Changing the default preserves the profile assignment of waiting jobs as a one-time choice and leaves active encodes alone. Use **Clear one-time settings** or **Forget saved title settings** in the title editor to return to automatic selection. Editing the encoding parameters of a profile can still affect waiting jobs using that profile.

[Compare encoder formats and quality controls](../README.md#encoding)

FFmpeg scales to fit the selected box and preserves display aspect ratio. A widescreen video may be shorter than 720 pixels. Flagged interlaced frames are deinterlaced. HDR input is tone mapped to SDR. Decoding, scaling and other filters can still use CPU during GPU encoding.

The same sample-based search applies to all encoders. Standard profiles target overall bitrate. High profiles add planned audio to a video bitrate range. The worker measures up to six 30-second scenes per round, adjusts quality for up to four rounds, and remembers calibration separately by encoder, source and settings. These are approximate targets. There is no fixed file size or constant video bitrate. Fixed quality mode skips sampling. Quality numbers are specific to each encoder.

With automatic sampling, the coordinator assigns one episode per series and profile to find the quality setting. Other nodes can start a different show or movie in the meantime. As soon as the sampler selects a value, matching episodes can start, even while the first episode is encoding. **Encode details** identifies a reused setting. Different encoders, HDR and SDR sources, and different effective profile settings have separate results. Movies keep their individual sampling behavior.

The coordinator saves shared settings across restarts. The first run after upgrading may sample a show again because older workers stored their results separately. A verified encode more than 15% beyond the bitrate range can adjust the setting for future episodes. An encode already running keeps its assigned quality. Upgrade workers to 0.6.2 or later so reused settings use the estimated output size for temporary space checks.

Leave at least **200 kbps** between the minimum and maximum when editing profiles or title settings. For example, 1,400–1,600 kbps is valid. Sampling can skip over a narrower window as the encoder adjusts quality.

Minimum savings defaults to zero. Set a minimum savings percentage in Settings to reject results that save too little. Audio options include automatic selection, supported passthrough, AAC stereo and AAC up to 5.1. English subtitles remain selectable, with mov_text converted to SRT. Forced tracks and tracks labeled forced or foreign are marked for player handling. FFmpeg does not reproduce HandBrake's foreign-audio packet scan or burn captions into the picture. Check playback on your clients.

## Library and previews

Choose **1080p and up** from **All resolutions** beside search to hide 720p and smaller files immediately. For video codec and **Min bitrate**, click **Apply** or press Enter. All three filters apply to individual files before grouping shows. They persist across restarts and also apply to dashboard candidates. Clear one filter with its × in the Candidates header. Changes leave the queue and scan index intact.

- **Video codec** lists the source codecs found in the scanned library.
- **Resolution** offers individual tiers and minimums such as **1080p and up**. The app estimates the source tier from either frame dimension, allowing a 2% trim. For example, 1920×800 counts as 1080p and 3840×1600 counts as 4K. Scanned dimensions take priority over filename tags. When dimensions are missing, Shrinkarr looks for a tag such as `720p`, `1080i`, `2160p` or `4K` in the filename. Unknown resolutions appear only under **All resolutions**. The Source column shows exact dimensions and the estimated tier for individual files.
- **Min bitrate** uses 0.1 Mbps steps. Older saved values round to the nearest step. New installations start at 3.0 Mbps (3,000 kbps in Settings). The app compares the file’s overall average bitrate, including audio, and includes files exactly at the minimum. Hover over a rounded bitrate for its value to the nearest kbps. Set the minimum to 0 to include all bitrates.

Expand a show to see episodes across seasons. Size and savings are totals. Bitrate is the highest matching episode bitrate. The show checkbox and profile control affect all matching episodes in that series. The header checkbox applies to the titles on this page. Library, series and queue pages show up to 50 entries each. Use the pencil for one-time or remembered title settings.

**Preview** creates a synchronized, silent comparison of up to 12 seconds. Browser copies are compressed at 720p. Check the finished MKV for full detail, sound and subtitles. **Discard** returns to the idle queue. **Approve & encode** starts the reviewed title first. Set **After each job** to **Wait for me** to stop after one title.

## Troubleshooting

Click any section heading in **Logs** to collapse or expand it. Each browser remembers your choices.

**Logs → Application logs** shows the newest 500 events, including worker startup, scans, queue problems, Jellyfin errors and recovery. Filter by severity or source, or download the retained log. Events persist in `.lab/application.json`. Application events omit credentials, server addresses and media paths. Repeated artwork warnings are limited to one per minute per reason.

Use **Test connection** for Jellyfin or **Test TMDB** to check credentials in Settings. If a provider fails, Shrinkarr pauses lookups for that provider for a minute and tries the next selected source. Unmatched titles can be retried after an hour.

**Review playback** flags decoder damage and timing problems separately from job status. A completed file can still skip, freeze or lose sync. From the Dashboard, open **View warnings**, or filter **History** by **Playback warnings**. The warning stays with the job in History even after its full log expires. It does not change queue or replacement behavior.

Times are approximate. Shrinkarr uses the latest full encode progress and groups nearby warnings. Start playback several seconds earlier. Older logs and sample clips may have no usable time. For a flagged replacement, **Review details → Check original** runs a low-priority, read-only FFmpeg pass on the affected streams in the configured archive. One file can be checked at a time, with a one-hour limit. The check discards decoded frames and records any warning times separately. A clean check does not guarantee glitch-free playback. Keep the original until you have reviewed both copies.

If an imported file shows **Playback check incomplete**, open **Review details**. When the encoder missed a timestamp, use **Files and safety copies → Check original** to look for the same type of warning in the archive. Once a time is available, choose **Recheck replacement**. Shrinkarr checks the flagged intervals in the same imported file without requesting another download. A green result covers only those intervals.

Open **Logs → Transcode logs** for an active encode, the current preview or the last 20 jobs. The viewer shows the latest 128 KiB and filters those lines for warnings and errors, audio and subtitle choices or video and hardware details. **Hardware detection** shows diagnostics from the latest GPU tests. **Download log** saves the entire retained file. Review paths and filenames before sharing logs.

Each new job log is limited to 8 MiB. When full, the worker keeps the opening settings and most recent output. Up to 160 MiB of completed logs are retained, plus the active job or current preview. Older jobs have a summary in History.

## Optional artwork

Open **Settings → Artwork & metadata**, select one or more sources or **Use all sources**, then click **Save preferences**. All three are selected by default. As titles come into view, the coordinator tries the selected sources in this order, skipping services without credentials.

1. **TMDB** searches by movie or series title and year when available. It prefers a backdrop, then a poster. [TMDB offers free non-commercial API access with attribution](https://developer.themoviedb.org/docs/faq). Sign in to [TMDB API settings](https://www.themoviedb.org/settings/api) to request a key. Save the API key or API Read Access Token in Shrinkarr’s Settings, or set `JT_TMDB_TOKEN` in the coordinator’s environment before starting Docker Compose. The environment value takes precedence. No TMDB credential is bundled.
2. **Jellyfin** uses your server URL and API key. It prefers a landscape thumbnail, then a primary image, then a backdrop. Use HTTPS when available. HTTP sends the key unencrypted.
3. **Video frame** extracts a still from the video with FFmpeg. Deselect this source to skip extraction, including when no online match is available.

Shrinkarr keeps one image per movie or series. It does not read artwork files or NFOs alongside the video, import a provider’s catalog, or rename media. If no selected source returns an image, the thumbnail stays empty.

The **Artwork cache** meter shows image count and space used on the coordinator. Set a limit from 1 to 1,000 MB (1 GB). The default is 100 MB. Saving a smaller limit immediately removes the oldest cached images until the cache fits. **Clear cache** removes cached images and keeps the connections and preferences.

Credentials saved in Settings are stored in plaintext in the owner-only file `data/.lab/jellyfin.json`. Keep this file and any Compose `.env` file private. Saving or disconnecting a provider clears cached images. Disconnecting deletes only that provider’s saved credential.

This product uses the TMDB API but is not endorsed or certified by TMDB.

## Container images

The [Compose quick start](../README.md#docker-compose-on-linux) uses the public Linux amd64 image. For a coordinator using `compose.registry.yaml` or a worker using `compose.worker.yaml`, set `JT_IMAGE=ghcr.io/flashdancee/shrinkarr` and choose a `JT_TAG`. Save both in your private Compose `.env` to keep them across terminal sessions.

| Tag | What it runs |
| --- | --- |
| `v1.2.2` | A specific published release. Use this to control when you upgrade. |
| `latest` | The most recent successful build from `main`. |
| `dev` | The most recent successful build from `dev`. Use separate test data. |
| `sha-<full commit ID>` | A particular published build for testing or rollback. |

Publication leaves running installations alone. Wait until the queue is idle and follow the [upgrade instructions](#upgrades-and-rollback) before pulling a newer image. Keep existing mounts, device overlays and network settings. With the base and registry files only, run these commands from the configured Compose directory.

```bash
docker compose -f compose.yaml -f compose.registry.yaml pull
docker compose -f compose.yaml -f compose.registry.yaml up -d --no-build
```

For a local build, run `docker build -t shrinkarr:local .` from the source directory on each host. Use `JT_IMAGE=shrinkarr` and `JT_TAG=local` for that worker. Base Compose builds the coordinator from source without either variable.

The registry overlay enables `restart: unless-stopped`. See [upgrades and rollback](#upgrades-and-rollback) before changing versions.

## Upgrades and rollback

1. Wait for all jobs, scans, imports and checks to finish. Record the current build, image tag, Compose files and mounts.
2. Stop the service. Back up the private data directory, including hidden files, and keep a separate backup of your media. Protect these backups like passwords.
3. Start the new version with the same data and mounts. Confirm the destination, history and worker status before starting a queue. Test a separate copy first.
4. To roll back, stop the service, keep the new state separately and restore the matching previous build and state. Check for files already published before resuming. Rolling back application state does not undo media changes.

## Private dashboard access

The base Compose configuration binds to loopback. For an isolated private network with Docker Compose 2.24.4 or newer, add `compose.lan.yaml` to the Compose files, set `JT_ALLOWED_CIDR` to the authorized private IPv4 subnet and optionally set `JT_LISTEN_IP` to the Docker host's private IP. To allow one workstation outside that subnet, set `JT_ALLOWED_CLIENT` to its single private IPv4 address without a CIDR suffix and allow that same address through the guest firewall on TCP 8765. Use the guest's numeric IPv4 address on port 8765. The app checks the TCP peer and HTTP Host, and requires same-origin writes. It ignores forwarded client headers.

**Dashboard login is required.** The built-in server uses HTTP without TLS. Use a private tunnel or an isolated trusted network. Restrict TCP 8765 to the intended subnet before Docker port forwarding, avoid public proxies and keep the guest isolated. The LAN overlay publishes on all IPv4 interfaces unless a listen address is specified.

### Private proxies and custom ports

The internal HTTP port stays at 8765. Set `JT_PORT=9090` in the coordinator
Compose environment to publish on 9090. Use that port in browser URLs,
worker settings, tunnels and firewall rules. Keep the default loopback
binding for a proxy running on the same host.

For a private DNS name or TLS proxy, add the precise browser origins to
the coordinator's `.env`, then recreate the container while idle.

```dotenv
JT_PORT=9090
JT_TRUSTED_ORIGINS=https://video.home.arpa,http://encoder.home.arpa:9090
```

Only list URLs you use. Do not include paths, wildcards or trailing slashes.
Use one scheme per host and port. The proxy must preserve the external
Host header (including any nonstandard port) and browser Origin. Serve
Shrinkarr at the root path. HTTPS origins receive Secure session cookies.
For example, a private Caddy instance on the same host can use

```caddyfile
video.home.arpa {
    tls internal
    reverse_proxy 127.0.0.1:9090
}
```

Clients must trust the proxy certificate. Use the LAN overlay for direct
LAN access or a separate proxy host. Allow the proxy's actual private
address in the subnet or client exception and restrict end-user access
at the proxy. The origin list does not grant access through the LAN peer
filter. Keep this service private. A remote worker needs a reachable
coordinator URL, even if you open the dashboard through a local tunnel.

## Docker hosts and mounts

Compose defaults to `shrinkarr`. Set `JT_MACHINE_NAME` in the Compose `.env` file to name the machine, then run `docker compose up -d` while the queue and scanner are idle. This label only changes the display.

Follow the [Compose quick start](../README.md#docker-compose-on-linux) to set the host paths and user IDs. For a GPU, use the matching overlay below when starting the container.

By default the container serves the dashboard on the Docker host's loopback interface. Keep that binding private. For a remote Proxmox guest, use an SSH tunnel to the Docker host, then open the dashboard at `http://127.0.0.1:8765`.

```bash
ssh -N -L 8765:127.0.0.1:8765 user@docker-host
```

Use **Browse & scan** with the path inside the container. The default is `/media`. For example, set `JT_MEDIA_TARGET=/library/television` before running Compose to mount the host library at `/library/television` and use it as the starting shortcut. You can add other read-only bind mounts to the service and browse to them using the same picker. Default storage under `./data/` includes `output/`, `archive/`, `test-media/` and `.lab/`. The default container uses UID/GID 1000. Choose IDs that can read the media and write the data directory. Keep input, scratch and output paths separate. Host power management remains the host's responsibility.

The Compose media mount defaults to read-only. To use replacement, set `JT_MEDIA_READ_ONLY=false` in the Compose environment and recreate the container. Grant the container user write access to the source directories. Select **Archive & replace original** separately in Queue. The default archive path is `/app/data/archive`. To use another disk, bind its directory read-write at a dedicated path such as `/archive` and choose that path in Queue. No write access is needed by the Jellyfin server itself.

### NAS mounts

Mount SMB or NFS on each Linux Docker host first. Keep NAS credentials on
the host. Verify the mount, file visibility and UID/GID permissions before
starting Compose. For example, these host paths can point to the same share.

| Host | Example `JT_MEDIA_PATH` | Path inside container |
| --- | --- | --- |
| Coordinator | `/mnt/nfs/Media Library` | `/media` |
| Worker | `/srv/smb/Media Library` | `/media` |

If the coordinator sees `Shows/Example/Season 1/Pilot.mkv` under its root,
the worker must see the same relative path, contents, byte count and
modification time under its root. Match timestamp precision on both mounts.
Keep `data/` private and local to each host. Start Docker after the share
is mounted. A disconnected share can leave an empty mount point behind.

The first rescan after upgrading reads up to 48 KiB per file to establish a
content fingerprint. Subsequent quick scans reuse it for unchanged files.
When filesystem identifiers change, Shrinkarr checks the path, byte count,
modification timestamp and samples from the beginning, middle and end.
A match preserves queue order, exclusions and profile choices. Samples
can miss changes elsewhere. Full file stamps still guard each encode
and publication. Review **Library → Excluded → Check source** if a same-size,
same-time file could not be matched. Clear filters if necessary and use
**Include again** after checking the file. Files with a new size or time
are treated as new media.

### Intel or AMD

Pass the render device through to the Linux Docker host first. Optionally set `JT_DRI_DEVICE=/dev/dri/renderD128` to expose only that render node. Set the render group from the device on that host and use the DRI overlay. For an unprivileged LXC, ensure the mapped group can access the device inside the guest.

```bash
export JT_RENDER_GID="$(stat -c %g /dev/dri/renderD128)"
docker compose -f compose.yaml -f compose.dri.yaml up -d --build
```

### NVIDIA

The Docker host needs the NVIDIA driver and NVIDIA Container Toolkit. Use a recent Docker Compose with GPU support.

```bash
docker compose -f compose.yaml -f compose.nvidia.yaml up -d --build
```

For any overlay, confirm the desired encoder passes **Detect hardware**. Use the same Compose file arguments for `down`.

## Tests

```bash
python3 -m unittest discover -s tests
node tests/sorting.test.cjs
python3 encoders.py
```

For a synthetic cluster test, run `python3 tests/series_integration.py` and repeat with `--disconnect` to exercise recovery. The optional `python3 tests/integration.py` uses Node, Playwright, Chromium, FFmpeg and a desktop session with sleep inhibition. It runs a separate server, test artwork service and synthetic media library. The sorting test includes 20,000 synthetic episodes. The bundled Adwaita Sans font is distributed with its [font license](../web/assets/font-license/LICENSE).

## Temporary storage

Open **Dashboard → Temporary storage** to check each machine’s free disk space and the files under its private `.lab/jobs` directory. The meter shows usage across the entire filesystem. The breakdown counts job files only. In Docker the path is `/app/data/.lab/jobs`. Allow space for the complete encoded file on both the worker and coordinator during transfer, plus any concurrent local encode. The coordinator verifies the upload before writing the destination.

**Clean now** removes leftover temporary videos and tuning samples on one machine after confirmation. Workers must be online and idle. **Auto-clean** applies to all machines and defaults to 24 hours since the last file modification. Choose 1 hour, 24 hours, 7 days or Off. Checks run about every five minutes while connected, and workers check between jobs. Normal cleanup on completion, cancellation and restart still runs when automatic cleanup is off.

Both options skip active jobs, saved previews, logs and unrecognized files. They never scan the media library, completed outputs or archived originals for deletion. Review archived originals manually.

## Encoder workers

Use one dashboard as the coordinator. It owns the queue, job records, output folder and archive. Add workers under **Settings → Encoder workers**. Each worker connects outbound, tests FFmpeg on startup, and reports its CPU, RAM, supported encoders and protocol version. Use one token per worker. A worker with a mismatched protocol needs an update. Restart the worker after changing GPU passthrough or drivers.

**Settings → Encoder workers** lists the Shrinkarr release and, for published images, the first eight characters of the Git commit. Hover over the build to see the full commit. Different builds can work together when their protocols match. **Update required** means the protocols differ and the worker cannot accept jobs. Update the node with the older protocol. **Version not reported** means an agent checked in without a release number. Update that agent to enable version reporting. For local Docker builds, pass `--build-arg JT_REVISION="$(git rev-parse HEAD)"` from a clean checkout to show the build.

1. Configure the coordinator's shared library root and private dashboard access. Each worker must be able to reach that dashboard. The default HTTP connection sends tokens and media unencrypted. Use only a trusted, isolated network. Dashboard users can manage workers and authorize replacement.
2. On the coordinator click **Add worker**, choose a name, and generate a token. Copy it before closing the dialog. **Remove** revokes it. **Disable** stops new assignments while letting an existing job finish.
3. On a separate worker, [prepare the image](#container-images), then copy `compose.worker.yaml` and the appropriate device overlay from this repository. Use the same image version as the coordinator. Create a private `data` folder owned by the Compose user (default UID 1000). Save the token as `data/worker.token` with mode 0600, readable by that user. Keep it out of Git. The worker needs space in `data` for temporary encodes.
4. In that directory configure `.env` using the worker's local paths. The media directory must correspond to the **same library root**, with the same relative file names, sizes and modification timestamps. Compose mounts it read-only. Use the actual render device and group on that worker. Omit `compose.dri.yaml` for CPU only, or use `compose.nvidia.yaml` for NVIDIA.

```dotenv
COMPOSE_FILE=compose.worker.yaml:compose.dri.yaml
JT_IMAGE=ghcr.io/flashdancee/shrinkarr
JT_TAG=v1.2.2
JT_COORDINATOR=http://10.42.0.10:8765
JT_MEDIA_PATH=/path/to/library
JT_DRI_DEVICE=/dev/dri/renderD128
JT_RENDER_GID=992
```

5. Run `docker compose up -d`. Confirm the worker appears as **Ready** and check its encoders. A worker needs no published port.

### Desktop Docker worker sleep protection

On Linux desktops with a systemd user session, the optional helper holds a sleep lock during sampling, encoding and upload. A paused assignment still holds its lock. The socket closes on completion, cancellation or worker exit. Idle workers allow normal sleep. The helper runs on the desktop and exposes only a private Unix socket to the worker. The container needs no access to the system bus.

These commands assume the worker data directory is `~/.local/share/shrinkarr-worker/data` and the worker runs as your user. For a different directory, adjust `ListenStream` in the socket unit to point to the worker's `data/.lab/inhibit.sock`. From the repository root, run

```sh
mkdir -p ~/.config/systemd/user
install -m 644 desktop/shrinkarr-inhibit.socket desktop/shrinkarr-inhibit@.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now shrinkarr-inhibit.socket
```

Check `systemd-inhibit --list` during a job for **Shrinkarr**. The helper is available while your user manager is running. To disable it for future jobs, run `systemctl --user disable --now shrinkarr-inhibit.socket`.

### Scheduling and recovery

When you pair a worker, the sidebar switches from the machine name to **Cluster Resources**. CPU and memory each show the rounded average of the coordinator and all online workers reporting that metric. Each machine counts equally, including idle nodes and online nodes with new assignments disabled. The online count excludes delayed or offline workers. Select the card to open **Settings → Encoder workers** for the individual readings.

**Queue → Encoder nodes** shows the coordinator and all configured workers. Before a run, the count of nodes expected to start uses the queue order, enabled encoders, profiles and shared media root. A blocked first title prevents the run from starting. The count can change if a source or destination fails validation. **Settings → Encoder workers** also shows the time since the last worker check-in.

During a cluster run, **Queue** and **Dashboard** show a **Cluster overview** above one card per assigned job. Each card has its own pause, stop and log controls. Open **Encode details** for the bitrate target, quality setting, sampling rounds and size estimates.

- **Combined FPS** sums the average rates reported by FFmpeg for online nodes currently encoding full videos. Sampling, paused jobs, uploads and verification contribute zero.
- **Written** counts the current jobs’ output once per title and drops as jobs finish.
- **Queue ETA** estimates when the last encode will finish. It projects each waiting title onto the next available node currently using the matching encoder and checks whether a remote worker can access the shared folder. It excludes sampling, transfer and verification time. A dash means there is no reliable estimate yet.

Idle workers check in every three seconds. After seven seconds without contact, a worker shows **Delayed** and receives no new jobs. After 15 seconds it shows **Offline**. Active jobs keep their separate 45-second timeout to avoid duplicate work. If a worker comes online during an automatic run, the coordinator checks for waiting compatible titles immediately. This respects pauses, stops and previously confirmed replacements. A stopped queue still requires a manual start.

With **Start next title**, the coordinator takes the first compatible job and fills available worker slots with different titles. **Wait for me** starts one title. **Use workers only** disables local full encodes. Previews still require a compatible local encoder. An unavailable profile never falls back to a different codec. If the first title cannot start, check its profile and the mounts or reorder the queue. The coordinator must be able to read the input and receive a complete temporary MKV.

The coordinator locks each assignment, stores active jobs in the existing queue journal and checks the worker session and job ID on upload. A worker checks the source before and after encoding. The coordinator checks transfer integrity, video format, duration and source identity before publishing. Remote workers never receive archive permissions. Check **Logs** and **History** for interrupted attempts.

If a worker loses its connection or its assignment times out, the coordinator discards the partial upload and returns the title to the front of the queue. Automatic runs continue on other compatible machines. The retry starts from the beginning with a new job ID. A disconnected worker can take other titles after reconnecting. It cannot retry the same title until the next manual run. Existing replacement approval follows an unchanged title and profile only within the current run. If no eligible machine remains and all active jobs finish, start the queue again when a compatible machine returns.

### When a job fails

During automatic runs, an encode gets up to 90 seconds per FFprobe call. A timeout before publication returns the unchanged job to the front of the queue for up to two retries. Shrinkarr prefers a different idle, compatible node when possible. Update the coordinator and workers together so remote workers can report timeouts and keep checking in during slow probes.

If both retries fail, or a single file fails to encode or verify, Shrinkarr marks the job **Failed** in History and continues with other eligible titles. **Wait for me** still runs one title at a time. Check the job log before retrying a failed file.

- **History → Retry failed jobs** lists eligible files and adds them to the end of the queue with their current profiles. Cleared, superseded, unavailable, excluded and already queued or active jobs are skipped. Check any potentially published output manually. An idle or stopped queue stays stopped. During automatic replacement runs, review and confirm the files before they can start.
- **Queue → Resume queue** restarts assignments while other encodes continue. A manual stop, unavailable storage, insufficient space or a publication error pauses assignments and shows the reason. Correct the problem first. Resume individually paused encodes on their own cards. If all encodes have finished, use **Start queue**. Confirm the waiting files again when replacing originals.

**Coordinator power loss requires manual recovery.** Jobs stop when the coordinator goes down. After restart, review interrupted jobs and completed outputs in History, check the queue and destination, and start the queue again. Reconfirm replacements. Partial encodes restart from the beginning. There is no automatic coordinator failover.

### Resource meters

On dedicated Proxmox LXCs add `compose.lxc.yaml` to the Compose file list on both roles. It mounts guest CPU and memory counters read-only. RAM uses the guest limit and excludes the filesystem cache. CPU use is normalized to the available CPU count. Other Docker installations use cgroup v2 counters where available. Docker x265 uses an explicit thread pool based on the container's CPU allowance. Encoders sharing a physical GPU compete for the same device.

## Library tools

### Quality Lab

Choose an SDR video at least six seconds long and two to four profiles.
Leave the time blank for up to three six-second scenes or enter the start
time in seconds. The queue must be idle. Compatible updated workers can
encode different profiles. An older worker can still process ordinary jobs.

The Docker image includes a dedicated [FFmpeg build with libvmaf](https://github.com/mwader/static-ffmpeg) for scoring. Encoding and playback use the system FFmpeg inside the container. The coordinator scores samples locally.

Scores compare the actual video encodes against the source at up to 1080p.
The test uses each profile's starting quality and skips audio and bitrate
tuning. A higher score means closer agreement with the reference model.
Compare the bitrate and the per-second scores and look at the scenes too.
Use the split slider, side-by-side view or blind comparison to review the
720p browser previews. The coordinator keeps the last 20 sets of metrics.
Preview clips expire on discard, the next test, restart or after an hour.

### Library Health

Use **Next scan** to check all indexed folders or select a show, season or
other indexed folder. Clearing the folder field selects all folders.

- **Metadata** reads audio tags and checks for missing audio.
- **Sample** also decodes six 10-second clips spread across the file, or the
  full file for videos up to a minute long. Errors between clips can go undetected.
- **Deep** decodes the entire video and all audio tracks. Choose All time and
  turn off skipping to repeat the previous Full check.

**Added to library** uses the time Shrinkarr first indexed each file. Choose
the last 24 hours, 7, 30 or 90 days, or enter a rolling window of 1–3,650 days.
Replacements get a new date. For older entries without a discovery date,
Shrinkarr uses the file creation date when available, then the indexed
modification date. The latter works immediately. Regular Library scans
collect creation dates on supported filesystems. Both are estimates because
copies can retain older timestamps. The preview counts matches by date
source before skipping checked files. Files with no usable date stay out
of timed scans unless you include them. All time includes undated files.
Unchanged files with an equal or deeper successful report are skipped by
default. A lighter check cannot clear a deeper playback warning.

**Max workers** limits simultaneous health checks, including the coordinator
when local processing is enabled. Leave it blank to use all eligible nodes.
Manual and scheduled checks have separate limits. Lower the limit if scans
interfere with streaming or other storage activity.

Metadata graphs show successful files per minute over the last 30 seconds
of scan time, including waits between assignments. During the first 30 seconds
they use the time since each worker joined. Sample and Deep show playback
speed multiples. Update workers to 1.2.2 for immediate pickup and a single
probe per health check.

**Schedule checks** has its own on/off switch. Choose daily, Sunday or the
first of the month and a start time in the displayed coordinator time zone.
Turning it on saves the displayed rule. Save schedule also works while off.
Turning it off keeps the saved settings and lets the active scan finish.
A missed run waits for the next idle opportunity. Multiple missed runs
collapse into one. The schedule uses the current index, so use Library or
Automation to discover new files first. Existing Automation health rules
stay in place until you save a dedicated schedule or disable the old action.

Use Pause to return unfinished files to the scan or Stop to end it. One
additional scan can wait behind the active one. Scan history keeps the last
50 summaries. The pre-scan estimate uses previous runs at the selected
depth. During a run the estimate uses completed files per active hour.
Update remote workers to 1.2.0 or newer for Metadata, Sample and live speed
reports. Older health-capable workers can still perform Deep checks.

Normal jobs interrupt checks and the unfinished files restart once the queue
is idle. A failed or timed-out check needs another attempt. Checks can flag decoder errors, missing
audio, large video timestamp jumps or an unexpectedly short video stream.
Some glitches leave no decoder warnings. Click a timestamp to review playback.

**Find replacement** on flagged MKV files opens the existing Sonarr or
Radarr selection process. Confirming a download saves a safety copy and sends
a request to the configured manager. Review the import in History.
Health scans by themselves never change a media file.

### Descriptive audio

Under **Library Health**, the descriptive audio check is enabled by default.
**Audio flags** filters the list. A red finding means every track is marked
as descriptive or the file has no audio. An amber finding means only
descriptive English is present alongside other tracks, or the filename
suggests narration. A standard English track alongside a descriptive track
is fine. Shrinkarr uses stream flags and labels. It cannot detect unlabelled
narration mixed into a soundtrack.

On upgrade, rescan folders normally to populate audio metadata. Reading
older entries once can take longer. New and changed files use the same
probe as video metadata. A playback check can also supply this information.
Automation skips flagged and unprobed files while the rule is enabled.
Manual selections remain available. **Ignore audio flag** allows that file
through the rule. **Restore ignored audio flags** restores all audio flags.
Playback errors remain visible independently.

Use **Recheck file** on an audio finding to reread the tracks on disk. If
the old filename is missing, Shrinkarr can look up the current file in
Sonarr or Radarr. It also recognizes a unique matching episode number in
the original season folder. Ambiguous matches stay flagged. For an untagged
replacement, listen to confirm the audio even if the old flag clears.

After Shrinkarr verifies a requested import it refreshes the audio finding.
For manual imports, the coordinator checks up to 12 flagged paths per minute
and waits for changed files to be at least a minute old. This background
check uses the filesystem only. If a movie was renamed, use **Recheck file**
with Radarr connected or rescan its folder. Rechecking leaves media and the
queue untouched. A replacement gets its own library entry while History
retains the original file's record.

Each audio finding lists the file's tracks, languages, codecs, channels and
default marker. Expand a track type to see the tags behind it. **Unknown**
means the tags don't establish the type. Existing findings can load missing
track details when you open Library Health.

**Review audio** prepares up to 20 seconds of video with the selected audio
track. When available, it starts with descriptive English. Choose another
track to replay the same scene, or jump to the beginning, 25%, 50%, 75%
or a random scene. Closing the window cancels clip preparation. These
choices affect the preview only. For eligible MKVs,
**Find replacement** searches Sonarr or Radarr. Suspected descriptive releases
appear last. Only confirming a release requests a download. For an audio
finding, History checks the imported file for a standard English track and
reports uncertain metadata separately. Listen before removing safety copies.

### Analytics

The lifetime summary counts completed jobs. Breakdowns and net storage
estimates start with the retained history at upgrade and include subsequent
jobs even after clearing History. In separate-copy mode the original is
assumed to remain on disk. In replacement mode known archive and safety
copy sizes are subtracted from the size reduction. This estimates logical
file sizes and cannot measure physical free space, hard links or deduplication.

### Automation

All scheduled actions start off. Pick one scanned folder, set the daily
window in coordinator time and choose the actions. Health checks have
a separate schedule under **Library Health**. **Preview matches** uses the current index.
It does not run scans, queue files or start encodes. Profile overrides on
individual titles and series take priority over the schedule.

Once enabled, the rule can run immediately inside its window. A window may
span midnight. Incomplete scheduled scans skip queueing. Automatic start
requires separate-copy mode, automatic queueing and an empty queue.
Manual jobs already in the queue stay stopped. Turning the schedule off or
leaving the window lets in-flight copies finish and leaves waiting jobs queued.
Archive-and-replace approvals and media manager downloads remain manual.
Schedules, reports and analytics stay local to the coordinator data directory.
They are outside the portable settings backup.
