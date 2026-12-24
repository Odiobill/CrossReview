"""Stage only the reviewed distribution files without installation side effects."""
import argparse
from contextlib import contextmanager
import json
from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ('.codex-plugin/plugin.json', '.mcp.json', 'launch.py', 'skills/crossreview/SKILL.md',
          'assets/crossreview.svg', 'assets/crossreview-dark.svg')
MODULES = ('__init__', '__main__', 'acp', 'changes', 'contracts', 'implementation', 'isolation', 'native_guard', 'mcp', 'provider',
           'plans', 'quota', 'receipts', 'repository', 'screen', 'service', 'snapshot', 'state', 'verdicts',
           'vault_paths', 'vault_contract', 'vault_catalog', 'vault_notes', 'vault_search', 'vault_index', 'vault')


@contextmanager
def fresh_output(out: Path):
    if any(parent.is_symlink() for parent in (out, *out.parents)):
        raise ValueError('Unsafe distribution output')
    out.mkdir(parents=True, exist_ok=False)
    try:
        yield
    except BaseException:
        shutil.rmtree(out)
        raise


def build(out: Path) -> Path:
    out = out.absolute()
    files = [(ROOT / 'plugin' / asset, out / asset) for asset in ASSETS]
    files.extend((ROOT / 'plugin' / 'crossreview' / (module + '.py'), out / 'crossreview' / (module + '.py'))
                 for module in MODULES)
    for source, _ in files:
        if not source.is_file() or any(parent.is_symlink() for parent in (source, *source.parents)):
            raise ValueError(f'Unsafe distribution source: {source.relative_to(ROOT)}')
    with fresh_output(out):
        for source, target in files:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
    return out


def build_marketplace(out: Path) -> Path:
    out = out.absolute()
    with fresh_output(out):
        build(out / 'crossreview')
        index = out / '.agents/plugins/marketplace.json'
        index.parent.mkdir(parents=True)
        marketplace = {
            'name': 'crossreview-local',
            'plugins': [{
                'name': 'crossreview',
                'source': {'source': 'local', 'path': './crossreview'},
                'policy': {'installation': 'AVAILABLE', 'authentication': 'ON_INSTALL'},
                'category': 'Developer Tools',
            }],
        }
        index.write_text(json.dumps(marketplace, indent=2) + '\n', encoding='utf-8')
    return out


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--out', type=Path, help='fresh plugin directory')
    mode.add_argument('--marketplace-out', type=Path, help='fresh local marketplace directory')
    args = parser.parse_args()
    try:
        print(build(args.out) if args.out else build_marketplace(args.marketplace_out))
    except (OSError, ValueError) as error:
        parser.error(str(error))
