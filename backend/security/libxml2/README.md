# libxml2 CVE-2026-6653 backport

Debian 13 does not ship a vendor fix for this issue. This recipe rebuilds the
exact deployed Debian source with Ubuntu's official security backport. It does
not change the base distribution, Chromium, Python's bundled lxml, or application
code. The package gets an explicit local revision rather than a forged vendor
version.

- Debian source: `2.12.7+dfsg+really2.9.14-2.1+deb13u3`.
- Local revision: `+security20261203.1`.
- Upstream fix: <https://github.com/GNOME/libxml2/commit/463bbeeca1805b5c4828f50d0fefc4eebaf620df>.
- Ubuntu advisory: <https://ubuntu.com/security/notices/USN-8456-1>.
- Patch archive: `libxml2_2.9.14+dfsg-1.3ubuntu3.10.debian.tar.xz` from Ubuntu's official archive.

`build.sh` verifies source and patch SHA-256 values, applies the patch without
fuzz, builds Debian packages and explicitly runs the upstream test suite. Only
the runtime package and its provenance record enter the application image.
The install refuses to downgrade a newer vendor package; revisit this backport
when Debian releases a newer source revision.

The DFSG source archive omits test fixtures. The build restores missing `test/`
and `result/` files from GNOME's checksum-verified 2.9.14 release, preserving
Debian's added regression cases. Fixtures remain in the build stage. The optional
W3C XML conformance archive is absent, so that sub-suite runs zero tests.

Build a patch-only candidate from the deployed image:

```sh
docker build -t fm-libxml2-candidate backend/security/libxml2
```

Run the regression against both baseline and candidate, with no network and
bounded memory. The baseline must fail the amplification test; the patched
library must reject the amplification while accepting a normal internal entity.
This exercises the changed entity handling, not the exact reported UAF proof of
concept. Run upstream tests and browser/PDF smoke checks as well.

```sh
docker run --rm --network none --read-only --cap-drop ALL --memory 512m \
  --mount type=bind,src="$PWD/backend/security/libxml2/test_entity_amplification.py",dst=/test.py,readonly \
  --entrypoint python fm-libxml2-candidate /test.py
```

The old SONAME is retained, but the patch extends public structures. SONAME
equality alone is not proof of ABI compatibility. Verify existing consumers,
including Chromium and Camoufox, before deployment.

`smoke_runtime.py` exercises Chromium and Camoufox HTML/XML parsing, Chromium PDF
generation, Poppler text extraction, lxml and pyheif. Run it in both images with
`--network none --read-only --cap-drop ALL --security-opt no-new-privileges`,
`--tmpfs /tmp:rw,nosuid,nodev,size=512m,mode=1777 --shm-size 256m -e HOME=/tmp`,
and `--entrypoint /app/.venv/bin/python`. Mount the script read-only as `/smoke.py`
and pass `/smoke.py` after the image. Camoufox uses the installed binary and
explicit launch options; fingerprint generation and external crawling are outside
this offline check.

Debian vulnerability databases may continue to report this CVE for a local
revision. `provenance.json` records the actual fix. Keep raw scanner findings;
do not broadly ignore the CVE or claim a scanner-clean image based on the patch.
