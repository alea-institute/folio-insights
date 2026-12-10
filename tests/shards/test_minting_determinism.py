"""Minting determinism — Hypothesis properties and directed vectors.

Covers CONTEXT D-02 (provenance-hash recipe: NFC + LF + trim + RFC 3986), the
Phase 04 D-01 hex32 width amendment, and the D-08 internal-CRLF fold.

Phase 2 is the first hypothesis adopter in the repo (per 02-PATTERNS.md). The
``@settings(max_examples=1000, deadline=None)`` matches the D-02 "1000 random
runs" language; ``deadline=None`` avoids per-example 200 ms deadline flakes
on slow CI under complex unicode inputs.
"""
from __future__ import annotations

import unicodedata

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from folio_insights.shards import (
    atomic_proposition_key,
    mint_atomic_shard_iri,
    mint_shard_iri,
)

pytestmark = pytest.mark.shards


# ── Property test: 1000 random (uri, span) pairs → deterministic output ──


@settings(max_examples=1000, deadline=None)
@given(
    scheme=st.sampled_from(["http", "https", "urn"]),
    host=st.text(
        alphabet="abcdefghijklmnopqrstuvwxyz0123456789-.",
        min_size=3,
        max_size=20,
    ).filter(lambda s: not s.startswith(".") and not s.endswith(".")),
    path=st.text(min_size=0, max_size=50),
    span=st.text(min_size=0, max_size=200),
)
def test_mint_is_deterministic(scheme: str, host: str, path: str, span: str) -> None:
    """D-02: same (uri, span) → same (iri, hash) across repeated calls (1000 runs)."""
    uri = f"{scheme}://{host}/{path}" if scheme != "urn" else f"urn:{host}:{path}"
    iri_a, hash_a = mint_shard_iri(uri, span)
    iri_b, hash_b = mint_shard_iri(uri, span)
    assert iri_a == iri_b
    assert hash_a == hash_b
    assert iri_a.startswith("urn:folio:shard/")
    assert len(iri_a) == len("urn:folio:shard/") + 32
    assert len(hash_a) == 64
    assert all(c in "0123456789abcdef" for c in hash_a)


# ── Directed vectors: NFC / NFD / RFC 3986 / CRLF ──


def test_nfc_equals_nfd_normalization() -> None:
    """D-02: NFC 'café' and NFD 'café' (e + combining acute) yield same IRI."""
    nfc_span = unicodedata.normalize("NFC", "café")
    nfd_span = unicodedata.normalize("NFD", "café")
    assert nfc_span != nfd_span, "Precondition: NFC and NFD byte-differ"
    iri_a, hash_a = mint_shard_iri("urn:x:1", nfc_span)
    iri_b, hash_b = mint_shard_iri("urn:x:1", nfd_span)
    assert (iri_a, hash_a) == (iri_b, hash_b)


def test_nfc_equals_nfd_in_uri_components() -> None:
    """CR-01: NFC vs NFD inside the URI (path/host/query/fragment) yields the
    same IRI.

    Regression guard for the percent-encode-before-NFC bug: ``quote()`` turns
    non-ASCII bytes into ``%XX`` ASCII, so NFC applied after encoding is a no-op
    and an NFD URI minted a different IRI than its NFC equivalent — defeating
    D-02 determinism and the registry's content-addressed idempotency. The
    1000-run property test missed this (ASCII-only host alphabet, self-consistency
    only). ``_normalize_uri`` now NFC-normalizes each component before encoding.
    """
    nfc = unicodedata.normalize("NFC", "café")
    nfd = unicodedata.normalize("NFD", "café")
    assert nfc != nfd, "Precondition: NFC and NFD byte-differ"

    # path
    assert mint_shard_iri(f"https://x.com/{nfc}", "s") == mint_shard_iri(
        f"https://x.com/{nfd}", "s"
    )
    # host
    assert mint_shard_iri(f"https://{nfc}.com/p", "s") == mint_shard_iri(
        f"https://{nfd}.com/p", "s"
    )
    # query + fragment
    assert mint_shard_iri(f"https://x.com/p?q={nfc}#{nfc}", "s") == mint_shard_iri(
        f"https://x.com/p?q={nfd}#{nfd}", "s"
    )


def test_crlf_trimmed_from_span() -> None:
    """D-02: trailing CRLF in span is stripped via str.strip() before hashing."""
    iri_a, _ = mint_shard_iri("urn:x:1", "body text\r\n")
    iri_b, _ = mint_shard_iri("urn:x:1", "body text")
    assert iri_a == iri_b


def test_internal_crlf_normalized_to_lf() -> None:
    """D-08: internal CRLF / lone CR fold to LF -> same IRI as the LF form.

    Unlike test_crlf_trimmed_from_span (trailing CRLF caught by .strip()),
    this locks the *internal* line-ending fold so the same text with
    CRLF / CR / LF line endings hashes identically (SHARD-07).
    """
    iri_crlf, _ = mint_shard_iri("urn:x:1", "line one\r\nline two")
    iri_cr, _ = mint_shard_iri("urn:x:1", "line one\rline two")
    iri_lf, _ = mint_shard_iri("urn:x:1", "line one\nline two")
    assert iri_crlf == iri_lf == iri_cr


def test_rfc3986_case_fold_and_trailing_slash() -> None:
    """D-02: RFC 3986 — lowercase scheme+host, strip trailing slash."""
    iri_a, _ = mint_shard_iri("HTTPS://Example.COM/doc/", "span")
    iri_b, _ = mint_shard_iri("https://example.com/doc", "span")
    assert iri_a == iri_b


def test_rfc3986_fragment_preserved() -> None:
    """D-02: fragment component survives normalization (part of ID basis)."""
    iri_with_frag, _ = mint_shard_iri("https://example.com/doc#sec1", "span")
    iri_no_frag, _ = mint_shard_iri("https://example.com/doc", "span")
    # Different input → different IRI (fragment is part of the ID basis).
    assert iri_with_frag != iri_no_frag


def test_iri_prefix_and_length() -> None:
    """D-01/D-02: IRI prefix is urn:folio:shard/ and body is 32 hex chars."""
    iri, h = mint_shard_iri("urn:x:1", "hello")
    assert iri.startswith("urn:folio:shard/")
    assert len(iri) == len("urn:folio:shard/") + 32
    assert iri.removeprefix("urn:folio:shard/") == h[:32]
    assert len(h) == 64


def test_different_span_produces_different_iri() -> None:
    """D-02: distinct spans under same URI yield distinct IRIs (sanity)."""
    iri_a, _ = mint_shard_iri("urn:x:1", "alpha")
    iri_b, _ = mint_shard_iri("urn:x:1", "beta")
    assert iri_a != iri_b


def test_atomic_identity_distinguishes_same_span_statements_and_occurrences() -> None:
    def mint(text="First rule", start=10, digest="a" * 64):
        key = atomic_proposition_key(text, start, start + 30, digest)
        return mint_atomic_shard_iri("HTTPS://Example.COM/doc/", "verbatim span", key)

    assert mint() == mint()
    assert mint() != mint(text="Second rule")
    assert mint() != mint(start=100)
    assert mint() != mint(digest="b" * 64)
    assert mint() != mint_shard_iri("https://example.com/doc", "verbatim span")


def test_atomic_nfc_text_and_normalized_uri_but_exact_verbatim_span() -> None:
    key = atomic_proposition_key("café", 0, 8, "a" * 64)
    assert key == atomic_proposition_key("cafe\u0301", 0, 8, "a" * 64)
    assert mint_atomic_shard_iri("HTTPS://Example.COM/doc/", "span", key) == mint_atomic_shard_iri(
        "https://example.com/doc", "span", key)
    assert mint_atomic_shard_iri("urn:x", " span", key) != mint_atomic_shard_iri("urn:x", "span", key)
    assert mint_atomic_shard_iri("urn:x", "a\r\nb", key) != mint_atomic_shard_iri("urn:x", "a\nb", key)


# Each character has a distinct NFD form.
_DECOMPOSABLE_CHARACTERS = st.sampled_from(["é", "Å", "ñ", "ά", "각"])
_SNAPSHOT_DIGESTS = st.binary(min_size=32, max_size=32).map(bytes.hex)


@settings(max_examples=1000, deadline=None)
@given(
    character=_DECOMPOSABLE_CHARACTERS,
    span=st.text(min_size=1, max_size=200),
    start=st.integers(min_value=0, max_value=1_000_000),
    snapshot_digest=_SNAPSHOT_DIGESTS,
)
def test_atomic_identity_normalizes_text_and_uri(
    character: str, span: str, start: int, snapshot_digest: str,
) -> None:
    text = f"{character}: {span}"
    end = start + len(span)
    key = atomic_proposition_key(text, start, end, snapshot_digest)
    assert key == atomic_proposition_key(
        unicodedata.normalize("NFD", text), start, end, snapshot_digest,
    )

    uri = f"https://{character}.example/doc-{character}?q={character}#{character}"
    iri, digest = mint_atomic_shard_iri(uri, span, key)
    uri_variants = (
        f"HTTPS://{character}.EXAMPLE/doc-{character}/?q={character}#{character}",
        unicodedata.normalize("NFD", uri),
    )
    for equivalent_uri in uri_variants:
        assert mint_atomic_shard_iri(equivalent_uri, span, key) == (iri, digest)

    assert len(digest) == 64
    assert all(character in "0123456789abcdef" for character in digest)
    assert iri == f"urn:folio:shard/{digest[:32]}"


@settings(max_examples=1000, deadline=None)
@given(
    character=_DECOMPOSABLE_CHARACTERS,
    span_tail=st.text(max_size=200),
    start=st.integers(min_value=0, max_value=1_000_000),
    snapshot_digest=_SNAPSHOT_DIGESTS,
)
def test_atomic_identity_preserves_verbatim_span_and_offsets(
    character: str, span_tail: str, start: int, snapshot_digest: str,
) -> None:
    uri = "https://example.test/doc"
    text = "Atomic proposition"
    span = f"{character}\n{span_tail}"
    end = start + len(span)
    key = atomic_proposition_key(text, start, end, snapshot_digest)
    iri, digest = mint_atomic_shard_iri(uri, span, key)

    span_variants = (
        f" {span}",
        f"{span} ",
        f"{character}\r\n{span_tail}",
        f"{unicodedata.normalize('NFD', character)}\n{span_tail}",
    )
    for changed_span in span_variants:
        changed_iri, changed_digest = mint_atomic_shard_iri(uri, changed_span, key)
        assert changed_digest != digest
        assert changed_iri != iri

    changed_digit = "1" if snapshot_digest[0] == "0" else "0"
    changed_snapshot = changed_digit + snapshot_digest[1:]
    for changed_start, changed_end, snapshot in (
        (start + 1, end, snapshot_digest),
        (start, end + 1, snapshot_digest),
        (start, end, changed_snapshot),
    ):
        changed_key = atomic_proposition_key(text, changed_start, changed_end, snapshot)
        assert changed_key != key
        changed_iri, changed_digest = mint_atomic_shard_iri(uri, span, changed_key)
        assert changed_digest != digest
        assert changed_iri != iri
