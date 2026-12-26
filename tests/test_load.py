"""Локальная самопроверка обоих сценариев на малых наборах."""

import unittest

from .stress import bulk, concurrent_clients


class LoadScenarios(unittest.TestCase):
    def test_roundtrip_detects_echo_and_missing_profiles(self):
        report = bulk(6)
        self.assertEqual(report["profiles"], 6)
        self.assertEqual(report["edits"], 1)
        self.assertEqual(report["versions"], 7)
        self.assertEqual(report["repeated_posts"], 0)
        measured = sum(report[k] for k in ("upload_s", "pull_s", "return_s", "verify_s"))
        self.assertGreaterEqual(report["total_s"] + 0.003, measured)

    def test_three_clients_merge_and_preserve_every_branch(self):
        report = concurrent_clients(3)
        self.assertEqual(report["clients"], 3)
        self.assertEqual(report["restored_queues"], 3)
        self.assertEqual(report["conflict_tips"], 3)
        self.assertEqual(report["choices"], 2)
        self.assertEqual(report["versions"], 11)
