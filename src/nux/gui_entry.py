"""Optional desktop application entry point."""
import argparse
import logging
import sys
from contextlib import ExitStack


def main(argv=None):
    parser = argparse.ArgumentParser(description="Mighty Controller desktop editor")
    parser.add_argument("--demo", action="store_true", help="use the offline preset bank")
    parser.add_argument("--reset-window-geometry", action="store_true", help="use the first-launch rack size")
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--log", help="new diagnostic log file")
    args = parser.parse_args(argv)
    try:
        from .desktop import launch
    except ImportError as exc:
        print(f"Could not load the GUI ({exc}). Run ./install.sh from the project directory "
              "for the desktop editor. For Qt libraries or the optional gui extra, "
              "see docs/development.md. CLI-only installations can use nux.", file=sys.stderr)
        return 1
    try:
        with ExitStack() as stack:
            handlers = [logging.StreamHandler()]
            if args.log:
                from .research import private_file
                handlers.append(logging.StreamHandler(stack.enter_context(private_file(args.log))))
            logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                                handlers=handlers, format="%(asctime)s %(levelname)s %(name)s %(message)s")
            return launch(args.demo, args.reset_window_geometry)
    except OSError as exc:
        print(exc, file=sys.stderr)
        return 1
