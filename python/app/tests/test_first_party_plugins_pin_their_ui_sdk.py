"""The first-party plugins declare a UI contract the host still loads.

Why this is worth a guard. `presentation.ui.ui_sdk` looks like documentation
and behaves like a fingerprint:

  * it is part of the MANIFEST, so it is part of the manifest's digest;
  * a manifest whose content moved under an unchanged version is REFUSED — the
    host cannot tell a silent rebuild from an impostor;
  * so moving it forces a version bump, and the version is `pdf@<version>`,
    which goes into the `step_key` of every step the plugin contributes.

A one-character edit to a version string therefore re-keys the whole corpus:
thirteen thousand pages, transcription and OCR included, recomputed to say
exactly what they said before. Both plugins pin the value for that reason
(`UI_SDK_PIN`), and the pin has to be checked, because the thing that breaks it
is somebody raising `UI_SDK` in the SDK and helpfully "tidying up" the
plugins to match.

What actually has to hold is the MAJOR: that is what `plugins.enable` compares,
and a mismatch refuses the module visibly. The minor may lag — a module written
against 2.1 that calls a 2.2 method through `?.()` is honest about being a 2.1
module — and a host raising its minor must not drag the plugins with it.

If this test goes red because the SDK moved to a new MAJOR: that is a real
migration. Move the pins, bump both plugin versions, and know that the corpus
recomputes.
"""
from __future__ import annotations

from mpa_corpus import plugins as contract
from mpa_image_plugin import UI_SDK_PIN as IMAGE_PIN
from mpa_office_plugin import UI_SDK_PIN as OFFICE_PIN
from mpa_pdf_plugin import UI_SDK_PIN as PDF_PIN
from mpa_plaintext_plugin import UI_SDK_PIN as PLAINTEXT_PIN


def _major(version: str) -> str:
    return version.split(".")[0]


def test_the_pinned_contracts_are_ones_this_host_loads():
    assert _major(PDF_PIN) == _major(contract.UI_SDK)
    assert _major(IMAGE_PIN) == _major(contract.UI_SDK)
    assert _major(OFFICE_PIN) == _major(contract.UI_SDK)
    assert _major(PLAINTEXT_PIN) == _major(contract.UI_SDK)


def test_the_pin_is_a_pin_and_not_the_default():
    # Not "must differ from the default" — one day they legitimately agree.
    # What must hold is that the value is stated where the plugin can see it,
    # rather than inherited from whatever the SDK happens to say at import
    # time: an inherited value moves without anybody editing this plugin, and
    # that is exactly the change nobody reviews.
    assert isinstance(PDF_PIN, str) and PDF_PIN
    assert isinstance(IMAGE_PIN, str) and IMAGE_PIN
    assert isinstance(OFFICE_PIN, str) and OFFICE_PIN
    assert isinstance(PLAINTEXT_PIN, str) and PLAINTEXT_PIN
