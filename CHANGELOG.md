# Changelog

The top entry is used as the GitHub release notes; keep its version equal to
`PKG_VERSION` in `Makefile`.

Under each heading write one line `<!-- package-center: 1. ... 2. ... -->`: a
short numbered list in English that DSM Package Center shows next to the update
button (it goes into the `changelog` field of the package `INFO`; up to 600
characters, no quotes). GitHub does not show it in the release notes.

## 2.18.153 (2026-12-27)

<!-- package-center: 1. Update to TorrServer MatriX.153. 2. If TorrServer does not start because its torrent port is below 1024, the package window says so and fixes it with one button. -->

TorrServer updated from `MatriX.152` to `MatriX.153`.

### Added

- **Torrent port below 1024:** such a port needs root, which the package does
  not have, so TorrServer could not start. The Status page now says so and has
  a button that resets the port to automatic and starts TorrServer. The other
  settings stay; the old file is kept as `settings.json.bak`.

### Changed

- **TorrServer:** updated to `MatriX.153`:
  - the web player can cast to Google Cast devices;
  - playlists list only audio and subtitle files as external tracks;
  - Movento is among the external players (Apple devices);
  - a crash when a torrent is closed while being opened is fixed;
  - the torrent and FUSE libraries are updated.

## 2.17.152 (2026-11-28)

<!-- package-center: 1. Update to TorrServer MatriX.152. The package itself is unchanged. -->

TorrServer updated from `MatriX.151` to `MatriX.152`.

### Changed

- **TorrServer:** updated to `MatriX.152`. The package itself is unchanged.

## 2.17.151 (2026-11-22)

<!-- package-center: 1. Update to TorrServer MatriX.151. The package itself is unchanged. -->

TorrServer updated from `MatriX.150` to `MatriX.151`.

### Changed

- **TorrServer:** updated to `MatriX.151`. The package itself is unchanged.

## 2.17.150 (2026-11-07)

<!-- package-center: 1. Update to TorrServer MatriX.150. The package itself is unchanged. -->

TorrServer updated from `MatriX.149` to `MatriX.150`.

### Changed

- **TorrServer:** updated to `MatriX.150`. The package itself is unchanged.

## 2.17.149 (2026-11-05)

<!-- package-center: 1. Update to TorrServer MatriX.149: Multipath TCP is disabled (security fix), RAM piece buffers count against the cache limit, search bar and lazy posters in the web interface. The package itself is unchanged. -->

TorrServer updated from `MatriX.148` to `MatriX.149`.

### Changed

- **TorrServer:** updated to `MatriX.149`. It disables Multipath TCP as a
  security measure, counts allocated RAM piece buffers against the cache limit,
  adds a search bar and lazy poster loading to the web interface, and fixes
  Torznab hosts saved without `http://`. The package itself is unchanged.

## 2.17.148 (2026-10-31)

<!-- package-center: 1. Update to TorrServer MatriX.148. The package itself is unchanged. -->

TorrServer updated from `MatriX.147.2` to `MatriX.148`.

### Changed

- **TorrServer:** updated to `MatriX.148`. The package itself is unchanged.

## 2.17.147.2 (2026-10-29)

<!-- package-center: 1. Update to TorrServer MatriX.147.2. 2. Plex: pick libraries from a list loaded from Plex, scan automatically when a torrent is added or removed. 3. Fixed the 404 page in the Helper window after stopping and starting the package. 4. Package Center now shows what changed. -->

TorrServer updated from `MatriX.147.1` to `MatriX.147.2`.

### Added

- **Plex libraries from a list.** In the **Using FUSE with Plex** menu the button
  **Load libraries from Plex** shows the libraries with their type and folder;
  tick the ones that use the FUSE folder (those inside it are highlighted).
  Nothing ticked still means all libraries. The library IDs no longer have to be
  looked up by hand.
- **Plex scan when a torrent is removed.** The scan now runs after a torrent is
  removed from TorrServer too, so Plex drops the film. The new **Scan
  automatically** switch has two options, **when a torrent is added** and **when
  a torrent is removed**, both on by default.
- **What changed in Package Center.** The update list now shows a short
  description of the changes next to the update button.

### Fixed

- **404 in the Helper window after stopping and starting the package.** The nginx
  rule that DSM uses to open the Helper window is now kept while the package is
  stopped, so DSM no longer removes it and leaves nginx without it.

### Changed

- **TorrServer:** updated to `MatriX.147.2`.

## 2.16.147.1 (2026-10-23)

TorrServer updated from `MatriX.147` to `MatriX.147.1`.

### Changed

- **Plex scan log.** When several libraries are configured, the log now names
  every library that failed (`library 6: Not Found; library 9: ...`) and, after
  a failure, which libraries were scanned (`scan requested for library 4`).
  Before, only the first error was written and a working library left no trace.

## 2.15.147 (2026-10-16)

TorrServer updated from `MatriX.146.2` to `MatriX.147`.

### Changed

- **TorrServer:** updated to `MatriX.147`. The package itself is unchanged.

## 2.15.146.2 (2026-10-15)

TorrServer updated from `MatriX.146.1` to `MatriX.146.2`.

### Added

- **More users in the authentication menu.** Under the main user there is a
  collapsed menu **Additional users**: a scrolling list with a user name, a
  password and a remove button per row, so the Settings page does not grow.
  Passwords of existing users stay hidden and unchanged until retyped. Duplicate
  names, a colon in a name and a missing password are refused with a message.
- **Reverse proxy address.** A collapsed menu **Reverse proxy** in the HTTPS
  block takes the address TorrServer is published at, for example
  `https://torr.example.com`. The Status page then shows **Open via proxy** that
  opens it, because the link built from the DSM address and the TorrServer port
  does not work behind a reverse proxy.

### Changed

- **TorrServer:** updated to `MatriX.146.2`.
- **Logs** open on the newest lines, also after Refresh, instead of at the top
  of the file.
- **Plex instructions** use the names of the Plex settings as Plex shows them
  in Russian, Ukrainian, Lithuanian and Polish, and say that the intro and
  credits markers exist only with Plex Pass.

## 2.14.146.1 (2026-10-12)

TorrServer updated from `MatriX.146` to `MatriX.146.1`.

### Changed

- **TorrServer:** updated to `MatriX.146.1`.
- **Plex instructions:** the advice about **Show only active torrents** now says
  that it is a setting in the TorrServer web interface, with the name used there.

## 2.13.146 (2026-10-11)

TorrServer stays at `MatriX.146`.

### Changed

- **Plex menu under the FUSE checkbox.** Everything about Plex now sits in one
  collapsed menu, **Using FUSE with Plex**: the scan option, address, token,
  library IDs and the instructions. A menu for another media server can be added
  below it in the same way.
- **Several Plex libraries.** Library IDs take a comma-separated list, for
  example `4,6` for series and movies. Empty means every library. The hint now
  says the ID is the number after `source=` in the Plex Web address.
- **SSL certificate instructions** moved from a separate block under the buttons
  into a collapsed menu inside the HTTPS block.

## 2.12.146 (2026-10-11)

TorrServer stays at `MatriX.146`.

### Added

- **Plex library scan when a torrent is added.** Under the FUSE checkbox in the
  Settings: Plex address, Plex token and Library ID. The Helper watches the
  torrent list and asks Plex to scan the library a few seconds after a new
  torrent appears and once more about 45 seconds later, so Plex finds it
  without a scheduled scan. The token and the library are checked with Plex
  when the settings are saved, the token is stored in a file only the package
  user can read, and the result is written to the TorrServer log.

### Changed

- **New package icon:** the TorrServer plate in the Synology style, in the
  Package Center and in the Helper's window icons.
- **FUSE recommendations for Plex rewritten.** They now list every Plex setting
  that reads the virtual files in full (video preview and chapter thumbnails,
  intro and credits markers, loudness analysis, extensive media analysis during
  maintenance) and **Empty trash automatically after every scan**, which can
  delete items and their watch progress when a scan runs while the FUSE folder
  is empty.

## 2.11.146 (2026-10-10)

TorrServer stays at `MatriX.146`.

### Changed

- **Information card:** the link buttons are now equal tiles (two columns, one
  column on a narrow window), "SPK Project" is called "TorrServer DSM Project"
  in all languages, and a new tile supports the TorrServer DSM project (domain and repository
  hosting). A "Support" section is added to the README.
- **Status page: with Force HTTPS the HTTP row no longer says "Disabled".** The
  HTTP port still answers, but only with a redirect, so the row now reads for
  example "8090, redirects to HTTPS".

### Added

- **HTTPS only.** A new option passes `--https-only` to TorrServer: the HTTP
  port is not opened at all, so not even a redirect is served and no request or
  password can reach TorrServer over plain HTTP (with Force HTTPS a client
  first talks to the HTTP port and is only then redirected). Use it with a
  trusted certificate; with the self-signed one players and TVs will not play.
  It excludes Force HTTPS and the HTTP stream links, and the HTTP port is left
  out of the DSM firewall rule.
- **Keep stream links on HTTP for players and TVs.** A new option next to
  "Force HTTPS" passes `--http-media` to TorrServer: everything is still
  redirected to HTTPS, but stream links (`/stream`, `/play`, playlists) stay on
  plain HTTP, so players and TVs that cannot use HTTPS keep working. Streams
  and the password of HTTP authentication are then not encrypted, so use it on a
  trusted home network only. The option is available only together with
  Force HTTPS.

## 2.10.146 (2026-10-10)

TorrServer stays at `MatriX.146`.

### Changed

- **The folder chooser warns about folders the TorrServer user cannot write
  to.** Such folders are marked "no write access" in the list, and choosing one
  shows the warning before Save, not after. The message now names the folder
  and the shared folder that needs the Read/Write permission (for example
  `/volume1/docker/PlexTorr` and `docker`), so it is clear what to fix in DSM.
- Folder names in the chooser are never translated (a folder called `Status`
  stays `Status`).
- The hint at the top of Settings is now one sentence: click Save, then
  Restart (all changes need a restart).
- Internal cleanup of the package scripts (a duplicate variable and an
  outdated comment removed); behaviour is unchanged.

## 2.9.146 (2026-10-10)

TorrServer stays at `MatriX.146`.

### Fixed

- **The Helper window said "Sorry, the page you are looking for is not found"
  after the first install** (seen on DSM 7.3.2 and 7.4.1). DSM links the
  package's nginx rule but, as its documentation says, does not reload nginx
  by itself. The package now declares `instuninst_restart_services =
  nginx.service` in its `INFO`, the way DSM provides for this, so DSM reloads
  nginx when the package is installed or removed. No root script is involved.
  If you already hit it, run `sudo synosystemctl reload nginx` once.

## 2.8.146 (2026-10-09)

TorrServer stays at `MatriX.146`.

### Changed

- **Nothing in the package runs as root any more.** The package works the way
  DSM intends: with the reduced rights of its own `TorrServer` user. The
  scripts `certificate-helper`, `prepare-directory` and `setup-permissions`
  and the sudo rule are gone, and so is everything in the Helper that depended
  on them (permission check, **Check permissions** button, root fallback for
  folders). A folder the service user cannot write to is fixed the standard DSM
  way (Control Panel, Shared Folder, Edit, Permissions, System internal user),
  as the Helper explains.
- **The SSL Certificate card is a manual.** The certificate source choice
  (self-signed, DSM certificate, manual paths) is removed: the certificate is
  set on TorrServer's own page (**Settings, Additional, HTTPS**). The card
  explains the manual upload and two ways to keep the certificate renewed:
  a DSM reverse proxy, or a Task Scheduler task with a ready script that copies
  the DSM certificate to a folder TorrServer can read. The README describes
  both in detail.

- **Package description.** Package Center now shows a short description of
  TorrServer's main features (English, Russian and Polish) instead of
  "TorrServer, torrent to http.".

### Upgrading

- A `server.pem` / `server.key` copied by an earlier version stays and keeps
  working, but nothing renews it any more. Move to a reverse proxy or the
  Task Scheduler script before it expires.
- The old sudo rule is left behind because the package cannot remove it
  without root. Delete it once: `sudo rm -f /etc/sudoers.d/TorrServer`.
- The settings files `torrserver.ssl.mode`, `torrserver.ssl.cert` and
  `torrserver.ssl.key` are removed on upgrade.

## 2.7.146 (2026-10-09)

TorrServer stays at `MatriX.146`.

### Fixed

- **A FUSE folder that could not be opened.** When TorrServer ended without
  releasing its FUSE mount (killed, crashed, or the folder was changed while
  Plex or Docker still used it), the mount was left behind with nothing serving
  it, and the folder could not be opened at all, not even in File Station.
  The package now removes such leftover mounts every time TorrServer starts,
  restarts or stops (never while TorrServer is running), and writes what it
  did to `TorrServer.log`. If one cannot be removed, the log gives the command
  to run by hand (`umount -l <mount point>`).

## 2.6.146 (2026-10-09)

TorrServer updated from `MatriX.145.2` to `MatriX.146`.

### Changed

- **One log file.** `TorrServer.log` now holds everything: TorrServer, the
  start / stop / restart scripts, the Helper and the certificate script, all in
  TorrServer's own line format. It is no longer wiped when the service starts,
  so what happened before a crash is still there, and it can be read or
  downloaded while TorrServer is stopped. The Logs tab lists the log and its
  rotated copies. `service.log` and `Helper.log` are removed on upgrade.
- **Status page:** separate **HTTP** and **HTTPS** rows with their ports or
  "Disabled" (with "HTTPS only" the stale HTTP port is gone), new **Directory**
  and **FUSE** rows, and the NAS memory (**Memory**).
- When TorrServer has stopped, the status page shows a **Start** button on the
  right of the status card (where the Open buttons are while it runs), with
  the last lines of the log below the status. The page notices a stop or
  start done elsewhere (TorrServer's own page, a crash) and updates by itself.
- **DSM keeps the package "Running" while the Helper runs**, even if TorrServer
  itself is stopped, so the desktop icon does not disappear and the Helper
  window stays reachable to start TorrServer again. "Start" in Package Center
  starts TorrServer next to the running Helper.
- Log lines and folder names are no longer run through the translation (a
  log line "Starting ..." could show up as "Запуститьing ..." in Russian).
- **Settings:** the Save / Restart bar stays at the bottom of the window, the
  language is one compact row, and the card titles and the side menu use one
  set of line icons instead of mixed symbols.
- **Certificate:** choosing "TorrServer's own (self-signed)" again after the
  DSM or own-files certificate now really switches back; the copied
  certificate used to stay in place and kept being served.
- **Certificate uploaded in TorrServer 146:** while a certificate uploaded on
  TorrServer's own web page is in use (it takes priority), the SSL card on the
  Settings page says so and the certificate source cannot be changed there.
  After TorrServer is switched back to its self-signed certificate, the choice
  (TorrServer, DSM, own paths) is available again.
- **"Manual paths" certificate source is gone** from the Settings page: since
  TorrServer 146 an own certificate is uploaded (or pointed to) on TorrServer's
  own page (Settings, Additional, HTTPS). An installation that already uses
  manual paths keeps working and keeps the option.
- **Python 3:** the Helper looks for Python in `/bin`, `/usr/bin` and the
  Python 3 package. If none is found the installation stops with a message
  that says what to install (and the log says so as well), instead of
  installing a package whose window cannot open.

## 2.5.145.2 (2026-10-08)

TorrServer itself is unchanged (`MatriX.145.2`).

### Changed

- **Settings are reorganized.** Authentication now comes before HTTPS and SSL.
  The DSM permission instructions moved into the SSL Certificate card instead
  of a separate window, and the media server recommendations window is gone:
  ticking **FUSE** shows a short inline hint for Plex and Emby.
- The TorrServer folder help now explains that the folder is optional and that
  the disk cache is switched on in the TorrServer web interface.
- When TorrServer is stopped, the status page shows the last lines of its log
  and a **Start** button.
- **Restart from the Helper no longer needs root.** The Restart button is
  always available. It stops and starts only the TorrServer process (the
  Helper keeps running) and reads the saved settings again, so a new port,
  HTTPS or password takes effect. TorrServer gets time to shut down cleanly
  before it is killed.
- While TorrServer restarts, the status page shows **Restarting** and updates
  itself when TorrServer is back.
- The TorrServer folder is optional: the port, password and HTTPS can be saved
  without choosing one. Only FUSE still needs a folder.
- The package no longer ships the root restart service
  (`pkg-TorrServer-restart.service`) or the `restart-package` script, and the
  optional sudo rule no longer lists it. An existing rule keeps working; run
  `setup-permissions` again to drop the old entry.
- The optional permission is now needed only for DSM / manual certificates and
  for folders the service user cannot write to; the texts in all five languages
  say so.
- The service log no longer repeats sudo's "a password is required" line when
  the optional permission is not configured.

## 2.4.145.2 (2026-10-08)

TorrServer itself is unchanged (`MatriX.145.2`).

### Changed

- **Restart from the Helper no longer needs root.** The Restart button is
  always available. It stops and starts only the TorrServer process (the
  Helper keeps running) and reads the saved settings again, so a new port,
  HTTPS or password takes effect. Concurrent restarts are serialized and a
  stale pid file is handled.
- The package no longer ships the root restart service
  (`pkg-TorrServer-restart.service`) or the `restart-package` script, and the
  optional sudo rule no longer lists it. An existing rule keeps working; run
  `setup-permissions` again to drop the old entry.
- The optional permission is now needed only for DSM / manual certificates and
  for folders the service user cannot write to; the texts in all five languages
  say so.
- While TorrServer restarts, the status page shows **Restarting** and updates
  itself when TorrServer is back (before, it jumped to a stale page and the new
  port only appeared after switching tabs).
- The TorrServer folder is optional: the port, password and HTTPS can be saved
  without choosing one. Only FUSE still needs a folder.
- The service log no longer repeats sudo's "a password is required" line when
  the optional permission is not configured.

## 2.3.145.2 (2026-10-07)

TorrServer itself is unchanged (`MatriX.145.2`).

### Security

- **The Helper now requires a DSM administrator session.** Before, the page was
  served to anyone who could reach the DSM port, because nginx does not check
  the DSM login for that path. Everyone else gets `403`; if the session cannot
  be verified, nobody gets in. Refusals are logged to `service.log`.
- The Helper listens on `127.0.0.1` only (it used to listen on all interfaces)
  and port 42777 is no longer opened in the firewall configuration.
- State-changing requests must come from the same origin (CSRF protection);
  request size is limited; responses are not cached and cannot be framed by
  other sites.
- The root helper scripts refuse paths containing `..` and symbolic links
  (they could be used to read or create files outside the intended folders).
- `accs.db` is written atomically with mode `0600`; other TorrServer accounts in
  it are no longer overwritten.
- The DSM system certificate is no longer copied over TorrServer's own
  `server.pem` / `server.key` in the self-signed mode; certificates are
  installed as a pair.

### Changed

- **No root needed for everyday use.** The settings form was entirely locked
  until a sudo rule was configured. Port, password, HTTPS with the built-in
  certificate and FUSE now work immediately, and the Helper creates the
  `Cache` / `FUSE` folders itself when the service user may write there.
  Only restart from the Helper, DSM / manual certificates and folders the
  service user cannot write to still need the optional permission.
- When the service user cannot write to the chosen folder, the Helper explains
  how to grant access in DSM instead of showing a raw `sudo` error.
- Saving the cache folder no longer resets TorrServer's other settings, and it
  is applied automatically when TorrServer is not running at the moment.
- The service output now goes to `service.log`; `TorrServer.log` is no longer
  truncated on every start. Both logs are rotated.
- Removed code and files left over from older versions that the package no
  longer needs (DSM 6 handling, an unused `cache.path` file, unused dashboard
  code). Obsolete files are cleaned up on upgrade.

### Fixed

- Settings left over from older versions are cleaned up on upgrade (obsolete
  files, stale certificates). A **Reset package settings** option was added to
  the upgrade wizard.
- Translations could change form values, paths, JavaScript names and the logo
  image; only visible text is translated now.
- Error messages were partly in English in the other languages (for example
  "Веб-порт 42777 is reserved ..."). All messages and the access-denied page
  are now translated completely, and the instructions name DSM's screens the
  way DSM itself does: Russian «Планировщик задач» instead of «Диспетчер
  задач», Polish „Harmonogram zadań"; for Ukrainian and Lithuanian, which DSM
  does not offer, DSM's English names are kept.
- Checking the HTTPS port no longer blocks saving when HTTPS is off; user names
  containing `:` are rejected; folders containing spaces are rejected (they
  broke the FUSE option).
- The Helper no longer fails with a blank window or a missing session token
  inside the DSM desktop.

### Build and CI

- Downloaded binaries are cached per TorrServer version, written atomically,
  and can be pinned with SHA-256 sums (`make checksums`).
- Unit and script tests run for every pull request and before every release.

### Upgrade notes

- Reload DSM (**Ctrl+Shift+R**) after upgrading.
- The optional sudo rule is not refreshed by an upgrade. If you enabled it with
  an older version and want the optional features, run `setup-permissions`
  again from DSM Task Scheduler.
- The Helper needs a DSM administrator account.
- If you installed 2.2.145.2: its upgrade did not clean up leftovers of older
  versions (old files stayed behind). Upgrading to this release repairs that
  automatically.
- **HTTPS in the self-signed mode:** an older version copied the DSM certificate
  over TorrServer's own `server.pem` / `server.key`. The upgrade removes that
  copy, so TorrServer generates its own self-signed certificate again and
  clients may show a certificate warning once. To keep using the DSM
  certificate, choose **DSM certificate** in the Helper (this needs the optional
  permissions).

## 2.2.145.2 (2026-10-06)

Replaced by the release above. The clean-up of leftovers during an upgrade did
not run in this release, so old files stayed behind. Upgrade to the newer
release; it repairs this automatically.
