#!/bin/sh
set -eu

base_version=2.12.7+dfsg+really2.9.14-2.1+deb13u3
patched_version=${base_version}+security20261203.1
cd /security
printf '%s\n' '6c2b8a7b6fa470efcb1854e5c73bd7e1ae1663d8b111e27ce9232bbc1fe44f54  CVE-2026-6653.patch' | sha256sum -c -

# APT authenticates the source index; hashes also pin the exact source inputs.
sed -i 's/^Types: deb$/Types: deb deb-src/' /etc/apt/sources.list.d/debian.sources
apt-get update
apt-get install -y --no-install-recommends dpkg-dev devscripts quilt xz-utils
apt-get build-dep -y --no-install-recommends "libxml2=$base_version"
mkdir /build
cd /build
apt-get source --download-only "libxml2=$base_version"
sha256sum -c /security/debian-source.sha256
dpkg-source -x "libxml2_${base_version}.dsc"
cd libxml2-2.12.7+dfsg+really2.9.14

# Debian's DFSG repack omits test/result fixtures. Restore only missing fixtures
# from the checksum-verified upstream release, preserving Debian regression cases.
python - <<'PY'
import hashlib
import urllib.request
from pathlib import Path

data = urllib.request.urlopen(
    'https://download.gnome.org/sources/libxml2/2.9/libxml2-2.9.14.tar.xz', timeout=60
).read()
assert hashlib.sha256(data).hexdigest() == '60d74a257d1ccec0475e749cba2f21559e48139efba6ff28224357c7c798dfee'
Path('/build/upstream.tar.xz').write_bytes(data)
PY
tar --extract --xz --file=/build/upstream.tar.xz --strip-components=1 \
    --skip-old-files libxml2-2.9.14/test libxml2-2.9.14/result

patch --dry-run --batch --fuzz=0 -p1 < /security/CVE-2026-6653.patch
cp /security/CVE-2026-6653.patch debian/patches/CVE-2026-6653.patch
printf '%s\n' CVE-2026-6653.patch >> debian/patches/series
QUILT_PATCHES=debian/patches quilt push
DEBFULLNAME='Local Security Build' DEBEMAIL=root@localhost \
    dch --newversion "$patched_version" --distribution trixie --force-distribution \
    'Backport Ubuntu CVE-2026-6653 fix without changing the base distribution.'
DEB_BUILD_OPTIONS=parallel=2 dpkg-buildpackage -B -us -uc

# Packaging configures out of tree. Run the upstream suite explicitly there.
make -C builddir/main -j2 check
readelf -d debian/libxml2/usr/lib/x86_64-linux-gnu/libxml2.so.2.9.14 | grep 'SONAME.*libxml2.so.2'
mkdir /out
cp "/build/libxml2_${patched_version}_amd64.deb" /out/
cp /security/provenance.json /out/libxml2-security-backport.json
sha256sum /out/*.deb > /out/packages.sha256
