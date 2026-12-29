"""Local-first smart home widget."""
import argparse
import sys


def main():
    parser = argparse.ArgumentParser(prog="python3 -m smarthome", description=__doc__)
    parser.add_argument("--setup", action="store_true", help="store credentials and choose devices")
    parser.add_argument("--demo", action="store_true", help="run with simulated devices")
    args = parser.parse_args()
    if args.setup:
        from .setup import main as setup
        return setup()
    from .widget import main as widget
    return widget(demo=args.demo)


if __name__ == "__main__":
    sys.exit(main())
