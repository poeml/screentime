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

Archive member order, owners and mtimes are normalized. Byte-for-byte
reproducibility is not established (gzip headers and source changes matter).
The current generator can change the orig tarball even at the same upstream
version; fixing upstream/revision separation remains packaging work.

## OBS targets and status

Debian_13 (x86_64, aarch64) and Debian_Unstable (x86_64) are active in recent
builds; Debian_12 is disabled. See actual results rather than assuming an
available binary repository.

```bash
osc results home:poeml screentime
osc remotebuildlog home:poeml screentime Debian_13 x86_64
```

Use [APT setup](../../docs/setup.md#1-package-repository) to install packages.
The package list is derived from debian/control; the current seven packages
include authority, client, web, probe, loadtest, setup and GNOME display.
A separate PAM module is not implemented.

## GitHub Actions

The OBS packages workflow builds the exact generated source package inside
Debian 13, including the usual Debian regression tests. It does not publish
on ordinary commits. Use Actions > OBS packages > Run workflow on main,
leaving publish unchecked to test. Alternatively change the single line in
packaging/obs/release-request to "check VERSION" with the changelog version.
Changing that file to "publish VERSION" explicitly requests publication.
An optional retry-N token can trigger a new run for a failed pre-upload
attempt without changing version. Once OBS has committed that version,
use a new version for a new upload. A docs-only push does not release.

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
