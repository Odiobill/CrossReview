"""Start the local stdio server with private per-user state."""
from pathlib import Path
import sys

from .contracts import Blocked
from .mcp import serve
from .service import Service
from .state import Store


def main() -> int:
    path = Path.home() / '.local/state/crossreview/state.sqlite3'
    try:
        if not path.is_absolute() or any((parent / '.git').exists() for parent in path.parents):
            raise Blocked('unsafe_state_location')
        service = Service(Store(path))
    except (Blocked, OSError):
        print('CrossReview state unavailable', file=sys.stderr)
        return 1
    return serve(sys.stdin.buffer, sys.stdout.buffer, service)


if __name__ == '__main__':
    sys.exit(main())
