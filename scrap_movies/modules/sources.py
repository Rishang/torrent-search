import hashlib
import re
import urllib.parse

import niquests
from bs4 import BeautifulSoup
from lxml.etree import _Element

from scrap_movies import cache
from scrap_movies.data import ModelTorrent, TypeQuery, TypeTorrent
from scrap_movies.utils import log, new_session, threads

"""
YTS sources
"""

sources = {
    "yts": "https://yts.mx",  # www.yts.nz
    "ytsmovie": "https://ytstvmovies.me",
    "ytstv": "https://ytstv.cc",
    "1337x": "https://1337x.to",
    "kickass": "https://kattracker.com",
    "piratebay": "https://thepiratebay0.org",
    "torrentdownload": "https://www.torrentdownload.info",
}


class YtsMx(ModelTorrent):
    def __init__(self, host=sources["yts"]) -> None:
        super().__init__()
        self.host = host
        self.available_categories["movie"] = "ajax/search"

    def pre_search(self, query: str) -> list[TypeQuery]:
        endpoint = self.__search_url__(query)

        try:
            response = self.request(
                endpoint,
                params={
                    "query": query,
                },
                timeout=20,
            )

            self.search_results = response.json()["data"]
        except KeyError as e:
            log.error(e)
            return []

        data = []
        for i in self.search_results:
            data.append(
                TypeQuery(
                    host=self.host,
                    url=i["url"],
                    title=i["title"] + " " + i["year"] + " #YTS",
                    img=i["img"],
                )
            )
        return data

    def describe(self, selected: TypeQuery) -> list[TypeTorrent]:
        page = self.find_dom_jspath(
            selected.url,
            "div.modal-torrent",
        )

        data = []
        for i in page:
            size = i.select_one("p:nth-child(5)").text
            quality = i.select_one(".modal-quality").text
            magnet_url = i.select_one(".magnet-download").attrs["href"]
            # print(size, quality, magnet_url)

            data.append(
                TypeTorrent(
                    title=selected.title,
                    url=magnet_url,
                    size_bytes=size,
                    # date_uploaded=i["date_uploaded"],
                    quality=quality,
                    is_magent=True,
                )
            )
        return data


class YtsMovie(ModelTorrent):
    def __init__(self, host=sources["ytsmovie"]) -> None:
        super().__init__()
        self.host = host
        self.available_categories["movie"] = "?s={query}"
        self.available_categories["tv"] = "?s={query}"

    def pre_search(self, query: str) -> list[TypeQuery]:
        search_result: list[_Element] = self.find_dom_xpath(
            url=self.__search_url__(query),
            xpath='//*[@id="main"]/div/div[2]/div/div[2]',
        )

        if len(search_result) == 0:
            return []

        data = []
        for c, i in enumerate(search_result[0]):
            try:
                # find a href
                _a = i[0]
                url = _a.attrib["href"]

                try:
                    title = _a.attrib.get("oldtitle") + " - " + _a[0].text + " #YTS"
                except Exception as e:
                    log.error(f"Error: {e}")
                    title = _a.attrib.get("oldtitle")

                data.append(TypeQuery(host=self.host, url=url, title=title))

            except IndexError:
                continue

        return data

    def describe(self, selected: TypeQuery) -> list[TypeTorrent]:
        super().describe(selected)
        dom = self.get_dom(selected.url)

        container: list[_Element] = dom.xpath('//*[@id="lnk list-downloads"]/div[2]')[0]
        title = selected.title

        data = [
            TypeTorrent(
                title=title,
                size_bytes="",
                url=i.attrib["href"],
                quality=i[2].text,
                is_magent=False,
            )
            for i in container
            if i.attrib.get("href")
        ]
        return data


class YtsTv(ModelTorrent):
    """
    ytstv.cc

    The site hands out a session cookie on `/` and then answers every other
    page with a small proof-of-work page (find `n` so that
    sha256(f"{token}.{n}") starts with "000", then set it as the
    `__Host-ytsv` cookie). `_get` does both steps like a browser would.

    Movies: search -> /watch-movie/?k=.. -> one magnet per quality.
    TV:     search -> /watch-tv/?k=..    -> torrent list -> /torrent/?k=.. -> magnet.
    """

    MAX_TV_TORRENTS = 15
    # the site sorts by relevance and most of the tail is stream-only titles with no
    # torrents, without a cap they would fill the top 15 and push out other sources
    MAX_RESULTS = 5

    # shared by all instances so the site cookies survive Streamlit reruns
    session = new_session()

    def __init__(self, host=sources["ytstv"]) -> None:
        super().__init__()
        self.host = host
        self.available_categories["movie"] = "search"
        self.available_categories["tv"] = "search"
        self.session.headers["User-Agent"] = self.headers["user-agent"]

    def _solve_challenge(self, html: str) -> str | None:
        token = re.search(r'var t="([^"]+)"', html)
        if token is None:
            return None
        for n in range(200_000):
            digest = hashlib.sha256(f"{token.group(1)}.{n}".encode()).hexdigest()
            if digest.startswith("000"):
                return f"{token.group(1)}.{n}"
        return None

    def _get(self, url: str, params: dict | None = None) -> niquests.Response:
        if (cached := cache.load(url, params)) is not None:
            return cached

        domain = urllib.parse.urlparse(self.host).hostname
        response = None
        for _ in range(4):
            if not self.session.cookies.get("__Host-ytn"):
                self.session.get(self.host + "/", timeout=20)

            response = self.session.get(
                url, params=params, headers={"Referer": self.host + "/"}, timeout=20
            )

            if "crypto.subtle" in response.text and "Loading&hellip;" in response.text:
                solution = self._solve_challenge(response.text)
                if solution is None:
                    break
                self.session.cookies.set(
                    "__Host-ytsv", solution, domain=domain, path="/", secure=True
                )
            elif response.status_code == 404 and "location.replace" in response.text:
                # no / invalid session cookie, the site bounces to "/"
                self.session.cookies.clear()
            else:
                response.raise_for_status()
                cache.save(url, params, response)
                return response

        raise RuntimeError(f"ytstv: could not get past the site check for {url}")

    def _soup(self, url: str, params: dict | None = None) -> BeautifulSoup:
        return BeautifulSoup(self._get(url, params).text, "html.parser")

    def pre_search(self, query: str) -> list[TypeQuery]:
        if self.available_categories.get(self.category) is None:
            raise Exception(f"Category not found: {self.category}")
        cat = "tv" if self.category == "tv" else "movies"

        soup = self._soup(
            f"{self.host}/search",
            params={"q": urllib.parse.unquote(query), "cat": cat},
        )

        data = []
        for card in soup.select('div[data-fp="res"] a.yc'):
            href, key, title = card.get("href"), card.get("data-yq"), card.get("title")
            if not (href and key and title):
                continue
            data.append(
                TypeQuery(
                    host=self.host,
                    url=f"{self.host}{href}{key}",
                    title=f"{title} #YTSTV",
                    img=(card.select_one("img") or {}).get("src", ""),
                )
            )
        return data[: self.MAX_RESULTS]

    def describe(self, selected: TypeQuery) -> list[TypeTorrent]:
        super().describe(selected)
        soup = self._soup(selected.url)

        if "/watch-tv/" in selected.url:
            return self._describe_tv(selected, soup)
        return self._describe_movie(selected, soup)

    def _describe_movie(
        self, selected: TypeQuery, soup: BeautifulSoup
    ) -> list[TypeTorrent]:
        data = []
        for row in soup.select('div.q[id^="q-"]'):
            magnet = row.select_one('a[href^="magnet:"]')
            if magnet is None:
                continue
            name = row.select_one(".qn")
            detail = row.select_one(".qt")
            size = row.select_one(".sp b")
            quality = " ".join(
                i.get_text(strip=True) for i in (name, detail) if i is not None
            )
            data.append(
                TypeTorrent(
                    title=selected.title,
                    url=magnet["href"],
                    size_bytes=size.get_text() if size else "",
                    quality=quality,
                    is_magent=True,
                )
            )
        return data

    def _describe_tv(
        self, selected: TypeQuery, soup: BeautifulSoup
    ) -> list[TypeTorrent]:
        rows = []
        for tr in soup.select("main tbody tr"):
            link = tr.select_one('td.name a[data-yq][href="/torrent/"]')
            if link is None:
                continue
            seeds = tr.select_one("td.s")
            rows.append(
                {
                    "title": link.get("title") or link.get_text(strip=True),
                    "url": f"{self.host}/torrent/{link['data-yq']}",
                    "size": (tr.select_one("td.r.nw") or tr).get_text(strip=True),
                    "seeds": seeds.get_text(strip=True) if seeds else "",
                }
            )

        rows.sort(
            key=lambda r: int(r["seeds"]) if r["seeds"].isdigit() else 0, reverse=True
        )
        rows = rows[: self.MAX_TV_TORRENTS]

        def fetch(row: dict) -> TypeTorrent | None:
            try:
                magnet = self._soup(row["url"]).select_one('a[href^="magnet:"]')
            except Exception as e:
                log.error(f"ytstv: {row['url']}: {e}")
                return None
            if magnet is None:
                return None
            return TypeTorrent(
                title=row["title"],
                url=magnet["href"],
                size_bytes=row["size"],
                quality=f"{row['title']} | {row['size']} | {row['seeds']} seeds",
                is_magent=True,
            )

        return [t for t in threads(fetch, rows, max_workers=5) if t is not None]


"""
Non - YTS sources
"""


class X1337(ModelTorrent):
    def __init__(self, host=sources["1337x"]) -> None:
        super().__init__()
        self.host = host
        self.available_categories["movie"] = "category-search/{query}/Movies/1/"
        self.available_categories["tv"] = "category-search/{query}/TV/1/"

    def pre_search(self, query: str) -> list[TypeQuery]:
        search_result: list[_Element] = self.find_dom_xpath(
            url=self.__search_url__(query),
            xpath="/html/body/main/div/div/div/div[2]/div[1]/table/tbody",
        )

        if len(search_result) == 0:
            log.error(f"IndexError: {query} | {search_result}")
            return []

        data = []
        for i in search_result[0]:
            title = i.xpath("td[1]/a[2]")[0].text

            url = urllib.parse.urljoin(
                self.host, i.xpath("td[1]/a[2]")[0].attrib["href"]
            )
            seeds = i.xpath("td[2]")[0].text
            peers = i.xpath("td[3]")[0].text
            size = i.xpath("td[5]")[0].text
            data.append(
                TypeQuery(self.host, url, title, size=size, seeds=seeds, peers=peers)
            )

        return data

    def describe(self, selected: TypeQuery) -> list[TypeTorrent]:
        dom = self.get_dom(selected.url)
        size = dom.xpath("/html/body/main/div/div/div/div[2]/div[1]/ul[2]/li[4]/span")[
            0
        ].text
        magnet_url = dom.xpath(
            "/html/body/main/div/div/div/div[2]/div[1]/ul[1]/li[1]/a"
        )[0].attrib["href"]

        return [
            TypeTorrent(
                title=selected.title,
                url=magnet_url,
                size_bytes=size,
                is_magent=True,
            )
        ]


class KickAss(ModelTorrent):
    def __init__(self, host=sources["kickass"]) -> None:
        super().__init__()
        self.host = host
        self.available_categories["movie"] = "usearch/{query}%20category:movies/"
        self.available_categories["tv"] = "usearch/{query}%20category:tv/"
        self.available_categories["book"] = "usearch/{query}%20category:books/"

    def pre_search(self, query: str) -> list[TypeQuery]:
        search_results = self.find_dom_xpath(
            url=self.__search_url__(query),
            xpath='//*[@id="torrent_latest_torrents"]',
        )

        if not len(search_results) > 0:
            log.error(f"IndexError: {query}")
            return []

        data = []
        for i in search_results:
            a = i.xpath("td[1]/div[2]/div/a")
            title = a[0].text
            url = a[0].attrib["href"]
            size = i.xpath("td[2]")[0].text
            seeds = i.xpath("td[4]")[0].text
            peers = i.xpath("td[5]")[0].text
            magnet_url = i.xpath("td[1]/div[1]/a[2]")[0].attrib["href"]
            obj = TypeQuery(
                host=self.host,
                url=url,
                title=title,
                size=size,
                seeds=seeds,
                peers=peers,
            )
            obj.magnet_url = magnet_url  # type: ignore

            data.append(obj)

        # d=sort_by_match(query, queries=data, obj_arg='title', ratio=0.3)
        # data might get grabage so only taking 5 outputs
        return data[:40]

    def describe(self, selected: TypeQuery) -> list[TypeTorrent]:
        super().describe(selected)

        magnet_url = selected.magnet_url  # type: ignore
        return [
            TypeTorrent(
                title=selected.title,
                url=magnet_url,
                size_bytes=selected.size,
                is_magent=True,
            )
        ]


class TDownloadInfo(ModelTorrent):
    def __init__(self, host=sources["torrentdownload"]) -> None:
        super().__init__()
        self.host = host
        self.available_categories["movie"] = "feed?q={query}"
        self.available_categories["tv"] = "feed?q={query}"

    def pre_search(self, query: str) -> list[TypeQuery]:
        # using RSS feed for query
        response = self.request(url=self.__search_url__(query))
        soup = BeautifulSoup(response.content, "lxml-xml")
        items = soup.find_all("item")
        data = []

        for item in items:
            title = item.find("title").text
            url = item.find("link").text
            description = item.find("description").text
            size = description.split("Seeds")[0].replace("Size:", "")
            seeds = description.split("Peers")[0].split("Seeds:")[1].replace(",", "")
            data.append(
                TypeQuery(host=self.host, url=url, title=title, size=size, seeds=seeds)
            )

        return data

    def describe(self, selected: TypeQuery) -> list[TypeTorrent]:
        webpage = self.request(selected.url)
        soup = BeautifulSoup(webpage.content, "html.parser")
        download_bocks = soup.find_all("a", attrs={"class": "tosa"})

        for i in download_bocks:
            d_link: str = i.attrs["href"].strip()
            if d_link.startswith("magnet:?"):
                return [
                    TypeTorrent(
                        title=selected.title,
                        url=d_link,
                        size_bytes=selected.size,
                        is_magent=True,
                    )
                ]
        return []


class PirateBay(ModelTorrent):
    def __init__(self, host=sources["piratebay"]) -> None:
        super().__init__()
        self.host = host
        self.available_categories["movie"] = "search/{query}"
        self.available_categories["tv"] = "search/{query}"
        self.available_categories["book"] = "search/{query}"

    def pre_search(self, query: str) -> list[TypeQuery]:
        search_results = self.find_dom_jspath(self.__search_url__(query), "tr")[1:]

        data = []
        for item in search_results:
            try:
                category = " - ".join(
                    [i.text.strip() for i in item.select("td.vertTh > center > a")]
                ).lower()
                _a = item.select_one("td div a")
                log.debug(f"Title: {_a.text}, category: {category}")
                title = _a.text
            except Exception as e:
                log.error(f"Error: {e}")
                continue
            url = _a.attrs["href"]
            magnet_url = item.select_one("td:nth-child(2) > a:nth-child(2)").attrs[
                "href"
            ]
            seeds = item.select_one("td:nth-child(3)").text
            peers = item.select_one("td:nth-child(4)").text

            _detail = item.select_one("td:nth-child(2) > font").text
            size = _detail.split("Size")[1].split(",")[0].replace("\xa0", " ")

            obj = TypeQuery(
                host=self.host,
                url=url,
                title=title,
                size=size,
                seeds=seeds,
                peers=peers,
            )
            obj.magnet_url = magnet_url  # type: ignore

            if (
                category in ["video - hd - movies", "video - movies"]
                and self.category == "movie"
            ):
                data.append(obj)
                # print(category, title)
            elif (
                category in ["video - hd - tv shows", "video - tv shows"]
                and self.category == "tv"
            ):
                # print(category, title)
                data.append(obj)
            elif (
                category in ["other - e-books", "audio - audio books"]
                and self.category == "book"
            ):
                # print(category, title)
                data.append(obj)
        return data

    def describe(self, selected: TypeQuery) -> list[TypeTorrent]:
        return [
            TypeTorrent(
                title=selected.title,
                url=selected.magnet_url,  # type: ignore
                size_bytes=selected.size,
                is_magent=True,
            )
        ]
