# Security and privacy

Shrinkarr is a single-admin tool for a trusted machine or isolated network.
Use the [first sign-in instructions](docs/guide.md#first-sign-in-and-setup)
to create the administrator account. The coordinator stores a salted scrypt
password hash. Sign-in attempts are rate limited. Sessions use HttpOnly,
SameSite=Strict cookies and expire after 12 hours or a coordinator restart.
The built-in HTTP server does not encrypt passwords, cookies or media.
Use a trusted tunnel on untrusted networks. Anyone signed in can
browse accessible directories, view media and logs, start jobs, change
settings and use connected services.

## Deployment

- Use the default loopback binding. For remote use, follow the
  [SSH tunnel instructions](docs/guide.md#docker-hosts-and-mounts).
  Never forward port 8765 to the internet.
- For a [private reverse proxy](docs/guide.md#private-proxies-and-custom-ports),
  restrict access at the proxy and list only exact external origins. Restrict
  direct backend access. Shrinkarr checks the connecting peer and ignores
  forwarded client addresses.
- Run as an unprivileged account. Mount only the library you intend to
  process. Keep it read-only and use separate copies until you have tested
  recovery. The directory picker can reach folders accessible to
  the container user. The starting folder does not limit access.
- Treat every worker as trusted. Use a unique token per worker and remove
  lost workers in Settings. Only enable LAN access on a restricted network.
  HTTP carries worker tokens and media in plaintext.
- Use dedicated integration credentials where available. TMDB searches
  send titles and optionally years. Jellyfin, Sonarr and Radarr receive
  requests for library items. Use HTTPS for remote integrations.
- Archive and replace needs write access. Keep an independent backup.
  The archive and replacement safety copies may share the same disk.

## Reporting problems

For a suspected vulnerability, use **Report a vulnerability** under the
repository's Security tab when available. Otherwise ask for a private
reporting channel without posting technical details publicly.

For ordinary bugs, include the Shrinkarr version, installation method,
encoder, expected behavior and steps using synthetic media. Remove private
details from screenshots and log excerpts before sharing. Replace hostnames,
addresses, usernames, filenames, paths, tokens and integration URLs with
examples. Never attach your data folder, environment file or raw API responses.

The private state under `data/.lab/` can contain
plaintext credentials, library paths, cached images and job details. Worker
tokens and Compose settings also need protection. Clearing History only
hides records. If a key leaks, revoke it at its issuer and replace it.
