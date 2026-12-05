"""Windowed PyInstaller entry point for the offline overlay."""
import sys

from .diagnostic_logging import configure_diagnostic_logging, safe_text_stream


def main(argv=None):
    sys.stdin = safe_text_stream(sys.stdin)
    sys.stdout = safe_text_stream(sys.stdout)
    sys.stderr = safe_text_stream(sys.stderr)
    logger = configure_diagnostic_logging()
    try:
        from .cli import main as dispatch
        return dispatch(argv)
    except Exception:
        logger.exception("Unhandled launcher failure")
        raise
