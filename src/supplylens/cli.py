"""Start the local API with operator-controlled upstream origins."""

import argparse
import os
import sys

import uvicorn

from supplylens.api import create_app


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, '{"error":"invalid_arguments"}\n')


def main(argv=None):
    parser = Parser(prog="supplylens")
    parser.add_argument(
        "--alpha-url", default=os.getenv("SUPPLYLENS_ALPHA_URL", "http://127.0.0.1:9001")
    )
    parser.add_argument(
        "--beta-url", default=os.getenv("SUPPLYLENS_BETA_URL", "http://127.0.0.1:9002")
    )
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve")
    serve.add_argument("--port", type=int, default=8000)
    args = parser.parse_args(argv)
    if not 0 <= args.port <= 65535:
        parser.error("invalid port")
    try:
        app = create_app(alpha=args.alpha_url, beta=args.beta_url)
        uvicorn.run(app, host="127.0.0.1", port=args.port, access_log=False)
        return 0
    except (ValueError, OSError):
        print('{"error":"configuration_error"}', file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
