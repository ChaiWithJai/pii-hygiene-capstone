"""Torch-free scoring for PII redaction spans and the matrix label mapping."""

from collections import Counter

# Only map annotations with sufficiently specific semantics. Keep all other
# source labels visible in the inventory, rather than calling them negatives.
MATRIX_LABELS = {
    "P001": "NAME PERSON GIVENNAME SURNAME DOCTORNAME FIRST_NAME LAST_NAME",
    "P003": "DATEOFBIRTH DATE_OF_BIRTH",
    "P006": "SEX GENDER",
    "P010": "SOCIALNUM SSN",
    "P011": "PASSPORTNUM PASSPORT",
    "P012": "DRIVERLICENSENUM DRIVER_LICENSE",
    "P013": "TAXNUM TAX_ID",
    "P018": "ADDRESS STREET STREET_ADDRESS BUILDINGNUM",
    "P019": "CITY COUNTY ZIPCODE POSTCODE",
    "P020": "EMAIL",
    "P021": "TELEPHONENUM PHONE_NUM PHONE PHONE_NUMBER",
    "P022": "FAX_NUMBER",
    "P023": "BANK_ROUTING_NUMBER IBAN",
    "P024": "CREDITCARDNUMBER CREDIT_CARD CREDIT_DEBIT_CARD",
    "P025": "CVV PIN",
    "P028": "SALARY",
    "P032": "IPV4 IPV6 IP_ADDRESS",
    "P033": "MACADDRESS MAC_ADDRESS",
    "P034": "DEVICE_IDENTIFIER",
    "P035": "HTTP_COOKIE",
    "P038": "USERNAME USER_NAME",
    "P039": "PASSWORD",
    "P040": "API_KEY",
    "P042": "COORDINATE",
    "P052": "MRN MEDICAL_RECORD_NUMBER",
    "P053": "HEALTH_PLAN_BENEFICIARY_NUMBER",
    "P054": "ALLERGIES",
    "P055": "MEDICATION",
    "P061": "RACE_ETHNICITY",
    "P062": "RELIGIOUS_BELIEF",
    "P064": "POLITICAL_VIEW",
    "P066": "SEXUALITY",
    "P069": "EMPLOYEE_ID",
    "P074": "VEHICLE_IDENTIFIER",
    "P075": "LICENSE_PLATE",
}
LOOKUP = {label: key for key, labels in MATRIX_LABELS.items() for label in labels.split()}
GLINER_LABELS = """
person full_name first_name middle_name last_name date_of_birth email phone_number
address street_address city state_or_region postal_code country government_id
national_id_number passport_number drivers_license_number license_number tax_id
tax_number bank_account account_number routing_number iban payment_card card_number
card_expiry card_cvv username ip_address account_id sensitive_account_id password
secret api_key access_token recovery_code sensitive_date document_date expiration_date
transaction_date
""".split()


def score(texts, gold, predictions):
    """Score end-exclusive character spans. A span succeeds only if every
    character is masked; unannotated-character removal is reported separately."""
    support = Counter()
    removed = Counter()
    partial = Counter()
    leaks = positive = 0
    outside = outside_removed = 0
    for text, spans, prediction in zip(texts, gold, predictions, strict=True):
        mask = bytearray(len(text))
        for start, end in prediction:
            mask[start:end] = b"\1" * (end - start)
        reference = bytearray(len(text))
        positive += bool(spans)
        doc_leaks = False
        for span in spans:
            key = str(span["label"]).upper()
            keys = [key, LOOKUP.get(key, "unmapped"), "all"]
            start, end = span["start"], span["end"]
            reference[start:end] = b"\1" * (end - start)
            covered = mask[start:end]
            success = bool(covered) and all(covered)
            support.update(keys)
            if success:
                removed.update(keys)
            elif any(covered):
                partial.update(keys)
            doc_leaks |= not success
        leaks += doc_leaks
        outside += reference.count(0)
        outside_removed += sum(
            predicted and not annotated
            for predicted, annotated in zip(mask, reference, strict=True)
        )
    return {
        "positive_documents": positive,
        "fully_redacted_documents": positive - leaks,
        "support": dict(support),
        "removed": dict(removed),
        "partial": dict(partial),
        "unannotated_characters": outside,
        "unannotated_characters_removed": outside_removed,
    }


def score_by_source(rows, predictions):
    results = {}
    sources = {row[0] for row in rows}
    if sources & {"mks-logic/SPY/medical", "mks-logic/SPY/legal"}:
        sources.add("mks-logic/SPY")
    for source in ["all", *sorted(sources)]:
        selected = [
            (text, spans, predicted)
            for (dataset, text, spans), predicted in zip(rows, predictions, strict=True)
            if source == dataset
            or dataset.startswith(f"{source}/")
            or (source == "all" and not dataset.startswith("synthetic-fixture/"))
        ]
        results[source] = score(*zip(*selected, strict=True))
    return results
