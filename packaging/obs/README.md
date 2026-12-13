# Building on the openSUSE Build Service

The project is published from OBS as `home:poeml/screentime`, so a test
install on the test machine is one `apt` command away.

## Why a generated `.dsc`

OBS's Debian builder takes a source package: a `*.dsc` plus the files it
references, unpacked with `dpkg-source`. It uses the dsc's `Build-Depends` to
populate the build environment, and `dpkg-checkbuilddeps` then compares that
list against `debian/control`. Two lists that disagree produce a build failure
that looks unrelated to its cause — the first attempt here aborted with
"unmet build dependencies: python3-all" for exactly that reason.

`make-dsc.py` therefore generates the source package *from* `debian/control`
and `debian/changelog`: version, maintainer, homepage, build dependencies and
package list are all read out of the repository. There is nothing to keep in
sync by hand, and the script needs no `dpkg-dev` — only `python3`.

```bash
packaging/obs/make-dsc.py --out build/obs
```

Three files land in `build/obs/`:

| File | Content |
| --- | --- |
| `screentime_<upstream>.orig.tar.gz` | the repository, without `.git/` and `debian/` |
| `screentime_<version>.debian.tar.xz` | `debian/`, prefix stripped |
| `screentime_<version>.dsc` | the manifest, unsigned |

The tarballs are byte-reproducible: file order is sorted, owners are root and
mtimes are fixed, so a rebuild of unchanged sources produces identical
checksums.

## Upload

```bash
osc checkout home:poeml && cd home:poeml/screentime
/path/to/screentime/packaging/obs/make-dsc.py --out .
osc add *.dsc *.tar.gz *.tar.xz
osc commit -m "screentime 0.1.6"
```

The project already carries `Debian_13` (x86_64, aarch64), `Debian_12` and
`Debian_Unstable` repositories.

```bash
osc results home:poeml screentime
osc remotebuildlog home:poeml screentime Debian_13 x86_64
```

## Installing the result

```bash
echo 'deb http://download.opensuse.org/repositories/home:/poeml/Debian_13/ /' \
  | sudo tee /etc/apt/sources.list.d/home:poeml.list
curl -fsSL https://download.opensuse.org/repositories/home:poeml/Debian_13/Release.key \
  | gpg --dearmor | sudo tee /etc/apt/trusted.gpg.d/home_poeml.gpg > /dev/null
sudo apt update && sudo apt install screentime-probe
```

## What is not built here

The client, the server and the PAM module do not exist yet. When the PAM
module arrives, this project will need a second package built per
architecture, and the dsc will have to list more than one binary stanza —
`make-dsc.py` already derives `Binary:` and `Package-List:` from all stanzas
in `debian/control`, so only `debian/control` has to change.

## GitHub Actions

The OBS packages workflow builds the exact generated source package inside
Debian 13, including the usual Debian regression tests. It does not publish
on ordinary commits. Use Actions > OBS packages > Run workflow on main,
leaving publish unchecked to test. Alternatively change the single line in
packaging/obs/release-request to "check VERSION" with the changelog version.
Changing that file to "publish VERSION" explicitly requests publication.

For publication, configure OBS_USER and OBS_PASSWORD as repository Actions
secrets, preferably using a dedicated OBS account limited to the package.
Never commit credentials or put them in the release request. The workflow
passes credentials only to the upload step, creates a temporary mode-0600
osc configuration outside the checkout, and removes it on exit. The build job
has no OBS credentials. Repository write access is trusted; review workflow
changes before enabling publication.

The upload job requires a strictly newer Debian version than the current OBS
source, preserves unrelated OBS files, and refuses links or source services.
It waits for OBS build results; publication of APT indexes can lag successful
builds. Keep manual osc changes and automated publication separate.
