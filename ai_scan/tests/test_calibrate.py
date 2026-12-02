import unittest

from ai_scan.core import calibrate


class CalibratePathTest(unittest.TestCase):
    def test_project_root_and_existing_pom_are_discoverable(self):
        self.assertTrue((calibrate._ROOT / "pages").is_dir())
        entries = calibrate._page_locators(
            calibrate._ROOT / "pages" / "primary")
        self.assertGreater(len(entries), 0)
        self.assertTrue(all(item["file"].startswith("pages/") for item in entries))


if __name__ == "__main__":
    unittest.main()
