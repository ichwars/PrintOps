# SaxonC-HE 13.1.1

PrintOps includes the upstream saxonche Python wheel for the XSLT validation of
electronic invoices. The wheel is installed unchanged. PrintOps selects the
Home Edition when creating the processor.

Saxonica identifies the Mozilla Public License 2.0 as the primary license
for SaxonC-HE. The accompanying notices in this directory are copied from
the vendor SDK for this release. They also cover the notices supplied for
JLine and XML Resolver. [Saxonica product and license information](https://www.saxonica.com/html/saxon-c/index.html)

## Source and distribution

- [SaxonJ 13.1 source archive](https://github.com/Saxonica/Saxon-HE/releases/download/SaxonHE13-1/saxon13-1source.zip)
  contains the Java engine source used for this release. The SDK compiles it
  with GraalVM `native-image` into `libsaxonc-core-he`, which ships inside
  every wheel.
- [SaxonC-HE 13.1.1 SDK downloads](https://downloads.saxonica.com/SaxonC/HE/13/index.html)
  include the platform-specific native API source of `libsaxonc-he` under the
  SDK's `src/lib` directory (C and C++ sources with CMake build files).
- [SaxonC-HE 13.1.1 Python distribution](https://pypi.org/project/saxonche/13.1.1/)
  contains the wheel used by PrintOps and identifies the Python API
  documentation. The Python bindings are generated with Cython; every wheel
  ships the generated translation unit `saxonc/saxonc.cpp` together with the
  Cython support headers. Saxonica builds the wheels through the public
  [BuildWheels](https://github.com/Saxonica/BuildWheels) CI; the original
  Cython source lives in the vendor's private development tree.

## Security note

The 13.1.1 wheel metadata documents the eMudhra CA bundle advisories
CVE-2026-91403 and CVE-2026-114820 for the GraalVM certificate bundle: the
vendor lists versions 12.6 through 12.10, 13.0, and 13.1 as vulnerable, and
13.1.1 is rebuilt with the mitigation that removes the impacted root
certificates. The upgrade from the previous 13.0.0 pin picks up this fix.

When updating the pinned dependency, verify the upstream notices and the
source references for the new version and update this directory.
