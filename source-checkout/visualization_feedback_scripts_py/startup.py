"""Check production configuration before starting the container."""

import os
import sys


def main():
    if not os.environ.get("OPENAI_API_KEY", "").strip():
        sys.exit("OPENAI_API_KEY must be configured.")
    if os.environ.get("TEACHCL_REQUIRE_SOSCI", "true").lower() == "true":
        if len(os.environ.get("TEACHCL_SOSCI_HMAC_SECRET", "").encode("utf-8")) < 32:
            sys.exit("TEACHCL_SOSCI_HMAC_SECRET must contain at least 32 bytes.")
        if not os.environ.get("DATABASE_URL", "").strip():
            sys.exit("DATABASE_URL must be configured.")
    if len(sys.argv) < 2:
        sys.exit("No application command supplied.")
    os.execvp(sys.argv[1], sys.argv[1:])


if __name__ == "__main__":
    main()
