"""Start the API on 127.0.0.1 only: .venv/bin/python -m backend [--reload] [--port 8010]"""

import argparse

import uvicorn

from backend.config import HOST, PORT


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--reload", action="store_true", help="restart on code changes")
    args = ap.parse_args()
    uvicorn.run(
        "backend.main:create_app",
        factory=True,
        host=HOST,
        port=args.port,
        reload=args.reload,
        reload_dirs=["backend"] if args.reload else None,
    )


if __name__ == "__main__":
    main()
