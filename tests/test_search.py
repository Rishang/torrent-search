import sys
import time
import unittest
from pathlib import Path

# torrent_search.py imports "modules.sources", so scrap_movies/ must be on the path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scrap_movies"))

from modules.torrent_search import TorrentSearch  # noqa: E402

from scrap_movies.data import TypeQuery  # noqa: E402


class FakeSource:
    def __init__(self, titles, delay=0.0, fail=False):
        self.titles, self.delay, self.fail, self.category = titles, delay, fail, "movie"

    def search(self, text):
        time.sleep(self.delay)
        if self.fail:
            raise RuntimeError("site down")
        return [TypeQuery(host="https://x.test", url=f"/{t}", title=t) for t in self.titles]


class SearchOrderTest(unittest.TestCase):
    def test_results_follow_source_order_not_thread_finish_order(self):
        ts = TorrentSearch()
        ts.models = {
            "slow": FakeSource(["a", "b"], delay=0.3),
            "down": FakeSource([], fail=True),
            "fast": FakeSource(["c", "d"]),
        }
        for _ in range(3):
            self.assertEqual([r.title for r in ts.search("q")], ["a", "b", "c", "d"])

    def test_same_title_from_two_sources_is_kept_once_first_wins(self):
        ts = TorrentSearch()
        ts.models = {"one": FakeSource(["a", "b"]), "two": FakeSource(["b", "c"])}
        self.assertEqual([r.title for r in ts.search("q")], ["a", "b", "c"])
        self.assertEqual(ts.search_results[1].url, "https://x.test/b")


if __name__ == "__main__":
    unittest.main()
