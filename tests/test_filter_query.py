import sys
import unittest
from pathlib import Path

# torrent_search.py imports "modules.sources", so scrap_movies/ must be on the path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scrap_movies"))

from modules.torrent_search import TorrentSearch  # noqa: E402


class FilterQueryTest(unittest.TestCase):
    def setUp(self):
        self.filter = TorrentSearch().filter_query

    def test_unwanted_terms_are_removed(self):
        self.assertEqual(self.filter("inception official trailer review cast"), "inception official")

    def test_plural_terms_leave_no_stray_letters(self):
        for query in ("inception reviews", "inception casts", "inception watch online free"):
            self.assertEqual(self.filter(query), "inception")

    def test_equal_queries_give_identical_text(self):
        variants = ["inception", "Inception", "  INCEPTION  ", "inception trailer", "Inception  Trailer ", "inception  imdb"]
        self.assertEqual({self.filter(v) for v in variants}, {"inception"})

    def test_query_made_only_of_unwanted_terms_is_kept(self):
        self.assertEqual(self.filter("Trailer"), "trailer")


if __name__ == "__main__":
    unittest.main()
