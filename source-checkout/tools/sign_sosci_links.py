"""Sign a private roster of SoSci links without exposing the signing secret."""

import argparse
import csv
import os
from pathlib import Path
import sys
from urllib.parse import urlencode, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "visualization_feedback_scripts_py"))
from sosci_context import SIGNED_FIELDS, SoSciContextError, read_sosci_context, sign_sosci_fields


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True, help="Private CSV with the five signed fields")
    parser.add_argument("--output", type=Path, required=True, help="New private CSV with signatures and URLs")
    parser.add_argument("--base-url", required=True, help="HTTPS address of the deployed TeachCL app")
    args = parser.parse_args()
    url = urlsplit(args.base_url)
    if url.scheme != "https" or not url.netloc or url.username or url.password or url.query or url.fragment:
        parser.error("--base-url must be an HTTPS URL without credentials, query or fragment")
    secret = os.environ.get("TEACHCL_SOSCI_HMAC_SECRET", "")
    if len(secret.encode("utf-8")) < 32:
        parser.error("Configure TEACHCL_SOSCI_HMAC_SECRET with at least 32 bytes")
    try:
        with args.input.open(encoding="utf-8-sig", newline="") as source:
            reader = csv.DictReader(source)
            if not reader.fieldnames or not set(SIGNED_FIELDS).issubset(reader.fieldnames):
                parser.error("Input CSV is missing required columns")
            rows = []
            for line, row in enumerate(reader, start=2):
                fields = {name: row[name] or "" for name in SIGNED_FIELDS}
                signature = sign_sosci_fields(fields, secret)
                try:
                    read_sosci_context({**fields, "signature": signature}, secret)
                except SoSciContextError:
                    parser.error(f"Invalid SoSci metadata on CSV line {line}")
                rows.append({**fields, "signature": signature,
                             "teachcl_url": args.base_url + "?" + urlencode({**fields, "signature": signature})})
        with args.output.open("x", encoding="utf-8", newline="") as target:
            writer = csv.DictWriter(target, fieldnames=[*SIGNED_FIELDS, "signature", "teachcl_url"])
            writer.writeheader()
            writer.writerows(rows)
    except OSError:
        parser.error("Could not read the input or create a new output file")


if __name__ == "__main__":
    main()
