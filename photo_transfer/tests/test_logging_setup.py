import re
import subprocess
import sys


def test_terminal_logging_overrides_existing_setup_and_prints_to_stdout():
    result = subprocess.run(
        [sys.executable, "-c", """
import logging
from src.logging_setup import configure_logging
logging.basicConfig(level=logging.WARNING)
configure_logging()
logging.getLogger('booth').info('Button press detected')
"""],
        capture_output=True,
        text=True,
        check=True,
        timeout=10,
    )

    assert "Terminal logging enabled" in result.stdout
    assert re.search(
        r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3} INFO \[MainThread\] booth: Button press detected",
        result.stdout,
    )
    assert result.stderr == ""
