from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from crossreview.contracts import Host, Json
from crossreview.receipts import Ledger
from crossreview.state import Store
from crossreview.vault_catalog import Catalog
from tests.repos import make_repo, run


class VaultCase(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.host = Host(make_repo(self.base / 'atlas'), 'request', 'main', False)
        self.root = self.base / 'vault'
        self.root.mkdir()
        run(self.root, 'init', '-q')
        self.store = Store(self.base / 'private' / 'db')
        self.ledger = Ledger(self.store)
        self.catalog = Catalog(self.store, self.ledger)
        other = Store(self.store.path)
        self.other = Catalog(other, Ledger(other))

    def control(self, action: str, **fields) -> Json:
        if action != 'status' and 'generation' not in fields:
            fields['generation'] = self.control('status')['generation']
        return self.catalog.manage(self.host, dict(action=action, **fields))
