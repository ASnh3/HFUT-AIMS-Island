"""Entry point for the AIMS account-usage desktop widget."""

import sys


if "--web-session-worker" in sys.argv:
    from aims_usage.web_session import run_worker

    raise SystemExit(run_worker())

from aims_usage.account_ui import main


if __name__ == "__main__":
    raise SystemExit(main())
