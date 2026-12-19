"""Windowed PyInstaller entry point for the offline overlay."""
import sys

from .diagnostic_logging import NullTextStream, launcher_error_logger, safe_text_stream


def main(argv=None):
    sys.stdin = safe_text_stream(sys.stdin)
    sys.stdout = safe_text_stream(sys.stdout)
    sys.stderr = safe_text_stream(sys.stderr)
    try:
        from .cli import main as dispatch
        return dispatch(argv)
    except SystemExit as exc:
        if exc.code and isinstance(sys.stderr, NullTextStream):
            launcher_error_logger().error("Command line rejected; exit code=%s", exc.code)
        raise
    except Exception:
        launcher_error_logger().exception("Unhandled launcher failure")
        raise
