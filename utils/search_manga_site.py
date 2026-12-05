#!/usr/bin/env python

import sys
import json
import re
from html import escape as escape_html
import getopt
from threading import Thread
import logging.config
from typing import Any
from pathlib import Path
from urllib.parse import urlparse, quote, urljoin

from bs4 import BeautifulSoup, Comment
from bin.crawler import Crawler, Method
from bin.feed_maker_util import URL, HTMLExtractor, NotFoundConfigFileError, Env


logging.config.fileConfig(Path(__file__).parent.parent / "logging.conf")
LOGGER = logging.getLogger()


class SearchFetchError(Exception):
    """검색 응답을 받지 못했거나 검색 결과가 아닌 응답(차단 페이지 등)을 받은 경우.

    빈 검색 결과("결과 없음")와 사이트 장애를 구분하려고 둔다.
    """


class Site:
    site_name: str = ""
    work_dir_path: Path | None = None

    url_prefix: str = ""
    url_postfix: str = ""
    extraction_attrs: dict[str, str] = {}

    encoding: str = ""
    render_js: bool = False
    num_retries: int = 1
    method: Method = Method.GET
    headers: dict[str, str] = {}
    payload: dict[str, str | bytes] = {}

    @classmethod
    def set_work_dir(cls, work_dir: str) -> None:
        """작업 디렉토리를 설정합니다."""
        cls.work_dir_path = Path(work_dir)

    @classmethod
    def get_work_dir(cls) -> Path:
        """작업 디렉토리를 반환합니다. 설정되지 않은 경우 환경변수에서 가져옵니다."""
        if not cls.work_dir_path:
            cls.work_dir_path = Path(Env.get("FM_WORK_DIR"))
        return cls.work_dir_path

    def __init__(self, site_name: str) -> None:
        # LOGGER.debug("# Site(site_name='%s')", site_name)
        work_dir_path = self.get_work_dir()
        site_conf_file_path = work_dir_path / site_name / "site_config.json"
        if not site_conf_file_path.exists():
            raise NotFoundConfigFileError(f"can't find configuration file '{site_conf_file_path}'")

        self.site_name = site_name
        with site_conf_file_path.open("r", encoding="utf-8") as infile:
            config = json.load(infile)
            self.url_prefix = config.get("url")
            self.encoding = config.get("encoding", "utf-8")
            self.render_js = config.get("render_js", False)
            self.num_retries = config.get("num_retries", 1)
            self.headers = {"Referer": config.get("referer", "")}
            self.headers.update(config.get("headers", {}))
            self.crawler_options = {key: config[key] for key in ("timeout", "browser_fallback") if key in config}

    def set_url_prefix(self, url_prefix: str) -> None:
        LOGGER.debug(f"# set_url_prefix(url_prefix={url_prefix})")
        self.url_prefix = url_prefix

    def set_url_postfix(self, url_postfix: str) -> None:
        LOGGER.debug(f"# set_url_postfix(url_postfix={url_postfix})")
        self.url_postfix = url_postfix

    def set_url_postfix_with_keyword(self, keyword: str) -> None:
        self.set_url_postfix(keyword)  # 기본 구현

    def set_payload(self, keyword: str = "") -> None:
        LOGGER.debug(f"# set_payload(keyword={keyword})")

    def preprocess_search_result(self, search_result: str) -> str:
        return search_result

    def get_base_url(self) -> str:
        """사이트의 기본 URL을 생성합니다."""
        return URL.get_url_scheme(self.url_prefix) + "://" + URL.get_url_domain(self.url_prefix)

    def get_data_from_site(self, url: str = "") -> str | None:
        LOGGER.debug(f"# get_data_from_site(url={url})")
        if self.site_name:
            work_dir_path = self.get_work_dir()
            site_dir_path = work_dir_path / self.site_name
            crawler_options = {"timeout": 240, **self.crawler_options}
            crawler: Crawler = Crawler(dir_path=site_dir_path, render_js=self.render_js, method=self.method, headers=self.headers, encoding=self.encoding, num_retries=self.num_retries, **crawler_options)
            if not url:
                url = self.get_base_url() + self.url_postfix
                LOGGER.debug(f"url={url}")
            response, _, _ = crawler.run(url=url, data=self.payload)
            del crawler
            return response
        return None

    def extract_sub_content(self, content: str, attrs: dict[str, str]) -> str:
        LOGGER.debug(f"# extract_sub_content(attrs={attrs})")
        element_list: list[Any] = []
        soup = BeautifulSoup(content, "html.parser")
        if soup.div:
            for element in soup.div(string=lambda text: isinstance(text, Comment)):
                element.extract()

        result_list: list[str] = []

        for key in attrs.keys():
            if key in ("id", "class"):
                element_list = soup.find_all(attrs={key: attrs[key]})
            elif key == "path":
                if soup.body is not None:
                    path_list = HTMLExtractor.get_node_with_path(soup.body, attrs[key])
                    if path_list:
                        element_list = path_list
            else:
                element_list = [content]

            for element_obj in element_list:
                # HTML 조각 추출
                html_fragment = str(element_obj)

                # 주석 제거
                html_fragment = re.sub(r"<!--[^>]*-->", "", html_fragment)

                # href 속성의 상대 경로를 절대 경로로 변환
                def replace_href(match: re.Match[str]) -> str:
                    href_value = match.group(1)
                    LOGGER.debug(f"Processing href: '{href_value}', url_prefix: '{self.url_prefix}'")

                    # javascript:;인 경우 빈 문자열로 변경
                    if href_value == "javascript:;":
                        LOGGER.debug("javascript:; found, returning empty href")
                        return 'href=""'
                    elif href_value == "":
                        # 빈 href인 경우 사이트 기본 URL로 교체
                        base_url = self.get_base_url()
                        LOGGER.debug(f"Empty href found, replacing with base_url: {base_url}")
                        result = f'href="{base_url}"'
                        LOGGER.debug(f"Result: {result}")
                        return result
                    elif href_value.startswith("http"):
                        return f'href="{href_value}"'
                    else:
                        absolute_url = URL.concatenate_url(self.url_prefix, href_value)
                        return f'href="{absolute_url}"'

                # href 처리 전후 로그
                LOGGER.debug(f"Before href processing: {html_fragment[:200]}...")

                # 다양한 href 패턴 처리 (큰따옴표, 작은따옴표, 따옴표 없음)
                html_fragment = re.sub(r'href="([^"]*)"', replace_href, html_fragment)
                html_fragment = re.sub(r"href='([^']*)'", replace_href, html_fragment)
                html_fragment = re.sub(r'href=([^"\s>]+)', replace_href, html_fragment)

                LOGGER.debug(f"After href processing: {html_fragment[:200]}...")

                # href가 있는 a 태그에만 target="_blank" 속성 추가
                html_fragment = re.sub(r"<a\b([^>]*href=[^>]*)>", r'<a\1 target="_blank">', html_fragment)

                # img 태그 완전 제거
                html_fragment = re.sub(r"<img[^>]*/?>", "", html_fragment)

                # script, iframe, style 태그와 하위 요소들 완전 제거
                html_fragment = re.sub(r"<script[^>]*>.*?</script>", "", html_fragment, flags=re.DOTALL)
                html_fragment = re.sub(r"<iframe[^>]*>.*?</iframe>", "", html_fragment, flags=re.DOTALL)
                html_fragment = re.sub(r"<iframe[^>]*/>", "", html_fragment)
                html_fragment = re.sub(r"<style[^>]*>.*?</style>", "", html_fragment, flags=re.DOTALL)

                # SVG 태그와 하위 요소들 완전 제거, font 태그 unwrap
                try:
                    soup_fragment = BeautifulSoup(html_fragment, "html.parser")
                    for svg_element in soup_fragment.find_all("svg"):
                        svg_element.decompose()
                    for font_element in soup_fragment.find_all("font"):
                        font_element.unwrap()
                    html_fragment = str(soup_fragment)
                except Exception:
                    # SVG 제거 실패 시 정규표현식으로 대체 처리
                    html_fragment = re.sub(r"<svg[^>]*>.*?</svg>", "", html_fragment, flags=re.DOTALL)
                    html_fragment = re.sub(r"</?font[^>]*>", "", html_fragment)

                # BeautifulSoup을 사용하여 안전하게 속성 제거
                try:
                    soup_fragment = BeautifulSoup(html_fragment, "html.parser")
                    for tag in soup_fragment.find_all():
                        # 제거할 속성들 (href는 유지)
                        attrs_to_remove = ["class", "id", "alt", "style"]
                        for attr in attrs_to_remove:
                            if attr in tag.attrs:
                                del tag.attrs[attr]

                        # onclick 등 on으로 시작하는 속성들 제거
                        attrs_to_remove_on = [attr for attr in tag.attrs.keys() if attr.startswith("on")]
                        for attr in attrs_to_remove_on:
                            del tag.attrs[attr]

                        # data-로 시작하는 속성들 제거
                        attrs_to_remove_data = [attr for attr in tag.attrs.keys() if attr.startswith("data-")]
                        for attr in attrs_to_remove_data:
                            del tag.attrs[attr]

                    # <a title="...">의 전체 텍스트로 잘린 헤딩 복원
                    for a_tag in soup_fragment.find_all("a", title=True):
                        title_text = str(a_tag.get("title", "")).strip()
                        if not title_text:
                            continue
                        for heading in a_tag.find_all(["h1", "h2", "h3", "h4", "h5", "h6"]):
                            heading_text = heading.get_text(strip=True)
                            if heading_text and title_text.startswith(heading_text) and len(heading_text) < len(title_text):
                                heading.string = title_text

                    html_fragment = str(soup_fragment)

                    # BeautifulSoup 처리 후 상대 경로 href도 다시 처리
                    html_fragment = re.sub(r'href="([^"]*)"', replace_href, html_fragment)
                    html_fragment = re.sub(r"href='([^']*)'", replace_href, html_fragment)
                    html_fragment = re.sub(r'href=([^"\s>]+)', replace_href, html_fragment)
                except Exception:
                    # BeautifulSoup 처리 실패 시 기존 정규표현식 방식 사용
                    html_fragment = re.sub(r'\s+(class|id|alt|on\w+)=["\'][^"\']*["\']', "", html_fragment)
                    html_fragment = re.sub(r'\s+style=["\'][^"\']*["\']', "", html_fragment)
                    html_fragment = re.sub(r'\s+data-[a-zA-Z0-9_-]*=["\'][^"\']*["\']', "", html_fragment)

                # article과 div 태그에 border 스타일 강제 추가
                html_fragment = re.sub(r"<(article|div)([^>]*)>", r'<\1\2 style="border: 1px solid #ccc;">', html_fragment)

                # 빈 태그 정리 (속성이 모두 제거된 경우)
                html_fragment = re.sub(r"<(\w+)\s+>", r"<\1>", html_fragment)

                # 연속된 공백을 공백 1개로 교체
                html_fragment = re.sub(r"\s+", " ", html_fragment)

                # HTML beautify 적용
                try:
                    soup_fragment = BeautifulSoup(html_fragment, "html.parser")
                    html_fragment = soup_fragment.prettify()
                except Exception:
                    # beautify 실패 시 원본 유지
                    pass

                result_list.append(html_fragment)

        combined = "".join(result_list)

        # 실제 텍스트 콘텐츠가 없으면 빈 문자열 반환 (빈 구조 태그만 남은 경우 방지)
        if combined:
            text_only = BeautifulSoup(combined, "html.parser").get_text(strip=True)
            if not text_only:
                return ""

        return combined

    def extract_sub_content_from_site_like_agit(self, content: str, keyword: str) -> str:
        LOGGER.debug(f"# extract_sub_content_from_site_like_agit(keyword={keyword})")
        result_list: list[str] = []

        content = re.sub(r"^(<html><head>.*</head><body><pre[^>]*>)?var\s+\w+\s+=\s+", "", content)
        if re.search(r";(</pre></body></html>)?$", content):
            content = re.sub(r";(</pre></body></html>)?$", "", content)
        else:
            return ""

        data = json.loads(content)
        for item in data:
            if keyword in item["t"]:
                link = escape_html(URL.concatenate_url(self.url_prefix, item["x"] + ".html"))
                title = escape_html(item["t"])
                result_str = f'<div>\n<a href="{link}" target="_blank">{title}</a>\n</div>\n'
                result_list.append(result_str)
        return "".join(result_list)

    def search(self, keyword: str = "") -> str:
        LOGGER.debug(f"# search(keyword={keyword})")
        self.set_url_postfix_with_keyword(keyword)
        self.set_payload(keyword)
        html = self.get_data_from_site()
        if not html:
            raise SearchFetchError(f"no response from {self.get_base_url()}{self.url_postfix}")
        html = self.preprocess_search_result(html)
        return self.extract_sub_content(html, self.extraction_attrs)

    def search_in_site_like_agit(self, keyword: str) -> str:
        LOGGER.debug(f"# search_in_site_like_agit(keyword={keyword})")
        url0 = ""
        url1 = ""
        html = self.get_data_from_site()
        if not html:
            return ""
        m = re.search(r'src=[\'"](?P<url0>.*/data/webtoon/(\w+_)?webtoon_0(_\d+)?.js\?([v_]=[^\'"]+)?)[\'"]', html)
        if m:
            url0 = m.group("url0")
            if not url0.startswith("http"):
                if url0.startswith("//"):
                    url0 = "https:" + url0
                else:
                    url0 = URL.concatenate_url(self.url_prefix, url0)
        m = re.search(r'src=[\'"](?P<url1>.*/data/webtoon/(\w+_)?webtoon_1(_\d+)?.js\?([v_]=[^\'"]+)?)[\'"]', html)
        if m:
            url1 = m.group("url1")
            if not url1.startswith("http"):
                if url1.startswith("//"):
                    url1 = "https:" + url1
                else:
                    url1 = URL.concatenate_url(self.url_prefix, url1)
        LOGGER.debug(f"url0={url0}")
        LOGGER.debug(f"url1={url1}")

        result_list: list[str] = []
        for _ in range(self.num_retries):
            content0 = self.get_data_from_site(url0)
            if content0:
                result0 = self.extract_sub_content_from_site_like_agit(content0, keyword)
                result_list.append(result0)
                if result0:
                    break
            content1 = self.get_data_from_site(url1)
            if content1:
                result1 = self.extract_sub_content_from_site_like_agit(content1, keyword)
                result_list.append(result1)
                if result1:
                    break
        return "".join(result_list)


class WfwfSite(Site):
    def __init__(self, site_name: str) -> None:
        super().__init__(site_name)
        self.extraction_attrs = {"class": "t-card"}

    def set_url_postfix_with_keyword(self, keyword: str) -> None:
        encoded_cp949_keyword: str = quote(keyword.encode("cp949"))
        self.url_postfix = "/search.html?q=" + encoded_cp949_keyword


class SbxhSite(Site):
    def __init__(self, site_name: str) -> None:
        super().__init__(site_name)
        self.extraction_attrs = {"class": "search-results-grid"}

    def set_url_postfix_with_keyword(self, keyword: str) -> None:
        self.url_postfix = "/search?q=" + quote(keyword)


class WtwtSite(Site):
    def __init__(self, site_name: str) -> None:
        super().__init__(site_name)
        self.extraction_attrs = {"class": "webtoon-list"}
        self.method = Method.POST
        self.headers = {"Content-Type": "application/x-www-form-urlencoded"}

    def set_url_postfix_with_keyword(self, keyword: str) -> None:
        self.url_postfix = "/sh"

    def set_payload(self, keyword: str = "") -> None:
        cp949_keyword = keyword.encode("cp949")
        self.payload = {"search_txt_val": cp949_keyword}


class XtoonSite(Site):
    def __init__(self, site_name: str) -> None:
        super().__init__(site_name)
        self.extraction_attrs = {"class": "comic-link"}

    def set_url_postfix_with_keyword(self, keyword: str) -> None:
        encoded_keyword = quote(keyword)
        self.url_postfix = "/index.php/search?q=" + encoded_keyword

    def preprocess_search_result(self, search_result: str) -> str:
        # 광고 카드도 comic-link class를 쓰므로 /ads/ 링크를 제거한다
        soup = BeautifulSoup(search_result, "html.parser")
        for a_tag in soup.find_all("a", href=re.compile(r"/ads/")):
            a_tag.decompose()
        return str(soup)


class JoatoonSite(Site):
    def __init__(self, site_name: str) -> None:
        super().__init__(site_name)
        self.extraction_attrs = {"class": "grid"}

    def set_url_postfix_with_keyword(self, keyword: str) -> None:
        encoded_keyword = quote(keyword)
        self.url_postfix = "/toon/search?k=" + encoded_keyword


class FunbeSite(Site):
    def __init__(self, site_name: str) -> None:
        super().__init__(site_name)
        self.extraction_attrs = {"class": "list-container"}

    def set_url_postfix_with_keyword(self, keyword: str) -> None:
        encoded_keyword = quote(keyword)
        self.url_postfix = "/bbs/search.php?stx=" + encoded_keyword


class ToonkorSite(Site):
    def __init__(self, site_name: str) -> None:
        super().__init__(site_name)
        self.extraction_attrs = {"class": "section-item-title"}

    def set_url_postfix_with_keyword(self, keyword: str) -> None:
        encoded_keyword = quote(keyword)
        self.url_postfix = "/bbs/search.php?sfl=wr_subject%7C%7Cwr_content&stx=" + encoded_keyword


def _search_links(base_url: str, links: list[tuple[str, str]]) -> str:
    return "".join(f'<div><a href="{escape_html(urljoin(base_url + "/", path), quote=True)}">{escape_html(title)}</a></div>' for path, title in links)


class MarumaruSite(Site):
    def __init__(self, site_name: str) -> None:
        super().__init__(site_name)
        self.extraction_attrs = {"bypass": "true"}
        self.headers.update({"Accept": "application/json", "X-Site": "marumaru"})

    def set_url_postfix_with_keyword(self, keyword: str) -> None:
        self.url_postfix = "/api/search?q=" + quote(keyword) + "&page=0&sort=LATEST"

    def preprocess_search_result(self, search_result: str) -> str:
        pre = BeautifulSoup(search_result, "html.parser").find("pre")
        data = json.loads(pre.get_text() if pre else search_result)
        if not isinstance(data, dict) or not isinstance(data.get("items"), list):
            raise SearchFetchError("unexpected marumaru search response")
        links = [(f"/{item['mediaType'].lower()}/{item.get('slug') or item['id']}", item["title"]) for item in data["items"] if item.get("mediaType") in ("WEBTOON", "MANHWA", "NOVEL")]
        return _search_links(self.get_base_url(), links)


class ComicttSite(Site):
    def __init__(self, site_name: str) -> None:
        super().__init__(site_name)
        self.extraction_attrs = {"bypass": "true"}

    def set_url_postfix_with_keyword(self, keyword: str) -> None:
        self.url_postfix = "/search.php?keyword=" + quote(keyword)

    def preprocess_search_result(self, search_result: str) -> str:
        soup = BeautifulSoup(search_result, "html.parser")
        links = []
        for card in soup.select(".manga-card[onclick]"):
            match = re.search(r"['\"](/mview1\.php\?id=\d+)['\"]", str(card["onclick"]))
            title = card.select_one(".manga-title")
            if match and title:
                for badge in title.select("span"):
                    badge.decompose()
                links.append((match.group(1), title.get_text(" ", strip=True)))
        return _search_links(self.get_base_url(), links)


class NameeSite(Site):
    def __init__(self, site_name: str) -> None:
        super().__init__(site_name)
        self.extraction_attrs = {"bypass": "true"}

    def set_url_postfix_with_keyword(self, keyword: str) -> None:
        self.url_postfix = "/?search=" + quote(keyword)

    def preprocess_search_result(self, search_result: str) -> str:
        soup = BeautifulSoup(search_result, "html.parser")
        links = []
        for card in soup.select(".list_item[data-href]"):
            path = str(card["data-href"])
            title = card.select_one(".item_title")
            if title and re.fullmatch(r"\./list\.php\?i=\d+", path):
                links.append((path, title.get_text(" ", strip=True)))
        return _search_links(self.get_base_url(), links)


class YatoonSite(Site):
    def __init__(self, site_name: str) -> None:
        super().__init__(site_name)
        self.extraction_attrs = {"bypass": "true"}
        self.headers["X-Requested-With"] = "XMLHttpRequest"

    def set_url_postfix_with_keyword(self, keyword: str) -> None:
        self.url_postfix = "/ajax/webtoon-list.php?keyword=" + quote(keyword) + "&sort=latest"

    def preprocess_search_result(self, search_result: str) -> str:
        soup = BeautifulSoup(search_result, "html.parser")
        links = []
        for card in soup.select(".webtoon-card [data-webtoon-id]"):
            work_id = str(card["data-webtoon-id"])
            title = card.select_one("h3")
            if title and work_id.isdecimal():
                links.append(("/?episode_list=" + work_id, title.get_text(" ", strip=True)))
        return _search_links(self.get_base_url(), links)


class EleventoonSite(Site):
    def __init__(self, site_name: str) -> None:
        super().__init__(site_name)
        self.extraction_attrs = {"id": "library-recents-list"}

    def set_url_postfix_with_keyword(self, keyword: str) -> None:
        encoded_keyword = quote(keyword)
        self.url_postfix = "/bbs/search_stx.php?stx=" + encoded_keyword


class BlacktoonSite(Site):
    """검색 결과를 JS가 데이터 파일(webtoon_0.js, webtoon_1.js)에서 그리는 사이트.

    메인 페이지에서 데이터 파일 경로를 찾아 직접 받고, 제목으로 거른다.
    데이터 파일 서버는 Referer가 없으면 403을 주므로 site_config.json에 referer가 필요하다.
    """

    def __init__(self, site_name: str = "") -> None:
        super().__init__(site_name)
        # 메인 페이지와 데이터 파일 모두 정적 응답이라 JS 렌더링이 필요 없다
        self.render_js = False

    def search(self, keyword: str = "") -> str:
        LOGGER.debug(f"# search(keyword={keyword})")
        main_url = self.get_base_url() + "/"
        main_html = self.get_data_from_site(main_url)
        if not main_html:
            raise SearchFetchError(f"no response from {main_url}")

        m = re.search(r'inc_url2\s*=\s*["\']([^"\']+)["\']', main_html)
        data_paths = sorted(set(re.findall(r"inc_url2\s*\+\s*'(/webtoon_[01]\.js[^']*)'", main_html)))
        if not m or not data_paths:
            raise SearchFetchError(f"can't find data file paths in {main_url}")

        result_list: list[str] = []
        for data_path in data_paths:
            data_url = m.group(1) + data_path
            content = self.get_data_from_site(data_url)
            if not content:
                raise SearchFetchError(f"no response from {data_url}")
            result_list.append(self.extract_sub_content_from_site_like_agit(content, keyword))
        return "".join(result_list)


class TorrentJokSite(Site):
    def __init__(self, site_name: str) -> None:
        super().__init__(site_name)
        self.extraction_attrs = {"class": "media-heading"}

    def set_url_postfix_with_keyword(self, keyword: str) -> None:
        encoded_keyword = quote(keyword)
        self.url_postfix = "/bbs/search.php?stx=" + encoded_keyword


class TorrentQqSite(Site):
    def __init__(self, site_name: str) -> None:
        super().__init__(site_name)
        self.extraction_attrs = {"class": "wr-subject"}

    def set_url_postfix_with_keyword(self, keyword: str) -> None:
        encoded_keyword = quote(keyword)
        self.url_postfix = "/search?q=" + encoded_keyword


class TorrentRjSite(Site):
    def __init__(self, site_name: str) -> None:
        super().__init__(site_name)
        self.extraction_attrs = {"class": "flex-grow truncate"}

    def set_url_postfix_with_keyword(self, keyword: str) -> None:
        encoded_keyword = quote(keyword)
        self.url_postfix = "/search/index?keywords=" + encoded_keyword


class TorrentZotaSite(Site):
    def __init__(self, site_name: str) -> None:
        super().__init__(site_name)
        self.extraction_attrs = {"class": "flex-grow"}

    def set_url_postfix_with_keyword(self, keyword: str) -> None:
        encoded_keyword = quote(keyword)
        self.url_postfix = "/search/index?keywords=" + encoded_keyword


class TorrentTopSite(Site):
    def __init__(self, site_name: str) -> None:
        super().__init__(site_name)
        self.extraction_attrs = {"class": "flex-grow"}

    def set_url_postfix_with_keyword(self, keyword: str) -> None:
        encoded_keyword = quote(keyword)
        self.url_postfix = "/search/index?keywords=" + encoded_keyword


class TorrentSeeSite(Site):
    def __init__(self, site_name: str) -> None:
        super().__init__(site_name)
        self.extraction_attrs = {"class": "tit"}

    def set_url_postfix_with_keyword(self, keyword: str) -> None:
        encoded_keyword = quote(keyword)
        self.url_postfix = "/search/index?category=0&keywords=" + encoded_keyword


class TorrentTipSite(Site):
    def __init__(self, site_name: str) -> None:
        super().__init__(site_name)
        self.extraction_attrs = {"class": "page-list"}

    def set_url_postfix_with_keyword(self, keyword: str) -> None:
        encoded_keyword = quote(keyword)
        self.url_postfix = "/search?q=" + encoded_keyword


class GrtoonSite(Site):
    """검색 결과를 JS가 카탈로그 JSON(webtoon-ongoing.json, webtoon-completed.json)에서 그리는 사이트.

    작품 id(public_id)와 URL 체계(/webtoon/{id}.html)는 블랙툰과 같다. 두 파일을 직접 받아 제목으로 거른다.
    """

    CATALOG_PATHS = ("/catalog-data/webtoon-ongoing.json", "/catalog-data/webtoon-completed.json")

    def __init__(self, site_name: str = "") -> None:
        super().__init__(site_name)
        # 카탈로그 파일은 정적 JSON이라 JS 렌더링이 필요 없다
        self.render_js = False

    def search(self, keyword: str = "") -> str:
        LOGGER.debug(f"# search(keyword={keyword})")
        result_list: list[str] = []
        seen_ids: set[str] = set()
        for path in self.CATALOG_PATHS:
            url = self.get_base_url() + path
            content = self.get_data_from_site(url)
            if not content:
                raise SearchFetchError(f"no response from {url}")
            # headless 브라우저 응답은 JSON을 <pre>로 감싼다
            if content.lstrip().startswith("<"):
                pre = BeautifulSoup(content, "html.parser").find("pre")
                if not pre:
                    raise SearchFetchError(f"unexpected response without JSON from {url}")
                content = pre.get_text()
            try:
                data = json.loads(content)
            except ValueError as e:
                raise SearchFetchError(f"invalid catalog JSON from {url}") from e
            if not isinstance(data, list):
                raise SearchFetchError(f"unexpected catalog format from {url}")
            # 연재·완결 목록에 같은 작품이 함께 있을 수 있다
            for item in data:
                public_id = str(item.get("public_id", ""))
                title = str(item.get("title", ""))
                if not public_id or public_id in seen_ids or keyword not in title:
                    continue
                seen_ids.add(public_id)
                link = escape_html(URL.concatenate_url(self.url_prefix, public_id + ".html"))
                result_list.append(f'<div>\n<a href="{link}" target="_blank">{escape_html(title)}</a>\n</div>\n')
        return "".join(result_list)


class MzgtoonSite(Site):
    def __init__(self, site_name: str = "") -> None:
        super().__init__(site_name)
        # url_prefix에서 scheme+netloc만 추출
        parsed = urlparse(self.url_prefix)
        prefix = f"{parsed.scheme}://{parsed.netloc}"
        self.set_url_prefix(prefix)
        self.extraction_attrs = {"bypass": "true"}

    def set_url_postfix_with_keyword(self, keyword: str = "") -> None:
        encoded_keyword = quote(keyword)
        # 실제 API 엔드포인트 사용
        self.url_postfix = f"/api/search?q={encoded_keyword}"

    def preprocess_search_result(self, search_result: str) -> str:
        # extract from pre tag and convert it into json
        soup = BeautifulSoup(search_result, "html.parser")
        pre_tag = soup.find("pre")
        if pre_tag:
            json_str = pre_tag.text
            data = json.loads(json_str)

            # convert json to html
            result_list: list[str] = []
            if "toonData" in data:
                toon_data = data["toonData"]
                for item in toon_data:
                    title = item["toon_title"]
                    link = f"/webtoon/{item['toon_id']}"
                    result_str = f'<div>\n<span>{title}</span>\t<span><a href="{link}">{link}</a></span>\n</div>\n'
                    result_list.append(result_str)

            return "".join(result_list)

        raise SearchFetchError("unexpected response without JSON <pre> (bot challenge page?)")


class SearchManager:
    SITE_CLASSES: list[tuple[type, str]] = [
        (EleventoonSite, "11toon"),
        (FunbeSite, "funbe"),
        (JoatoonSite, "joatoon"),
        (ToonkorSite, "toonkor"),
        (MarumaruSite, "marumaru"),
        (ComicttSite, "comictt"),
        (NameeSite, "namee"),
        (YatoonSite, "yatoon"),
        (TorrentQqSite, "torrentqq"),
        (TorrentRjSite, "torrentrj"),
        (TorrentZotaSite, "torrentzota"),
        (TorrentTopSite, "torrenttop"),
        (TorrentSeeSite, "torrentsee"),
        (TorrentTipSite, "torrenttip"),
        (XtoonSite, "xtoon"),
        (BlacktoonSite, "blacktoon"),
        (GrtoonSite, "grtoon"),
        (TorrentJokSite, "torrentjok"),
        (WfwfSite, "wfwf"),
        (SbxhSite, "sbxh"),
        (WtwtSite, "wtwt"),
        (MzgtoonSite, "mzgtoon"),
    ]

    result_by_site: dict[Site, str] = {}
    error_by_site: dict[str, str] = {}

    def __init__(self) -> None:
        self.result_by_site = {}
        self.error_by_site = {}

    @classmethod
    def get_available_site_names(cls, do_include_torrent_sites: bool = False) -> list[str]:
        available: list[str] = []
        for site_class, site_name in cls.SITE_CLASSES:
            if not do_include_torrent_sites and site_name.startswith("torrent"):
                continue
            try:
                site_class(site_name)
                available.append(site_name)
            except (OSError, IOError, TypeError, ValueError, RuntimeError, NotFoundConfigFileError):
                continue
        return available

    def search_single_site(self, site_name: str, keyword: str) -> tuple[str, str]:
        """단일 사이트 검색. (result, error) 튜플 반환."""
        for site_class, name in self.SITE_CLASSES:
            if name == site_name:
                try:
                    site = site_class(name)
                    return site.search(keyword), ""
                except Exception as e:
                    LOGGER.warning(f"Failed to search site {site_name}: {type(e).__name__}: {e}")
                    return "", f"{type(e).__name__}: {e}"
        return "", f"unknown site: {site_name}"

    def worker(self, site: Site, keyword: str) -> None:
        # LOGGER.debug("# worker(site='%s', keyword='%s')", site, keyword)
        try:
            search_result = site.search(keyword)
            self.result_by_site[site] = search_result
        except Exception as e:
            LOGGER.warning(f"Failed to search site {site.site_name}: {type(e).__name__}: {e}")
            self.result_by_site[site] = ""
            self.error_by_site[site.site_name] = f"{type(e).__name__}: {e}"

    def _create_site_list(self) -> list[Site]:
        site_list: list[Site] = []
        for site_class, site_name_param in self.SITE_CLASSES:
            try:
                site = site_class(site_name_param)
                site_list.append(site)
            except (OSError, IOError, TypeError, ValueError, RuntimeError, NotFoundConfigFileError) as e:
                LOGGER.warning(f"Failed to create site {site_name_param}: {e}, skipping")
                continue
        return site_list

    def search_sites(self, site_name: str, keyword: str, do_include_torrent_sites: bool = False) -> str:
        LOGGER.debug("# search(site_name='%s', keyword='%s', do_include_torrent_sites=%r)", site_name, keyword, do_include_torrent_sites)

        site_list = self._create_site_list()

        result_list: list[str] = []
        if not site_name:
            # multi-sites
            thread_list: list[Thread] = []
            for site in site_list:
                if not do_include_torrent_sites:
                    if site.site_name.startswith("torrent"):
                        continue
                t = Thread(target=self.worker, kwargs={"site": site, "keyword": keyword})
                thread_list.append(t)
                t.start()

            for t in thread_list:
                t.join()

            for _, result in self.result_by_site.items():
                result_list.append(result)
        else:
            # single site
            for site in site_list:
                if site_name == site.site_name:
                    self.worker(site, keyword)
                    result_list.append(self.result_by_site[site])

        return "".join(result_list)


def main() -> int:
    site_name: str = ""
    do_include_torrent_sites = False
    optlist, args = getopt.getopt(sys.argv[1:], "f:s:t")
    for o, a in optlist:
        if o == "-s":
            site_name = a
        if o == "-t":
            do_include_torrent_sites = True

    keyword = args[0]

    search_manager = SearchManager()
    result = search_manager.search_sites(site_name, keyword, do_include_torrent_sites)
    print(result)

    for failed_site_name, error in search_manager.error_by_site.items():
        print(f"{failed_site_name}: {error}", file=sys.stderr)
    return 1 if search_manager.error_by_site else 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
