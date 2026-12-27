"""Serves the web page over the made-up test city, for the browser tests."""

import tempfile
import time
from pathlib import Path

import uvicorn
from fake_city import build

from transit_points.api import create_app

STEP_S = 0.15  # long enough for a test to see each step


def main() -> None:
    with tempfile.TemporaryDirectory() as root:
        calculator = build(Path(root))
        run = calculator.run

        def slowly(*args):
            for item in run(*args):
                yield item
                time.sleep(STEP_S)

        calculator.run = slowly
        app = create_app(calculator, dict.fromkeys(("suggest", "calculate", "report"), 10_000))
        uvicorn.run(app, host="127.0.0.1", port=8765, access_log=False, log_level="warning")


if __name__ == "__main__":
    main()
