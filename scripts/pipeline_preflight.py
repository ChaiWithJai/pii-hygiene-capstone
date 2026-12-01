"""Fail before pipeline mutation if the selected local environment is incomplete."""

import shutil

from common.config import get_settings
from common.db import connect


def main():
    settings = get_settings()
    required = ("openpii_train.jsonl", "nemotron_train.parquet", "spy_medical.jsonl", "spy_legal.jsonl")
    missing = [name for name in required if not (settings.raw_dir / name).is_file()]
    if missing:
        raise FileNotFoundError(f"Required source files missing: {missing}; download sources explicitly")
    if not shutil.which("tesseract"):
        raise RuntimeError("Tesseract is required; use the worker container or install the OCR runtime")
    with connect() as conn, conn.cursor() as cursor:
        cursor.execute("SELECT 1")
        assert cursor.fetchone()[0] == 1
    print("source availability, OCR executable, and warehouse connectivity verified")


if __name__ == "__main__":
    main()
