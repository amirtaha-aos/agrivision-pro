import hashlib
import io
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch

import install_models


class InstallModelsTests(unittest.TestCase):
    def test_digest_required_before_writing_and_existing_weights_preserved(self):
        stream = io.BytesIO()
        with tarfile.open(fileobj=stream, mode='w:gz') as archive:
            entry = tarfile.TarInfo('models/field_research/apple.pt')
            entry.size = 3
            archive.addfile(entry, io.BytesIO(b'abc'))
        payload = stream.getvalue()
        with tempfile.TemporaryDirectory() as folder, patch.object(
            install_models, 'SHA256', hashlib.sha256(payload).hexdigest()
        ):
            target = Path(folder) / entry.name
            with self.assertRaises(ValueError):
                install_models.install(payload[:-1], folder)
            self.assertFalse(target.exists())
            self.assertEqual(install_models.install(payload, folder), 1)
            self.assertEqual(target.read_bytes(), b'abc')
            target.write_bytes(b'local')
            self.assertEqual(install_models.install(payload, folder), 0)
            self.assertEqual(target.read_bytes(), b'local')
