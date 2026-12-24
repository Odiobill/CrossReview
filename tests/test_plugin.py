from collections import Counter
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET

from crossreview.provider import personal_destination
from crossreview.repository import resolve
from crossreview.state import Store
from tests.repos import make_repo
from tools.acceptance import vault_client
from tools.build_plugin import build


class PluginTests(unittest.TestCase):
    release_version = '0.1.10'

    def test_balanced_guidance(self):
        stage = build(Path(self.enterContext(tempfile.TemporaryDirectory())) / 'plugin')
        from crossreview.mcp import DESCRIPTIONS, GUIDANCE
        skill = (stage / 'skills/crossreview/SKILL.md').read_text()
        for guidance in (skill, GUIDANCE):
            with self.subTest(source=guidance[:30]):
                self.assertIn('plan_status', guidance)
                for phrase in ('main', 'origin=controller', 'one task', 'continuation', 'inquiry',
                               'unresolved', 'authorize_plan', 'complete_plan', 'revoke_plan',
                               'fresh native Codex reviewer'):
                    self.assertIn(phrase, guidance)
        expected = {
            'review': ('fresh native Codex reviewer', 'legacy', 'verify relevant binaries'),
            'delegate': ('origin=controller', 'one task', 'authorized named plan', 'unresolved'),
            'manage': ('main controller', 'authorize_plan', 'plan_status', 'continuation', 'inquiry',
                       'complete_plan', 'revoke_plan'),
            'vault': ('local personal knowledge', 'exact note filenames'),
        }
        for tool, rules in expected.items():
            with self.subTest(tool=tool):
                for rule in rules:
                    self.assertIn(rule, DESCRIPTIONS[tool])

    def test_listing_and_standalone_icons(self):
        with tempfile.TemporaryDirectory() as temporary:
            stage = build(Path(temporary) / 'plugin')
            manifest = json.loads((stage / '.codex-plugin/plugin.json').read_text())
            source = Path(__file__).resolve().parents[1] / 'plugin/.codex-plugin/plugin.json'
            source_version = json.loads(source.read_text())['version']
            self.assertEqual(manifest['name'], 'crossreview')
            self.assertEqual(manifest['version'], source_version)
            self.assertEqual(manifest['version'], self.release_version)
            self.assertIn('personal', manifest['description'].lower())
            self.assertIn('consent', manifest['interface']['longDescription'].lower())
            self.assertRegex(source_version, r'\A(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}\Z')
            ui = manifest['interface']
            self.assertEqual(ui['displayName'], 'CrossReview')
            self.assertIn('Independent perspectives. Shared knowledge.', ui['longDescription'])
            ns = '{http://www.w3.org/2000/svg}'
            for suffix, variant, primary, accent in (
                    ('', '', '#4332C5', '#08BAA2'), ('Dark', '-dark', '#7060E8', '#23DCC1')):
                asset = f'./assets/crossreview{variant}.svg'
                for field in ('logo', 'composerIcon'):
                    self.assertEqual(ui[field + suffix], asset)
                self.assertEqual(ui['brandColor' + suffix], primary)
                svg = ET.parse(stage / asset).getroot()
                self.assertEqual(svg.tag, ns + 'svg')
                self.assertEqual(svg.attrib, dict(width='96', height='96', viewBox='0 0 96 96'))
                self.assertEqual([node.tag for node in svg.iter()],
                                 [ns + 'svg', ns + 'title'] + [ns + 'path'] * 3)
                title, back, front, check = svg
                self.assertEqual(title.text, 'CrossReview')
                self.assertFalse(title.attrib)
                self.assertEqual([path.get('fill') for path in (back, front, check)],
                                 [accent, primary, 'none'])
                self.assertEqual(check.get('stroke'), 'white')
                for path in (back, front, check):
                    self.assertRegex(path.get('d', ''), r'^[Mm][0-9 ,MmHhVvCcLlZz-]+$')
                    self.assertLessEqual(set(path.attrib), {'fill', 'd', 'stroke', 'stroke-width',
                                                            'stroke-linecap', 'stroke-linejoin'})
                    self.assertNotIn('url(', ''.join(path.attrib.values()).lower())

    def test_marketplace_describes_balanced_and_resumable_plans(self):
        stage = build(Path(self.enterContext(tempfile.TemporaryDirectory())) / 'plugin')
        manifest = json.loads((stage / '.codex-plugin/plugin.json').read_text())
        for listing in (manifest['description'], manifest['interface']['longDescription']):
            self.assertIn('Balanced', listing)
            self.assertIn('resumable plans', listing.lower())

    def test_packaged_release_links_to_matching_tag_notes_and_upgrade(self):
        stage = build(Path(self.enterContext(tempfile.TemporaryDirectory())) / 'plugin')
        manifest = json.loads((stage / '.codex-plugin/plugin.json').read_text())
        root = Path(__file__).resolve().parents[1]
        readme = (root / 'README.md').read_text()
        releases = 'https://github.com/Odiobill/CrossReview/releases/tag'
        version = manifest['version']
        notes = f'docs/releases/{version}.md'
        self.assertIn(f'[CrossReview v{version}]({releases}/v{version})', readme)
        self.assertIn(f'[CrossReview v0.1.9]({releases}/v0.1.9)', readme)
        self.assertNotIn(f'v{version} release candidate', readme)
        self.assertIn(f'({notes})', readme)
        self.assertIn(f'({notes}#upgrade)', readme)
        self.assertTrue((root / notes).is_file())
        release = (root / notes).read_text()
        self.assertEqual(release.splitlines()[0], f'# CrossReview {version}')
        self.assertRegex(release, r'(?m)^## Upgrade$')
        self.assertIn('upgrade_required', release)
        self.assertIn('(../../README.md#upgrading-from-011)', release)
        self.assertIn(f'(../validation/{version}-release.md)', release)
        for document in (manifest['description'], manifest['interface']['longDescription'],
                         (stage / 'skills/crossreview/SKILL.md').read_text(), readme, release):
            for term in ('consent', 'repository', 'default'):
                self.assertIn(term, document.lower())

    def test_delegated_review_routing(self):
        stage = build(Path(self.enterContext(tempfile.TemporaryDirectory())) / 'plugin')
        skill = (stage / 'skills/crossreview/SKILL.md').read_text()
        readme = (Path(__file__).resolve().parents[1] / 'README.md').read_text()
        self.assertIn('fresh native Codex reviewer', skill)
        self.assertLess(skill.index('fresh native Codex reviewer'), skill.index('use `review`'))
        for term in ('task specification and quality', 'fixes of delegated work',
                     'branch review including mixed', 'uncertain authorship',
                     'external-only', 'leave the gate open', 'reviewed range', 'reviewer count',
                     'unrelated workflow gates, use `review`', 'one task or a named plan',
                     'preimages', 'independently', 'write_paths', 'include_existing', 'task_id'):
            self.assertIn(term, skill.lower())
        for document in (skill, readme):
            for action in ('enable', 'disable', 'enable_implementation', 'disable_implementation',
                           'status', 'doctor', 'status with quota', 'doctor with quota'):
                self.assertIn('`$crossreview ' + action + '`', document)

    def test_vault_guidance(self):
        with tempfile.TemporaryDirectory() as temporary:
            self.stage = build(Path(temporary) / 'plugin')
            self.manifest = json.loads((self.stage / '.codex-plugin/plugin.json').read_text())
            skill = (self.stage / 'skills/crossreview/SKILL.md').read_text()
            for action in ("connect", "status", "adopt", "detach", "bind", "disconnect",
                           "remember", "recall", "forget"):
                self.assertIn("$crossreview vault " + action, skill)
            for phrase in ('no automatic vault calls', 'capture only', 'explicit forget', 'text and git history remain'):
                self.assertIn(phrase, skill.lower())
            for phrase in ('lowercase .md', 'staging.md', 'FAQ', 'established product policy',
                           'No explicit remember command', 'returned generation', 'successful write result'):
                self.assertIn(phrase, skill)
            self.assertIn('durable workflow', skill.split('---')[1])
            self.assertIn("new evidence", skill.lower())
            self.assertIn("vault", self.manifest["description"].lower())

    def test_packaged_untrusted_cli_cannot_enroll_or_dispatch(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        stage = build(home / 'plugin')
        repo = make_repo(home / 'repo')
        (repo / 'file.txt').write_text('updated')
        cli = home / 'bin/agy'
        cli.parent.mkdir()
        cli.write_text('#!/bin/sh\ntouch "$HOME/launched"\n')
        cli.chmod(0o700)
        job = dict(kind='ordinary', purpose='check', origin='user',
                   target_mode='working', base='HEAD', deliverable='review')
        with vault_client(home, stage, Counter()) as call:
            self.assertEqual(call('manage', action='enable', personal=True)['reason'], 'invalid_arguments')
            blocked = call('manage', action='enable')
            self.assertEqual(blocked['reason'], 'provider_not_ready')
            self.assertIn('untrusted_installation', blocked['reasons'])
            summary = blocked['readiness']['summary'].lower()
            for term in ('native', 'installation', 'agy'):
                self.assertIn(term, summary)
            self.assertEqual(call('manage', action='status')['grant'], 'missing')
        store = Store(home / '.local/state/crossreview/state.sqlite3')
        challenge = store.begin(resolve(repo, None).key, personal_destination(), 'prior', True)
        store.decide(challenge, 'accept')
        with vault_client(home, stage, Counter()) as call:
            status = call('manage', action='status')
            self.assertEqual(status['grant'], 'enabled')
            self.assertEqual(status['readiness']['state'], 'blocked')
            self.assertEqual(call('manage', action='enable')['reason'], 'provider_not_ready')
            self.assertEqual(call('review', **job)['route'], 'native')
            self.assertEqual(call('review', **job)['state'], 'pending')
            self.assertEqual(call('review', external_only=True, **job)['route'], 'none')
            self.assertEqual(call('delegate', **dict(job, kind='delegate'))['route'], 'none')
            self.assertEqual(call('manage', action='disable')['grant'], 'disabled')
        self.assertFalse((home / 'launched').exists())

    def test_packaged_commands(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            first = build(root / 'first plugin')
            second = build(root / 'second plugin')
            manifest = '.codex-plugin/plugin.json'
            self.assertEqual((first / manifest).read_bytes(), (second / manifest).read_bytes())
            config = json.loads((first / '.mcp.json').read_text())['mcpServers']['crossreview']
            self.assertEqual(config, dict(command='python3', args=['-ISB', './launch.py'], cwd='.', tool_timeout_sec=480))
            self.assertEqual({p.relative_to(first).as_posix() for p in first.rglob('*') if p.is_file()}, {
                'assets/crossreview.svg', 'assets/crossreview-dark.svg',
                manifest, '.mcp.json', 'launch.py', 'skills/crossreview/SKILL.md',
                *('crossreview/' + name + '.py' for name in ('__init__', '__main__', 'acp', 'changes', 'contracts', 'implementation', 'isolation', 'native_guard', 'mcp', 'plans', 'provider', 'quota', 'receipts', 'repository', 'screen', 'service', 'snapshot', 'state', 'verdicts', 'vault_paths', 'vault_contract', 'vault_catalog', 'vault_notes', 'vault_search', 'vault_index', 'vault')),
            })
            unrelated = root / 'unrelated'
            unrelated.mkdir()
            (unrelated / 'crossreview.py').write_text('raise RuntimeError("decoy ran")')
            fake_bin = root / 'bin'
            fake_bin.mkdir()
            fake_agy = fake_bin / 'agy'
            marker = root / 'provider-started'
            fake_agy.write_text(f'#!/bin/sh\ntouch "{marker}"\n')
            fake_agy.chmod(0o755)
            home = root / 'home'
            home.mkdir()
            requests = [dict(id=1, method='initialize', params=dict(protocolVersion='2025-11-25', capabilities={})),
                        dict(method='notifications/initialized'), dict(id=2, method='tools/list')]
            result = subprocess.run(['python3', '-ISB', str(first / 'launch.py')], cwd=unrelated,
                                    env=dict(os.environ, HOME=str(home), PYTHONPATH=str(unrelated), PATH=str(fake_bin) + ':' + os.environ['PATH']),
                                    input=''.join(json.dumps(dict(jsonrpc='2.0', **req)) + '\n' for req in requests),
                                    text=True, capture_output=True, timeout=10, check=True)
            self.assertEqual(result.stderr, '')
            reply = [json.loads(line) for line in result.stdout.splitlines()]
            guidance = reply[0]['result']['instructions']
            for phrase in ('vault_connected=false', 'No routine lookups', 'independent basis', 'status'):
                self.assertIn(phrase, guidance)
            tools = {item['name']: item for item in next(item['result']['tools'] for item in reply if item.get('id') == 2)}
            self.assertEqual(set(tools), {'review', 'delegate', 'manage', 'vault'})
            self.assertEqual(set(tools['manage']['inputSchema']['properties']['action']['enum']),
                             {'enable', 'disable', 'status', 'doctor', 'enable_implementation', 'disable_implementation',
                              'authorize_plan', 'plan_status', 'complete_plan', 'revoke_plan'})
            refresh = tools['manage']['inputSchema']['properties'].get('refresh_quota')
            self.assertEqual(refresh, dict(type='boolean', default=False))
            vault = tools['vault']
            for phrase in ('lowercase .md', 'staging.md'):
                self.assertIn(phrase, vault['description'])
                self.assertIn(phrase, vault['inputSchema']['properties']['name']['description'])
            for phrase in ('established product policy', 'FAQ', 'returned generation', 'successful write result'):
                self.assertIn(phrase, guidance)
            self.assertFalse(marker.exists())
            skill = (first / 'skills/crossreview/SKILL.md').read_text()
            for instructions in (skill, guidance):
                for term in ('personal mode', 'external_only', 'one independent local review',
                             'version_check', 'refresh_quota', 'existing cli profile',
                             'full worktree'):
                    self.assertIn(term, instructions.lower())
            self.assertIn('consent', guidance.lower())
            for name in ('review', 'delegate', 'manage'):
                self.assertNotIn('blocked', tools[name]['description'].lower())
            for action in ('enable', 'disable', 'status', 'doctor'):
                self.assertIn('$crossreview ' + action, skill)

    def run_builder(self, *args):
        script = Path(__file__).resolve().parents[1] / 'tools/build_plugin.py'
        return subprocess.run(['python3', '-B', script, *args], capture_output=True,
                              text=True, timeout=10)

    def test_marketplace_contains_identical_plugin(self):
        with tempfile.TemporaryDirectory() as temporary:
            stage = Path(temporary) / 'ordinary stage'
            market = Path(temporary) / 'local market'
            for option, target in (('--out', stage), ('--marketplace-out', market)):
                result = self.run_builder(option, target)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.strip(), str(target))
            index = market / '.agents/plugins/marketplace.json'
            self.assertEqual(json.loads(index.read_text()), {
                'name': 'crossreview-local',
                'plugins': [{
                    'name': 'crossreview',
                    'source': {'source': 'local', 'path': './crossreview'},
                    'policy': {'installation': 'AVAILABLE', 'authentication': 'ON_INSTALL'},
                    'category': 'Developer Tools',
                }],
            })
            expected = {market / 'crossreview' / p.relative_to(stage): p.read_bytes()
                        for p in stage.rglob('*') if p.is_file()}
            expected[index] = index.read_bytes()
            self.assertEqual({p: p.read_bytes() for p in market.rglob('*') if p.is_file()}, expected)

    def test_marketplace_refuses_existing_or_symlink_outputs(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            existing = root / 'existing'
            existing.mkdir()
            marker = existing / 'marker'
            marker.write_text('keep')
            link = root / 'link'
            link.symlink_to(existing)
            for target in (existing, marker, link, link / 'child'):
                with self.subTest(target=target):
                    result = self.run_builder('--marketplace-out', target)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertRegex(result.stderr, 'File exists|Unsafe distribution output')
                    self.assertTrue(link.is_symlink())
                    self.assertEqual(list(existing.iterdir()), [marker])
                    self.assertEqual(marker.read_text(), 'keep')

    def test_builder_requires_one_mode(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            result = self.run_builder('--out', root / 'stage', '--marketplace-out', root / 'market')
            self.assertEqual(result.returncode, 2)
            self.assertIn('not allowed with argument', result.stderr)
            self.assertEqual(list(root.iterdir()), [])
