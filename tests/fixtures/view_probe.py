import json
import sys
from pathlib import Path


def write(path):
    try:
        Path(path).write_text('probe')
        return True
    except OSError:
        return False


print(json.dumps({
    'project_files': sorted(path.name for path in Path('/project').iterdir()),
    'can_write': write('/project/new.txt'),
    'can_read_private': Path(sys.argv[1]).exists(),
    'network': any(line.split(':')[0].strip() != 'lo' for line in Path('/proc/net/dev').read_text().splitlines()[2:]),
    'git_visible': Path('/project/.git').exists(),
    'scratch_write': write('/tmp/scratch.txt'),
}), flush=True)
