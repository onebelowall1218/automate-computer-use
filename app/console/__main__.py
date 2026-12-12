import argparse

from app.console.api import DEFAULT_URL, ConsoleApi
from app.console.ui import ConsoleWindow


def main():
    parser = argparse.ArgumentParser(description="Side console for the desktop agent.")
    parser.add_argument("--api-url", default=DEFAULT_URL)
    args = parser.parse_args()
    ConsoleWindow(ConsoleApi(args.api_url)).run()


if __name__ == "__main__":
    main()
