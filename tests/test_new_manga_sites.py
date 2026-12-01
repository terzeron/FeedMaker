import json
from unittest.mock import patch

import pytest
from bs4 import BeautifulSoup

from utils import search_manga_site as search
from utils.check_manga_site import get, get_location_recursively, get_url_pattern
from utils.update_manga_site import update_url_pattern, update_list_url_pattern, update_feed_config


@pytest.fixture
def site_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(search.Site, "work_dir_path", tmp_path)
    for name in ("marumaru", "comictt", "namee", "yatoon", "toonkor"):
        path = tmp_path / name
        path.mkdir()
        (path / "site_config.json").write_text(json.dumps({"url": f"https://{name}10.test/", "headers": {"X-Site": name}, "browser_fallback": ["camoufox"], "timeout": 12}))
    return tmp_path


@pytest.mark.parametrize(
    "name,fragment,expected",
    [
        ("marumaru", json.dumps({"items": [{"id": 664, "slug": "824295", "mediaType": "WEBTOON", "title": "천재 무림 트레이너"}]}), "/webtoon/824295"),
        ("comictt", '<div class="manga-card" onclick="location.href=\'/mview1.php?id=8508\'"><h3 class="manga-title"><span>UP</span>억만무림</h3></div>', "/mview1.php?id=8508"),
        ("namee", '<div class="list_item" data-href="./list.php?i=13942"><p class="item_title">천재 무림 트레이너</p></div>', "/list.php?i=13942"),
        ("yatoon", '<article class="webtoon-card"><a data-webtoon-id="13942"><h3>천재 무림 트레이너</h3></a></article>', "/?episode_list=13942"),
    ],
)
def test_search_returns_clickable_first_work(site_dir, name, fragment, expected):
    manager = search.SearchManager()
    with patch.object(search.Site, "get_data_from_site", return_value=fragment):
        result, error = manager.search_single_site(name, "무림")
    assert not error
    anchor = BeautifulSoup(result, "html.parser").select_one("a[href]")
    assert anchor is not None
    assert anchor["href"] == f"https://{name}10.test{expected}"
    assert "무림" in anchor.get_text()


def test_crawler_options_are_used_by_search_and_check(site_dir):
    site = search.Site("marumaru")
    with patch("utils.search_manga_site.Crawler") as crawler:
        crawler.return_value.run.return_value = ("ok", "", None)
        site.get_data_from_site()
        assert crawler.call_args.kwargs["headers"]["X-Site"] == "marumaru"
        assert crawler.call_args.kwargs["browser_fallback"] == ["camoufox"]
        assert crawler.call_args.kwargs["timeout"] == 12
    with patch("utils.check_manga_site.Crawler") as crawler:
        crawler.return_value.run.return_value = ("ok", "", None)
        get_location_recursively("https://marumaru10.test/", {"browser_fallback": ["camoufox"]})
        assert crawler.call_args.kwargs["browser_fallback"] == ["camoufox"]


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://marumaru113.com/webtoon/824295", "https://marumaru114.com/webtoon/824295"),
        ("https://comictt10.com/mview1.php?id=8508", "https://comictt114.com/mview1.php?id=8508"),
        ("https://namee136.asia/list.php?i=13942", "https://namee114.asia/list.php?i=13942"),
        ("https://yatoon281.asia/viewer/27596958", "https://yatoon114.asia/viewer/27596958"),
        ("https://012.toonkor.net/작품", "https://114.toonkor.net/작품"),
        ("https://example.com/viewer/281", "https://example.com/viewer/281"),
        ("https://comictt10.com/?next=https://cdn123.com/8508", "https://comictt114.com/?next=https://cdn123.com/8508"),
    ],
)
def test_domain_update_preserves_series_and_episode_ids(url, expected):
    assert update_url_pattern(url, 114) == expected
    assert update_list_url_pattern(url, 114) == expected


def test_numbered_subdomain_is_detected_and_padding_is_kept():
    pattern, pre, number, suffix, path = get_url_pattern("https://012.toonkor.net/작품")
    assert pattern and number == 12
    assert pre == "https://" and suffix == ".toonkor.net" and path == "/작품"
    assert update_url_pattern("https://012.toonkor.net/작품", 13) == "https://013.toonkor.net/작품"


def test_update_feed_updates_extraction_referer_and_keeps_guid_prefix(tmp_path):
    path = tmp_path / "conf.json"
    path.write_text(json.dumps({"configuration": {"collection": {"list_url_list": ["https://namee136.asia/list.php?i=13942"]}, "extraction": {"headers": {"Referer": "https://namee136.asia/"}}, "rss": {"url_prefix_for_guid": "https://namee136.asia", "link": "https://terzeron.com/namee_13942.xml"}}}))
    update_feed_config(path, 137, False)
    config = json.loads(path.read_text())["configuration"]
    assert config["extraction"]["headers"]["Referer"] == "https://namee137.asia/"
    # GUID는 url_prefix_for_guid로 만든다. 도메인이 바뀌어도 GUID가 유지되어야 한다.
    assert config["rss"]["url_prefix_for_guid"] == "https://namee136.asia"
    assert config["rss"]["link"] == "https://terzeron.com/namee_13942.xml"


def test_update_feed_detects_origin_from_list_url_after_guid_prefix_is_stale(tmp_path):
    path = tmp_path / "conf.json"
    path.write_text(json.dumps({"configuration": {"collection": {"list_url_list": ["https://namee137.asia/list.php?i=13942"]}, "extraction": {"headers": {"Referer": "https://namee137.asia/"}}, "rss": {"url_prefix_for_guid": "https://namee136.asia"}}}))
    update_feed_config(path, 138, False)
    config = json.loads(path.read_text())["configuration"]
    assert config["collection"]["list_url_list"] == ["https://namee138.asia/list.php?i=13942"]
    assert config["extraction"]["headers"]["Referer"] == "https://namee138.asia/"
    assert config["rss"]["url_prefix_for_guid"] == "https://namee136.asia"


def test_toonkor_search_uses_current_form_action(site_dir):
    site = search.ToonkorSite("toonkor")
    site.set_url_postfix_with_keyword("무림")
    assert site.url_postfix.startswith("/bbs/search.php?")
    assert "stx=%EB%AC%B4%EB%A6%BC" in site.url_postfix


def test_api_health_check_accepts_keyword_without_self_domain():
    url = "https://marumaru113.com/api/search?q=test"
    with patch("utils.check_manga_site.get_location_recursively", return_value=(url, '{"title":"마루마루"}')):
        assert get(url, {"keyword": "마루마루", "require_domain_in_response": False})[0]
        assert not get(url, {"keyword": "missing", "require_domain_in_response": False})[0]
