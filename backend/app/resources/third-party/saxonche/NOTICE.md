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
  contains the Java engine source used for this release.
- [SaxonC-HE 13.1.1 SDK downloads](https://downloads.saxonica.com/SaxonC/HE/13/index.html)
  include the platform-specific native API source under the SDK's src directory.
- [SaxonC-HE 13.1.1 Python distribution](https://pypi.org/project/saxonche/13.1.1/)
  contains the wheel used by PrintOps and identifies the Python API documentation.

When updating the pinned dependency, verify the upstream notices and the
source references for the new version and update this directory.
