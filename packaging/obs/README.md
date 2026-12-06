# Building on the openSUSE Build Service

The project lives in OBS so that a test package is one `zypper`/`apt` command
away on the test machine. Home project: `home:poeml`.

## Why the sources are extracted, not tarballed

The `debian/` directory is part of this repository. OBS's Debian builder
either wants a ready-made `*.dsc` or a source tree with `debian/` in it. The
`_service` file therefore uses `obs_scm` with `extract`, which unpacks the
repository into the package directory instead of producing an orig tarball.
The result is that `debian/` is never duplicated and never drifts.

`mode="disabled"` means the service does not run on upload: the checkout is
fetched manually (see below). Enable it (`mode="server"`) once the repository
is public and the `revision` is a tag, so that OBS pulls updates by itself.

## First upload

```bash
osc checkout home:poeml
cd home:poeml
osc mkpac screentime
cd screentime
cp /path/to/screentime/packaging/obs/_service .
osc add _service
osc service manualrun          # fetch sources into the working copy
osc addremove
osc commit -m "Initial package: screentime-probe 0.1.0"
```

Enable the Debian 13 repository for the project (or build directly against
`Debian:13`) in the OBS web UI, then:

```
osc results home:poeml screentime
```

## The package

`screentime-probe` is architecture `all` and installs no service. It is safe
to install on a running system and leaves nothing behind after removal, which
is what the stage 0.1 measurements need.

## Once a release tag exists

Change `_service` to follow tags and point `revision` at the tag:

```xml
<param name="revision">v0.1.0</param>
<param name="versionformat">@PARENT_TAG@~git@TAG_OFFSET@</param>
<param name="versionrewrite-pattern">v(.*)</param>
<param name="extract">screentime-@VERSION@</param>
```

and raise `debian/changelog` to the released version in the same commit.
