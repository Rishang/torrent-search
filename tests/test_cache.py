"""Run from the project root: uv run python -m unittest discover -s tests"""

import hashlib
import tempfile
import threading
import time
import unittest
from pathlib import Path

import niquests

from scrap_movies import cache
from scrap_movies.modules.sources import YtsTv


def make_response(body=b"hello", status=200, url="https://x.test/a"):
    r = niquests.Response()
    r.status_code = status
    r._content = body
    r.url = url
    r.encoding = "utf-8"
    return r


class CacheTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.patches = (cache.DB_PATH, cache.TTL, cache._db)
        cache.DB_PATH = Path(self.tmp.name) / "db.json"
        cache.TTL = 3600
        cache._db = None
        self.addCleanup(self.restore)

    def restore(self):
        if cache._db is not None:
            cache._db.close()
        cache.DB_PATH, cache.TTL, cache._db = self.patches

    def test_round_trip_keeps_bytes_and_json(self):
        cache.save("https://x.test/a", None, make_response(b"\x00\xffbin"))
        self.assertEqual(cache.load("https://x.test/a").content, b"\x00\xffbin")

        cache.save("https://x.test/j", None, make_response(b'{"a": 1}'))
        self.assertEqual(cache.load("https://x.test/j").json(), {"a": 1})

    def test_params_are_part_of_the_key(self):
        cache.save("https://x.test/a", {"q": "1"}, make_response())
        self.assertIsNotNone(cache.load("https://x.test/a", {"q": "1"}))
        self.assertIsNone(cache.load("https://x.test/a", {"q": "2"}))
        self.assertIsNone(cache.load("https://x.test/a"))

    def test_only_200_is_cached(self):
        for status in (403, 404, 503):
            cache.save("https://x.test/e", None, make_response(status=status))
        self.assertIsNone(cache.load("https://x.test/e"))

    def test_expired_entry_is_a_miss_and_gets_purged(self):
        cache.TTL = 1
        cache.save("https://x.test/old", None, make_response())
        time.sleep(1.1)
        self.assertIsNone(cache.load("https://x.test/old"))

        cache.save("https://x.test/new", None, make_response())
        self.assertEqual([r["key"] for r in cache._open().all()], ["https://x.test/new?[]"])

    def test_ttl_zero_turns_the_cache_off(self):
        cache.save("https://x.test/a", None, make_response())
        cache.TTL = 0
        self.assertIsNone(cache.load("https://x.test/a"))
        cache.save("https://x.test/b", None, make_response())
        cache.TTL = 3600
        self.assertIsNone(cache.load("https://x.test/b"))

    def test_damaged_file_is_reset_instead_of_breaking_the_cache(self):
        cache.DB_PATH.write_text("{not json")
        self.assertIsNone(cache.load("https://x.test/a"))

        cache.save("https://x.test/a", None, make_response())
        self.assertIsNotNone(cache.load("https://x.test/a"))

    def test_parallel_writes_all_land(self):
        def write(i):
            cache.save(f"https://x.test/{i}", None, make_response(str(i).encode()))

        threads = [threading.Thread(target=write, args=(i,)) for i in range(30)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        found = sum(cache.load(f"https://x.test/{i}") is not None for i in range(30))
        self.assertEqual(found, 30)


class YtsTvChallengeTest(unittest.TestCase):
    def test_solution_hashes_to_three_leading_zeros(self):
        html = '<script>(function(){var t="1796753520.ccb6f3c3",k="x"})()</script>'
        solution = YtsTv()._solve_challenge(html)
        self.assertTrue(solution.startswith("1796753520.ccb6f3c3."))
        self.assertTrue(hashlib.sha256(solution.encode()).hexdigest().startswith("000"))

    def test_page_without_a_challenge_gives_none(self):
        self.assertIsNone(YtsTv()._solve_challenge("<html>normal page</html>"))


if __name__ == "__main__":
    unittest.main()
