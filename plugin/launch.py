"""Start the bundled service independently of the caller's Python environment."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from crossreview.__main__ import main

if __name__ == '__main__':
    sys.exit(main())
