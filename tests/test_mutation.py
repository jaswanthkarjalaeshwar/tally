"""Runs the mutation evaluation (evals/mutation/run_mutations.py) as part of the suite."""

import json
import os
import subprocess
import sys
import unittest

from tests import helpers as h


class Mutation(unittest.TestCase):
    def test_every_mutation_is_detected(self):
        script = os.path.join(h.ROOT, "evals", "mutation", "run_mutations.py")
        p = subprocess.run([sys.executable, script], capture_output=True, text=True, encoding="utf-8", timeout=600)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        res = json.loads(p.stdout)
        self.assertEqual(res["detected"], res["total"])
        self.assertGreaterEqual(res["total"], 7)


if __name__ == "__main__":
    unittest.main()
