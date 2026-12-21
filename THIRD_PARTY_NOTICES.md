# Third-party notices

MPA-Corpus is licensed under the Apache License 2.0 (`LICENSE`). It is built on open-source software. Almost all of it is under permissive licences
(MIT, BSD, Apache-2.0, ISC, PSF and similar), whose copyright notices travel with each package:
in the `*.dist-info` directory of every Python distribution in an image, in the `LICENSE` file of
every npm package and Rust crate. This file names what asks for more than that: the
dependencies under a weak copyleft licence, and the separate programs that the container images
carry.

The guard `python/app/tests/test_no_dependency_is_copyleft.py` keeps the dependency half of this
list honest: a package under a copyleft licence that is not explained here fails the test suite
(docs/develop/testing.md, "Licences").

## Dependencies under a weak copyleft licence

Each is used unmodified, as a separate module or file, and loaded at run time. Weak copyleft
applies to the files of the library itself, not to the code that uses it. What it asks for:
keep the licence text and the copyright notice, say where the source is, and, for the LGPL, let
the user replace the library with another version (a Python module installed with pip or uv can
always be replaced).

| Package | Licence | Used by | Source |
|---|---|---|---|
| psycopg, psycopg-binary, psycopg-pool | LGPL-3.0-only | backend (`postgres` extra), Postgres driver and pool. The binary wheel bundles libpq (PostgreSQL licence) and OpenSSL (Apache-2.0). | https://github.com/psycopg/psycopg, https://github.com/psycopg/psycopg-pool |
| ldap3 | LGPL-3.0 | backend, sign-in with a directory account | https://github.com/cannatag/ldap3 |
| certifi | MPL-2.0 | backend and plugins, CA bundle (through requests and httpx) | https://github.com/certifi/python-certifi |
| orjson | MPL-2.0 AND (Apache-2.0 OR MIT) | backend (through langgraph and langsmith) | https://github.com/ijl/orjson |
| elkjs | EPL-2.0 OR GPL-3.0-or-later, used under **EPL-2.0** | web app, the pipeline editor's automatic layout (a lazily loaded chunk of the browser bundle) | https://github.com/kieler/elkjs |

Used only while building or testing, never shipped:

| Package | Licence | Role |
|---|---|---|
| lightningcss and its platform binaries | MPL-2.0 | CSS compiler inside vite and `@tailwindcss/vite` at build time; nothing of it is in the bundle |
| axe-core | MPL-2.0 | accessibility audits in the browser tests |

## Credits asked for in the documentation

PDF and picture support link only permissive libraries since 2026-12-16, when PyMuPDF
(AGPL-3.0) left the repository: PDFium through pypdfium2 (Apache-2.0 / BSD-3-Clause; its
`*.dist-info/licenses/BUILD_LICENSES` lists every bundled component), pdfplumber and pdfminer.six
(MIT), pypdf (BSD-3-Clause), Pillow (MIT-CMU) and resvg-py (MIT; resvg Apache-2.0 OR MIT). Their
notices travel in their wheels, like every other package's. Two components that the PDFium build
and Pillow's wheels bundle ask, in addition, for a sentence in the documentation of a program
that uses them in binary form; this is it:

- Portions of this software are copyright © The FreeType Project (https://freetype.org). All
  rights reserved. (FreeType, under the FreeType License.)
- This software is based in part on the work of the Independent JPEG Group. (libjpeg-turbo,
  under the IJG License and BSD-3-Clause.)

## Separate programs in the images

These are not linked into MPA-Corpus. They run as programs of their own (or as a server reached
over the network) and keep their own licences; together with MPA-Corpus they form an aggregate.
What distributing them asks for is a notice and a pointer to their source; for the
GPL-family programs, the offer of the exact source of the version shipped.

| Component | Licence | Where | Obligation and source |
|---|---|---|---|
| PostgreSQL 18 (official image `postgres:18.7-trixie`, pinned by digest) | PostgreSQL licence; Debian base: mixed, including GPL and LGPL packages | the database server of the Helm chart and of Docker Compose (`deploy/Dockerfile.postgres`), used over SQL only; the contrib modules `pg_trgm` and `unaccent` come with it | Notice. Source: https://www.postgresql.org/ftp/source/ and the PGDG Debian source packages of the same version; each Debian package's licence is in `/usr/share/doc/<package>/copyright` inside the image. |
| pg_textsearch 1.6.1 (Tiger Data) | PostgreSQL licence | built into the database image (`deploy/Dockerfile.postgres`) from the release tarball, checked against its SHA-256; BM25 ranking for the Postgres search | Notice; the licence text is in the image under `/usr/share/doc/pg-textsearch/LICENSE`. Source: https://github.com/timescale/pg_textsearch/releases/tag/v1.6.1 |
| Tesseract OCR, Leptonica, language data `deu` and `eng` | Apache-2.0; Leptonica BSD-2-Clause style | PDF plugin image (Debian packages `tesseract-ocr`, `tesseract-ocr-deu`, `tesseract-ocr-eng`) | Notice. Source: https://github.com/tesseract-ocr/tesseract, http://www.leptonica.org, or the Debian source packages of the same version. |
| LibreOffice (writer, impress and calc, without a GUI) | MPL-2.0, some parts LGPL-3.0-or-later | `office-convert` helper image (Debian packages) | Notice and source pointer: https://www.libreoffice.org/about-us/source-code/ or the Debian source packages of the same version. |
| Liberation fonts 2 | SIL OFL-1.1 | `office-convert` helper image and image plugin image | Notice; the fonts may not be sold on their own. Source: https://github.com/liberationfonts/liberation-fonts |
| DejaVu fonts (`fonts-dejavu-core`) | Bitstream Vera Fonts licence, DejaVu changes public domain | image plugin image, the fonts resvg sets an SVG's text in | Notice; the fonts may not be sold on their own. Source: https://dejavu-fonts.github.io |
| RustFS (`rustfs/rustfs`) | Apache-2.0 | object storage of the Helm chart, referenced by digest | Notice. Source: https://github.com/rustfs/rustfs |
| BusyBox (`busybox:1.38`) | GPL-2.0-only | init container of the Helm chart, upstream image, unmodified | Source of the version used: https://busybox.net/downloads/ |
| Debian base system (`python:3.13-slim`) | mixed, including GPL and LGPL packages | every Python image (backend, plugins, helper) | Each package's licence is in `/usr/share/doc/<package>/copyright` inside the image; sources at https://snapshot.debian.org/package/<source>/<version>/ |
| nginx (`nginxinc/nginx-unprivileged`, Alpine) | BSD-2-Clause; Alpine base: BusyBox GPL-2.0, musl MIT | gateway image | Notice; sources at https://nginx.org and https://pkgs.alpinelinux.org |

## Data

- `python/plugin-sdk/src/mpa_plugin_sdk/glyphs.py` and `python/corpus-pipeline/src/mpa_corpus/spelling.py`
  carry Adobe's Symbol font encoding (code position to Unicode), from Adobe's published glyph
  list and encoding files, which Adobe licenses under a BSD-3-Clause style licence:
  https://github.com/adobe-type-tools/agl-aglfn
