import unittest

from .host import production_and_neighbors


class ReleaseBoundary(unittest.TestCase):
    def test_only_approved_new_reporter_is_removed_from_before_after_comparison(self):
        a = {
            "services": {"original": "abc"},
            "loaded": {"original": True},
            "utc": "start",
            "production_head": "0b68725d34e807b675cc9238f5659153eb0aed22",
            "production_clean": True,
            "protected_files": {"example": "digest"},
            "cron": "same",
        }
        b = {
            **a,
            "services": {"original": "abc", "new": "xyz"},
            "loaded": {"original": True, "new": True},
            "utc": "finish",
        }
        self.assertTrue(
            production_and_neighbors(a, b, "new")["existing_job_files_unchanged"]
        )
        for change in (
            {"cron": "changed"},
            {"loaded": {"original": False, "new": True}},
            {"services": {"original": "modified", "new": "xyz"}},
            {"services": {"original": "abc", "new": "xyz", "unexpected": "z"}},
        ):
            with self.assertRaises(ValueError):
                production_and_neighbors(a, b | change, "new")
