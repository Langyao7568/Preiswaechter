import unittest
from contextlib import chdir
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch


class DatenordnerTestCase(unittest.TestCase):
    def setUp(self):
        self.ordner = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(chdir(self.ordner))
        self.enterContext(patch("waechter.ORDNER", self.ordner))
