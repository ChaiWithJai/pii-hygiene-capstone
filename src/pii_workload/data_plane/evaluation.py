"""Reusable detector, scoring, split and missingness primitives.

No warehouse connections or capstone orchestration live in this module.
"""

from __future__ import annotations

import hashlib
import re
import resource
import time
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

# ---------------------------------------------------------------------------
# Canonical label taxonomy (aligned with the dbt ``dim_entity_type`` seed)
# ---------------------------------------------------------------------------

CANONICAL_LABELS: tuple[str, ...] = (
    "email",
    "phone",
    "ssn",
    "credit_card",
    "date",
    "ip_address",
    "url",
    "account_number",
    "given_name",
    "surname",
    "middle_name",
    "person_name",
    "address",
    "city",
    "state",
    "postal_code",
    "country",
    "organization",
    "location",
    "passport",
    "driver_license",
    "medical_record_number",
    "national_id",
    "username",
    "password",
    "date_of_birth",
    "age",
    "gender",
    "health_condition",
    "financial",
    "tax_id",
    "other",
)

_LABEL_ALIASES: dict[str, str] = {
    "email": "email",
    "email_address": "email",
    "emailaddress": "email",
    "emailaddresses": "email",
    "phone": "phone",
    "phone_number": "phone",
    "phonenumber": "phone",
    "phonenum": "phone",
    "telephone": "phone",
    "telephone_number": "phone",
    "telephonenum": "phone",
    "telephonenumber": "phone",
    "mobile": "phone",
    "mobile_number": "phone",
    "ssn": "ssn",
    "socialnum": "ssn",
    "social_security_number": "ssn",
    "socialsecuritynumber": "ssn",
    "social_security": "ssn",
    "us_ssn": "ssn",
    "ssn_number": "ssn",
    "credit_card": "credit_card",
    "creditcard": "credit_card",
    "credit_card_number": "credit_card",
    "card_number": "credit_card",
    "ccn": "credit_card",
    "payment_card": "credit_card",
    "date": "date",
    "dates": "date",
    "date_of_birth": "date_of_birth",
    "dob": "date_of_birth",
    "birthdate": "date_of_birth",
    "birth_date": "date_of_birth",
    "ip": "ip_address",
    "ip_address": "ip_address",
    "ipaddress": "ip_address",
    "ipv4": "ip_address",
    "ipv6": "ip_address",
    "url": "url",
    "uri": "url",
    "website": "url",
    "web_address": "url",
    "account": "account_number",
    "account_number": "account_number",
    "accountnum": "account_number",
    "bank_account": "account_number",
    "bank_account_number": "account_number",
    "iban": "account_number",
    "first_name": "given_name",
    "firstname": "given_name",
    "given_name": "given_name",
    "givenname": "given_name",
    "given": "given_name",
    "last_name": "surname",
    "lastname": "surname",
    "surname": "surname",
    "family_name": "surname",
    "familyname": "surname",
    "middle_name": "middle_name",
    "middlename": "middle_name",
    "name": "person_name",
    "full_name": "person_name",
    "fullname": "person_name",
    "person": "person_name",
    "person_name": "person_name",
    "human_name": "person_name",
    "address": "address",
    "street_address": "address",
    "home_address": "address",
    "postal_address": "address",
    "city": "city",
    "town": "city",
    "state": "state",
    "province": "state",
    "zip": "postal_code",
    "zipcode": "postal_code",
    "zip_code": "postal_code",
    "postal_code": "postal_code",
    "postcode": "postal_code",
    "country": "country",
    "organization": "organization",
    "organisation": "organization",
    "org": "organization",
    "company": "organization",
    "company_name": "organization",
    "employer": "organization",
    "location": "location",
    "loc": "location",
    "gpe": "location",
    "place": "location",
    "geo": "location",
    "passport": "passport",
    "passport_number": "passport",
    "driver_license": "driver_license",
    "drivers_license": "driver_license",
    "driving_licence": "driver_license",
    "license_number": "driver_license",
    "medical_record_number": "medical_record_number",
    "medical_record": "medical_record_number",
    "mrn": "medical_record_number",
    "national_id": "national_id",
    "nationalid": "national_id",
    "government_id": "national_id",
    "tax_id": "tax_id",
    "tin": "tax_id",
    "username": "username",
    "user_name": "username",
    "login": "username",
    "password": "password",
    "passwd": "password",
    "age": "age",
    "gender": "gender",
    "sex": "gender",
    "health": "health_condition",
    "health_condition": "health_condition",
    "medical_condition": "health_condition",
    "diagnosis": "health_condition",
    "medication": "health_condition",
    "financial": "financial",
    "salary": "financial",
    "income": "financial",
}

_PRIVACY_TIER_RANK: dict[str, int] = {
    "direct_identifier": 4,
    "sensitive_phi_financial": 3,
    "credential_secret": 2,
    "quasi_identifier": 1,
}

_DIRECT_IDENTIFIER_LABELS = {
    "email",
    "phone",
    "ssn",
    "credit_card",
    "account_number",
    "passport",
    "driver_license",
    "medical_record_number",
    "national_id",
    "tax_id",
    "username",
    "password",
    "address",
}
_PHI_LABELS = {"health_condition", "date_of_birth", "financial"}
_QUASI_LABELS = {
    "date",
    "age",
    "gender",
    "city",
    "state",
    "postal_code",
    "country",
    "organization",
    "location",
    "person_name",
    "given_name",
    "surname",
    "middle_name",
    "url",
    "ip_address",
}


def _slug(value: str) -> str:
    """Normalise a raw label into a lowercase underscore token."""
    value = value.strip().lower()
    value = re.sub(r"[^a-z0-9]+", "_", value)
    return value.strip("_")


def canonicalize_label(raw: str | None) -> str:
    """Map a raw dataset/entity label to the canonical evaluation taxonomy.

    Unknown labels become ``"other"`` so they are counted in the audit but
    excluded from per-entity precision/recall/F1.
    """
    if raw is None:
        return "other"
    slug = _slug(str(raw))
    if not slug:
        return "other"
    if slug in _LABEL_ALIASES:
        return _LABEL_ALIASES[slug]
    if slug in CANONICAL_LABELS:
        return slug

    # Dataset-specific prefixes/suffixes (e.g. ``B-EMAIL``, ``email_address_1``).
    for prefix in ("b_", "i_", "s_", "e_", "label_", "pii_"):
        if slug.startswith(prefix):
            candidate = slug[len(prefix) :]
            if candidate in _LABEL_ALIASES:
                return _LABEL_ALIASES[candidate]
    for suffix in ("_value", "_text", "_1", "_2"):
        if slug.endswith(suffix):
            candidate = slug[: -len(suffix)]
            if candidate in _LABEL_ALIASES:
                return _LABEL_ALIASES[candidate]
    if slug.endswith("_number") and slug[:-7] in _LABEL_ALIASES:
        return _LABEL_ALIASES[slug[:-7]]
    return "other"


def infer_privacy_tier(entity: str, explicit: str | None = None) -> str:
    """Return a privacy tier, preferring the warehouse-provided value."""
    if explicit:
        slug = _slug(explicit)
        if slug in _PRIVACY_TIER_RANK:
            return slug
    if entity in _DIRECT_IDENTIFIER_LABELS:
        return "direct_identifier"
    if entity in _PHI_LABELS:
        return "sensitive_phi_financial"
    if entity in _QUASI_LABELS:
        return "quasi_identifier"
    return "quasi_identifier"


def dominant_privacy_tier(tiers: Iterable[str | None]) -> str:
    """Pick the most severe tier present in a document."""
    best = "quasi_identifier"
    best_rank = 0
    for tier in tiers:
        slug = _slug(tier or "")
        rank = _PRIVACY_TIER_RANK.get(slug, 0)
        if rank > best_rank:
            best, best_rank = slug, rank
    return best


# ---------------------------------------------------------------------------
# Spans and deterministic regex baseline
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Span:
    """A character-offset PII span (end-exclusive, Python indices)."""

    start: int
    end: int
    label: str
    value: str = ""
    privacy_tier: str = ""

    def overlaps(self, other: Span) -> bool:
        """True when two half-open character intervals overlap."""
        return self.start < other.end and other.start < self.end


_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_PHONE = re.compile(
    r"(?<!\d)(?:\+?1[\s\-.]?)?(?:\(\d{3}\)|\d{3})[\s\-.]?\d{3}[\s\-.]?\d{4}(?!\d)"
)
_SSN = re.compile(r"(?<!\d)\d{3}-\d{2}-\d{4}(?!\d)")
_CREDIT_CARD = re.compile(r"(?<!\d)(?:\d[ \-]?){13,19}(?!\d)")
_DATE = re.compile(
    r"\b(?:"
    r"\d{4}-\d{2}-\d{2}"
    r"|\d{1,2}/\d{1,2}/\d{2,4}"
    r"|\d{1,2}-\d{1,2}-\d{4}"
    r")\b"
)
_IPV4 = re.compile(
    r"(?<![\d.])(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}"
    r"(?:25[0-5]|2[0-4]\d|1?\d?\d)(?![\d.])"
)
_URL = re.compile(r"https?://[^\s<>\"']+")
_ACCOUNT = re.compile(
    r"\b(?:ACCT|ACCOUNT|IBAN)[\s:#-]*([A-Z]{0,2}\d[\dA-Z \-]{7,30})(?!\w)",
    re.IGNORECASE,
)

# Ordered by specificity: earlier patterns win when intervals overlap.
_REGEX_SPECS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("email", _EMAIL),
    ("url", _URL),
    ("ssn", _SSN),
    ("credit_card", _CREDIT_CARD),
    ("ip_address", _IPV4),
    ("phone", _PHONE),
    ("date", _DATE),
    ("account_number", _ACCOUNT),
)


def _luhn_valid(digits: str) -> bool:
    """Validate a candidate card number with the Luhn checksum."""
    if not digits.isdigit() or not 13 <= len(digits) <= 19:
        return False
    total = 0
    parity = len(digits) % 2
    for index, char in enumerate(digits):
        value = int(char)
        if index % 2 == parity:
            value *= 2
            if value > 9:
                value -= 9
        total += value
    return total % 10 == 0


def _dedupe_overlaps(spans: Iterable[Span]) -> list[Span]:
    """Keep the earliest, most specific non-overlapping spans."""
    ordered = sorted(spans, key=lambda span: (span.start, -(span.end - span.start)))
    kept: list[Span] = []
    for span in ordered:
        if span.start < 0 or span.end <= span.start:
            continue
        if any(span.overlaps(existing) for existing in kept):
            continue
        kept.append(span)
    return kept


def detect_regex(text: str) -> list[Span]:
    """Run deterministic regex recognizers over a document.

    Returns canonical, non-overlapping spans with end-exclusive offsets.
    """
    if not text:
        return []
    found: list[Span] = []
    for label, pattern in _REGEX_SPECS:
        for match in pattern.finditer(text):
            start, end = match.span()
            value = text[start:end]
            if label == "credit_card" and not _luhn_valid(re.sub(r"\D", "", value)):
                continue
            if label == "account_number" and match.group(1):
                start, end = match.span(1)
                value = text[start:end]
            found.append(
                Span(
                    start=start,
                    end=end,
                    label=label,
                    value=value,
                    privacy_tier=infer_privacy_tier(label),
                )
            )
    return _dedupe_overlaps(found)


# ---------------------------------------------------------------------------
# Contextual lexicon fallback ("contextual_lexicon_ner")
# ---------------------------------------------------------------------------

_CAPITALIZED = re.compile(r"\b[A-Z][a-zA-Z'\-]+(?:\s+[A-Z][a-zA-Z'\-]+){0,3}\b")
_NAME_CUES = ("name", "mr", "mrs", "ms", "dr", "patient", "signed", "attn")
_ORG_CUES = ("company", "inc", "corp", "organization", "organisation", "employer")
_ADDRESS_CUES = ("address", "street", "avenue", "road", "lane", "suite", "floor")
_LOCATION_CUES = ("in", "at", "from", "city of", "county", "state of")


def detect_contextual_lexicon(text: str) -> list[Span]:
    """Deterministic fallback NER based on capitalisation + keyword context."""
    if not text:
        return []
    found: list[Span] = []
    for match in _CAPITALIZED.finditer(text):
        prefix = text[max(0, match.start() - 32) : match.start()].lower()
        value = match.group(0)
        label = ""
        if any(cue in prefix.split() for cue in _NAME_CUES) or prefix.rstrip().endswith(
            "name:"
        ):
            label = "person_name"
        elif any(cue in prefix for cue in _ORG_CUES):
            label = "organization"
        elif any(cue in prefix for cue in _ADDRESS_CUES):
            label = "address"
        elif any(cue in prefix for cue in _LOCATION_CUES):
            label = "location"
        if label:
            found.append(
                Span(
                    start=match.start(),
                    end=match.end(),
                    label=label,
                    value=value,
                    privacy_tier=infer_privacy_tier(label),
                )
            )
    return _dedupe_overlaps(found)


# ---------------------------------------------------------------------------
# NER runtime
# ---------------------------------------------------------------------------


@dataclass
class NerRuntime:
    """A loaded NER detector plus metadata recorded in the eval output."""

    name: str
    nlp: Any | None = None
    artifact_size_mb: float = 0.0
    fallback_reason: str = ""

    @property
    def used_fallback(self) -> bool:
        return self.nlp is None


_SPACY_TO_CANONICAL = {
    "PERSON": "person_name",
    "PER": "person_name",
    "ORG": "organization",
    "LOC": "location",
    "GPE": "location",
}


def _model_size_mb(model_name: str) -> float:
    """Best-effort size of a spaCy model directory on disk."""
    try:  # pragma: no cover - depends on local install
        import spacy

        path = Path(spacy.util.get_package_path(model_name))  # type: ignore[attr-defined]
        total = sum(p.stat().st_size for p in path.rglob("*") if p.is_file())
        return round(total / (1024 * 1024), 4)
    except Exception:
        return 0.0


def load_ner_runtime(model_name: str = "xx_ent_wiki_sm") -> NerRuntime:
    """Load ``xx_ent_wiki_sm`` once; fall back to the lexicon detector.

    Never raises: a missing spaCy install or model simply selects the
    documented deterministic fallback.
    """
    try:  # pragma: no cover - import depends on local install
        import spacy

        nlp = spacy.load(model_name, disable=["parser", "lemmatizer"])
        size = _model_size_mb(model_name)
        return NerRuntime(name=model_name, nlp=nlp, artifact_size_mb=size)
    except Exception as error:  # noqa: BLE001 - fallback is intentional
        return NerRuntime(
            name="contextual_lexicon_ner",
            nlp=None,
            artifact_size_mb=0.0,
            fallback_reason=f"{type(error).__name__}: {error}",
        )


def _ner_spans_from_doc(doc: Any) -> list[Span]:
    """Convert a spaCy ``Doc`` into canonical spans."""
    spans: list[Span] = []
    for ent in getattr(doc, "ents", []):
        label = _SPACY_TO_CANONICAL.get(ent.label_)
        if not label:
            continue
        spans.append(
            Span(
                start=int(ent.start_char),
                end=int(ent.end_char),
                label=label,
                value=ent.text,
                privacy_tier=infer_privacy_tier(label),
            )
        )
    return spans


def run_detector(
    runtime: NerRuntime,
    texts: Sequence[str],
    *,
    batch_size: int = 64,
) -> tuple[list[list[Span]], list[float]]:
    """Run one detector over documents, merging structured regex patterns.

    The NER detector intentionally merges the deterministic structured
    recognizers (email/phone/SSN/card/...) because the multilingual model only
    covers names/organisations/locations. Latency is measured per document.
    """
    predictions: list[list[Span]] = []
    latencies_ms: list[float] = []
    batch = max(1, int(batch_size))
    if runtime.nlp is not None:  # pragma: no cover - requires spaCy model
        for offset in range(0, len(texts), batch):
            chunk = list(texts[offset : offset + batch])
            started = time.perf_counter()
            docs = list(runtime.nlp.pipe(chunk, batch_size=batch, n_process=1))
            elapsed = (time.perf_counter() - started) * 1000
            per_doc = elapsed / max(1, len(chunk))
            for text, doc in zip(chunk, docs, strict=False):
                merged = _dedupe_overlaps(
                    [*_ner_spans_from_doc(doc), *detect_regex(text)]
                )
                predictions.append(merged)
                latencies_ms.append(per_doc)
        return predictions, latencies_ms

    for text in texts:
        started = time.perf_counter()
        merged = _dedupe_overlaps(
            [*detect_contextual_lexicon(text), *detect_regex(text)]
        )
        predictions.append(merged)
        latencies_ms.append((time.perf_counter() - started) * 1000)
    return predictions, latencies_ms


def run_regex_detector(texts: Sequence[str]) -> tuple[list[list[Span]], list[float]]:
    """Time the regex baseline per document."""
    predictions: list[list[Span]] = []
    latencies_ms: list[float] = []
    for text in texts:
        started = time.perf_counter()
        predictions.append(detect_regex(text))
        latencies_ms.append((time.perf_counter() - started) * 1000)
    return predictions, latencies_ms


# ---------------------------------------------------------------------------
# Span matching
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MatchCounts:
    """Precision/recall counters for one entity type."""

    tp: int = 0
    fp: int = 0
    fn: int = 0

    @property
    def precision(self) -> float:
        denominator = self.tp + self.fp
        return self.tp / denominator if denominator else 0.0

    @property
    def recall(self) -> float:
        denominator = self.tp + self.fn
        return self.tp / denominator if denominator else 0.0

    @property
    def f1(self) -> float:
        precision, recall = self.precision, self.recall
        return (
            2 * precision * recall / (precision + recall)
            if precision + recall
            else 0.0
        )


def greedy_match_spans(
    predicted: Sequence[Span],
    truth: Sequence[Span],
    *,
    label_sensitive: bool = True,
) -> tuple[list[tuple[int, int]], list[int], list[int]]:
    """Greedy one-to-one exact character-offset span matching.

    Returns ``(matches, unmatched_prediction_indices, unmatched_truth_indices)``
    where each match is a ``(prediction_index, truth_index)`` pair. Candidates
    are processed in character order, so the result is deterministic.
    """
    used_truth: set[int] = set()
    matches: list[tuple[int, int]] = []
    unmatched_pred: list[int] = []
    pred_order = sorted(range(len(predicted)), key=lambda i: predicted[i].start)
    truth_order = sorted(range(len(truth)), key=lambda i: truth[i].start)
    for pred_index in pred_order:
        pred = predicted[pred_index]
        found = -1
        for truth_index in truth_order:
            if truth_index in used_truth:
                continue
            candidate = truth[truth_index]
            if label_sensitive and pred.label != candidate.label:
                continue
            if pred.start == candidate.start and pred.end == candidate.end:
                found = truth_index
                break
        if found >= 0:
            used_truth.add(found)
            matches.append((pred_index, found))
        else:
            unmatched_pred.append(pred_index)
    unmatched_truth = [i for i in truth_order if i not in used_truth]
    return matches, unmatched_pred, unmatched_truth


def count_matches(predicted: Sequence[Span], truth: Sequence[Span]) -> MatchCounts:
    """Count tp/fp/fn for one entity type (labels assumed equal)."""
    matches, unmatched_pred, unmatched_truth = greedy_match_spans(
        predicted, truth, label_sensitive=True
    )
    return MatchCounts(
        tp=len(matches),
        fp=len(unmatched_pred),
        fn=len(unmatched_truth),
    )


def match_by_entity(
    predicted: Sequence[Span],
    truth: Sequence[Span],
    *,
    exclude_other: bool = True,
) -> tuple[dict[str, MatchCounts], int]:
    """Match spans per canonical entity.

    Returns ``(counts_by_entity, excluded_other_count)``. Spans labelled
    ``other`` are counted but excluded from scoring.
    """
    pred_groups: dict[str, list[Span]] = defaultdict(list)
    truth_groups: dict[str, list[Span]] = defaultdict(list)
    other_count = 0
    for span in predicted:
        if span.label == "other":
            other_count += 1
            if exclude_other:
                continue
        pred_groups[span.label].append(span)
    for span in truth:
        if span.label == "other":
            other_count += 1
            if exclude_other:
                continue
        truth_groups[span.label].append(span)
    labels = set(pred_groups) | set(truth_groups)
    counts = {
        label: count_matches(pred_groups.get(label, []), truth_groups.get(label, []))
        for label in sorted(labels)
    }
    return counts, other_count


# ---------------------------------------------------------------------------
# Group-aware splits
# ---------------------------------------------------------------------------


def groups_for_documents(documents: Sequence[EvaluatedDoc]) -> list[str]:
    """Group key per document: template hash, falling back to document key."""
    return [
        doc.template_hash or doc.document_key
        for doc in documents
    ]


def grouped_split_indices(
    groups: Sequence[str],
    *,
    seed: int = 42,
) -> dict[str, list[int]]:
    """Create deterministic 70/15/15 group-aware splits.

    Uses scikit-learn's ``GroupShuffleSplit`` when available; a hash-ordered
    fallback keeps the pipeline runnable in minimal environments.
    """
    if not groups:
        return {"train": [], "validation": [], "test": []}
    unique = sorted(set(groups))
    if len(unique) >= 3:
        try:
            from sklearn.model_selection import GroupShuffleSplit

            splitter = GroupShuffleSplit(
                n_splits=1, test_size=0.30, random_state=seed
            )
            indices = np.arange(len(groups)).reshape(-1, 1)
            train_idx, rest_idx = next(
                splitter.split(indices, groups=np.asarray(groups))
            )
            second = GroupShuffleSplit(
                n_splits=1, test_size=0.5, random_state=seed
            )
            rest_groups = np.asarray(groups)[rest_idx]
            val_rel, test_rel = next(
                second.split(rest_idx.reshape(-1, 1), groups=rest_groups)
            )
            return {
                "train": [int(i) for i in train_idx],
                "validation": [int(rest_idx[i]) for i in val_rel],
                "test": [int(rest_idx[i]) for i in test_rel],
            }
        except (ImportError, ValueError):
            pass

    ordered = sorted(
        unique,
        key=lambda group: hashlib.sha256(
            f"{seed}|{group}".encode()
        ).hexdigest(),
    )
    total = len(groups)
    group_sizes = Counter(groups)
    group_split: dict[str, str] = {}
    cumulative = 0
    for group in ordered:
        fraction = cumulative / total if total else 0.0
        if fraction < 0.70:
            destination = "train"
        elif fraction < 0.85:
            destination = "validation"
        else:
            destination = "test"
        group_split[group] = destination
        cumulative += group_sizes[group]
    # Guarantee every populated split is used whenever there are enough groups.
    if len(unique) >= 2 and "test" not in group_split.values():
        group_split[ordered[-1]] = "test"
    if len(unique) >= 3 and "validation" not in group_split.values():
        group_split[ordered[-2]] = "validation"
    if len(unique) >= 2 and "train" not in group_split.values():
        group_split[ordered[0]] = "train"
    train: list[int] = []
    validation: list[int] = []
    test: list[int] = []
    buckets = {
        "train": train,
        "validation": validation,
        "test": test,
    }
    for index, group in enumerate(groups):
        buckets[group_split[group]].append(index)
    return {"train": train, "validation": validation, "test": test}


def assert_no_group_overlap(
    groups: Sequence[str], splits: Mapping[str, Sequence[int]]
) -> None:
    """Raise ``AssertionError`` if any group leaks across splits."""
    seen: dict[str, str] = {}
    for split_name, indices in splits.items():
        for index in indices:
            group = groups[index]
            previous = seen.get(group)
            if previous is not None and previous != split_name:
                raise AssertionError(
                    f"group {group!r} leaked between {previous} and {split_name}"
                )
            seen[group] = split_name


def split_documents(
    documents: Sequence[EvaluatedDoc], *, seed: int = 42
) -> dict[str, list[EvaluatedDoc]]:
    """Split documents by group and assert zero template leakage."""
    groups = groups_for_documents(documents)
    indices = grouped_split_indices(groups, seed=seed)
    assert_no_group_overlap(groups, indices)
    return {
        split: [documents[i] for i in indices[split]]
        for split in ("train", "validation", "test")
    }


# ---------------------------------------------------------------------------
# Metrics and bootstrap confidence intervals
# ---------------------------------------------------------------------------


def bootstrap_f1_ci(
    tp: Sequence[float] | np.ndarray,
    fp: Sequence[float] | np.ndarray,
    fn: Sequence[float] | np.ndarray,
    *,
    n_iterations: int = 1000,
    seed: int = 42,
    confidence: float = 0.95,
) -> tuple[float, float]:
    """Document-level bootstrap 95% CI for F1.

    Resamples documents with replacement; deterministic for a fixed seed.
    """
    tp_arr = np.asarray(tp, dtype=float)
    fp_arr = np.asarray(fp, dtype=float)
    fn_arr = np.asarray(fn, dtype=float)
    size = len(tp_arr)
    if size == 0 or n_iterations <= 0:
        return 0.0, 0.0
    rng = np.random.default_rng(seed)
    draws = rng.integers(0, size, size=(int(n_iterations), size))
    numerator = 2.0 * tp_arr[draws].sum(axis=1)
    denominator = (
        2.0 * tp_arr[draws].sum(axis=1)
        + fp_arr[draws].sum(axis=1)
        + fn_arr[draws].sum(axis=1)
    )
    f1 = np.divide(
        numerator,
        denominator,
        out=np.zeros_like(numerator),
        where=denominator > 0,
    )
    alpha = (1.0 - confidence) / 2.0
    low, high = np.percentile(f1, [alpha * 100, (1 - alpha) * 100])
    return float(low), float(high)


def average_precision(y_true: Sequence[int], y_score: Sequence[float]) -> float:
    """Document-level average precision, graceful for single-class inputs."""
    truth = np.asarray(y_true, dtype=int)
    scores = np.asarray(y_score, dtype=float)
    if len(truth) == 0 or truth.min() == truth.max():
        return 0.0
    try:
        from sklearn.metrics import average_precision_score

        return float(average_precision_score(truth, scores))
    except ImportError:  # pragma: no cover - sklearn is a pinned dependency
        order = np.argsort(-scores, kind="stable")
        ranked = truth[order]
        hits = 0
        precision_sum = 0.0
        for position, value in enumerate(ranked, start=1):
            if value:
                hits += 1
                precision_sum += hits / position
        return float(precision_sum / hits) if hits else 0.0


# ---------------------------------------------------------------------------
# Missingness audit
# ---------------------------------------------------------------------------

HANDLING_RULES: dict[str, str] = {
    "raw_text": "drop",
    "language": "impute",
    "domain": "impute",
    "template_hash": "missingness_indicator",
    "text_char_length": "impute",
    "span_count": "kept",
    "entity_density": "impute",
    "ocr_confidence": "missingness_indicator",
    "source_file_uri": "missingness_indicator",
}

VALID_HANDLING = ("kept", "drop", "impute", "missingness_indicator")


def handling_for_column(column: str) -> str:
    """Documented handling rule for a feature column."""
    return HANDLING_RULES.get(column, "kept")


@dataclass(frozen=True)
class MissingnessRecord:
    """One row of the data-quality/missingness audit."""

    table_name: str
    column_name: str
    null_count: int
    total_count: int
    null_fraction: float
    handling: str


def missingness_record(
    table_name: str,
    column_name: str,
    values: Iterable[Any],
) -> MissingnessRecord:
    """Compute null frequency and the documented handling rule."""
    materialized = list(values)
    total = len(materialized)
    nulls = sum(1 for value in materialized if value is None)
    fraction = (nulls / total) if total else 0.0
    return MissingnessRecord(
        table_name=table_name,
        column_name=column_name,
        null_count=nulls,
        total_count=total,
        null_fraction=fraction,
        handling=handling_for_column(column_name),
    )


# ---------------------------------------------------------------------------
# Evaluation document representation
# ---------------------------------------------------------------------------



@dataclass
class EvaluatedDoc:
    """A document with gold spans and slice attributes."""

    document_key: str
    raw_text: str
    language: str | None
    domain: str | None
    template_hash: str | None
    modality: str
    source_dataset: str | None
    batch_id: str | None
    spans: list[Span] = field(default_factory=list)
    text_char_length: int | None = None
    span_count: int | None = None
    entity_density: float | None = None
    dominant_tier: str = "quasi_identifier"


class EvaluationError(RuntimeError):
    """Actionable evaluation failure surfaced to the CLI user."""
















# ---------------------------------------------------------------------------
# Metric row construction
# ---------------------------------------------------------------------------


@dataclass
class DocScore:
    """Per-document scoring result used by slice aggregation/bootstrap."""

    document_key: str
    slices: list[tuple[str, str]]
    counts: dict[str, MatchCounts]
    truth_has: set[str]
    pred_has: set[str]


def _language_slice(language: str | None) -> str:
    if not language:
        return "non_en_multilingual"
    return "en" if str(language).lower().startswith("en") else "non_en_multilingual"


def doc_slices(document: EvaluatedDoc) -> list[tuple[str, str]]:
    """Slice membership keys for a document."""
    return [
        ("overall", "all"),
        ("privacy_tier", document.dominant_tier),
        ("modality", document.modality),
        ("language", _language_slice(document.language)),
    ]


def score_documents(
    documents: Sequence[EvaluatedDoc],
    predictions: Sequence[Sequence[Span]],
) -> list[DocScore]:
    """Compute per-document, per-entity span matches."""
    scores: list[DocScore] = []
    for document, predicted in zip(documents, predictions, strict=False):
        counts, _ = match_by_entity(predicted, document.spans)
        truth_has = {span.label for span in document.spans if span.label != "other"}
        pred_has = {span.label for span in predicted if span.label != "other"}
        scores.append(
            DocScore(
                document_key=document.document_key,
                slices=doc_slices(document),
                counts=counts,
                truth_has=truth_has,
                pred_has=pred_has,
            )
        )
    return scores


def build_metric_rows(
    eval_run_id: str,
    model_name: str,
    scores: Sequence[DocScore],
    *,
    bootstrap_iterations: int,
    seed: int = 42,
) -> list[tuple[Any, ...]]:
    """Aggregate slice metrics with bootstrapped F1 confidence intervals."""
    grouped: dict[tuple[str, str], list[DocScore]] = defaultdict(list)
    for score in scores:
        for slice_key in score.slices:
            grouped[slice_key].append(score)

    rows: list[tuple[Any, ...]] = []
    for (slice_type, slice_value), members in sorted(grouped.items()):
        entities = sorted(
            {label for member in members for label in member.counts}
            | {label for member in members for label in member.truth_has}
            | {label for member in members for label in member.pred_has}
        )
        for entity in entities:
            tp_values: list[int] = []
            fp_values: list[int] = []
            fn_values: list[int] = []
            y_true: list[int] = []
            y_score: list[float] = []
            tn = 0
            for member in members:
                counts = member.counts.get(entity, MatchCounts())
                tp_values.append(counts.tp)
                fp_values.append(counts.fp)
                fn_values.append(counts.fn)
                truth_present = entity in member.truth_has
                pred_present = entity in member.pred_has
                y_true.append(1 if truth_present else 0)
                y_score.append(1.0 if pred_present else 0.0)
                if not truth_present and not pred_present:
                    tn += 1
            tp = int(sum(tp_values))
            fp = int(sum(fp_values))
            fn = int(sum(fn_values))
            if tp == 0 and fp == 0 and fn == 0:
                continue
            counts = MatchCounts(tp=tp, fp=fp, fn=fn)
            low, high = bootstrap_f1_ci(
                tp_values,
                fp_values,
                fn_values,
                n_iterations=bootstrap_iterations,
                seed=seed,
            )
            rows.append(
                (
                    eval_run_id,
                    model_name,
                    "test",
                    slice_type,
                    slice_value,
                    entity,
                    counts.precision,
                    counts.recall,
                    counts.f1,
                    average_precision(y_true, y_score),
                    tp + fn,
                    tp,
                    fp,
                    fn,
                    low,
                    high,
                )
            )
    return rows


def build_confusion_rows(
    eval_run_id: str,
    model_name: str,
    scores: Sequence[DocScore],
) -> list[tuple[Any, ...]]:
    """Document-level confusion rows per slice and entity."""
    grouped: dict[tuple[str, str], list[DocScore]] = defaultdict(list)
    for score in scores:
        for slice_key in score.slices:
            grouped[slice_key].append(score)
    rows: list[tuple[Any, ...]] = []
    for (slice_type, slice_value), members in sorted(grouped.items()):
        entities = sorted(
            {label for member in members for label in member.counts}
            | {label for member in members for label in member.truth_has}
            | {label for member in members for label in member.pred_has}
        )
        for entity in entities:
            tp = fp = fn = tn = 0
            for member in members:
                counts = member.counts.get(entity, MatchCounts())
                tp += counts.tp
                fp += counts.fp
                fn += counts.fn
                if (
                    entity not in member.truth_has
                    and entity not in member.pred_has
                ):
                    tn += 1
            if tp == 0 and fp == 0 and fn == 0:
                continue
            rows.append(
                (
                    eval_run_id,
                    model_name,
                    "test",
                    slice_type,
                    slice_value,
                    entity,
                    tp,
                    fp,
                    fn,
                    tn,
                )
            )
    return rows


def operational_metrics(
    eval_run_id: str,
    model_name: str,
    latencies_ms: Sequence[float],
    docs_evaluated: int,
    artifact_size_mb: float,
) -> tuple[Any, ...]:
    """Build one ``raw.ml_operational_raw`` row."""
    if latencies_ms:
        median = float(np.median(latencies_ms))
        p95 = float(np.percentile(latencies_ms, 95))
        elapsed_seconds = sum(latencies_ms) / 1000.0
        docs_per_sec = docs_evaluated / elapsed_seconds if elapsed_seconds else 0.0
    else:
        median = p95 = docs_per_sec = 0.0
    peak_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0
    return (
        eval_run_id,
        model_name,
        round(median, 4),
        round(p95, 4),
        round(docs_per_sec, 4),
        round(peak_mb, 4),
        round(float(artifact_size_mb), 4),
        int(docs_evaluated),
    )
