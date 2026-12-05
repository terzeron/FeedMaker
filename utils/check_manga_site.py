#!/usr/bin/env python


import sys
import re
import json
import logging.config
from pathlib import Path
from typing import Any
from bin.crawler import Crawler, Method
from bin.feed_maker_util import URL, NotFoundConfigFileError, NotFoundConfigItemError, redact_headers


logging.config.fileConfig(Path(__file__).parent.parent / "logging.conf")
LOGGER = logging.getLogger()


def read_config(site_conf_file_path: Path) -> dict[str, Any]:
    LOGGER.debug("# read_config(site_conf_file_path='%s')", site_conf_file_path)
    with site_conf_file_path.open("r", encoding="utf-8") as f:
        config: dict[str, Any] = json.load(f)
        if config:
            if "url" not in config:
                print("no url in site config")
                raise NotFoundConfigItemError("can't get configuration item 'url'")
            if "keyword" not in config:
                print("no keyword in site config")
                raise NotFoundConfigItemError("can't get configuration item 'keyword'")
            return config

    raise NotFoundConfigFileError(f"can't find configuration file '{site_conf_file_path}'")


def clean_url(url: str, scheme: str = "https", path: str = "") -> str:
    if re.search(r"^//", url):
        new_url = re.sub(r"^//", scheme + "://", url) + path
        return new_url
    return url


def get_location_recursively(url: str, config: dict[str, Any]) -> tuple[str, str]:
    LOGGER.debug("# get_location_recursively(url=%s)", url)
    crawler = Crawler(
        dir_path=Path.cwd(),
        method=Method.GET,
        num_retries=config.get("num_retries", 1),
        render_js=config.get("render_js", False),
        encoding=config.get("encoding", "utf-8"),
        headers=config.get("headers", None),
        timeout=config.get("timeout", 60),
        simulate_scrolling=config.get("simulate_scrolling", False),
        browser_fallback=config.get("browser_fallback"),
    )
    try:
        response, error, response_headers = crawler.run(url, allow_redirects=False)
        if not response:
            LOGGER.error(error)

        response_size = len(response)
        new_url = ""
        LOGGER.debug("response_size=%d, new_url='%s'", response_size, new_url)
        if response_headers:
            LOGGER.debug("response_headers=%r", redact_headers(response_headers))
            if "Location" in response_headers:
                new_url = response_headers["Location"]
            elif "location" in response_headers:
                new_url = response_headers["location"]
            if new_url:
                print(f"new_url '{new_url}' from location header")

        del crawler

        if not new_url and response_size > 0:
            # JS 리다이렉트 감지: HeadlessBrowser가 주입한 og:url 메타 태그에서 최종 URL 추출
            m = re.search(r'<meta[^>]+property="og:url"[^>]+content="([^"]+)"', response)
            if not m:
                m = re.search(r'<meta[^>]+content="([^"]+)"[^>]+property="og:url"', response)
            if m:
                final_url = m.group(1)
                if URL.get_url_domain(final_url) != URL.get_url_domain(url):
                    print(f"new_url '{final_url}' from og:url meta tag (JS redirect)")
                    return final_url, response
            return url, response

        if new_url and response_size == 0:
            new_url = clean_url(new_url, URL.get_url_scheme(url), URL.get_url_path(url))
            new_url, response = get_location_recursively(new_url, config)

        return new_url, response
    except Crawler.ReadTimeoutException as e:
        LOGGER.error(e)
        return "", ""


def get(url: str, config: dict[str, Any]) -> tuple[bool, str, str]:
    LOGGER.debug("# get(url=%s)", url)
    print("getting start")
    new_url, response = get_location_recursively(url, config)
    LOGGER.debug("new_url='%s', len(response)=%d", new_url, len(response))
    if not response:
        print("no response")
        return False, "", new_url

    keyword = config.get("keyword", "")
    if keyword not in response:
        print("no keyword")
        return False, response, ""

    if config.get("require_domain_in_response", True) and URL.get_url_domain(url) not in response:
        print(f"old url '{url}' not found")
        return False, response, new_url

    print("getting end")
    return True, response, new_url


def get_new_url(*, url: str, response: str, new_pattern: str, pre: str, num: int, domain_postfix: str, post: str) -> tuple[str, int]:
    LOGGER.debug(f"# get_new_url(url='{url}', new_pattern='{new_pattern}', pre='{pre}', num={num}, domain_postfix='{domain_postfix}', post='{post}')")
    # try to find similar url
    url_count_map: dict[str, int] = {}
    new_number = num

    matches = re.findall(new_pattern, str(response))
    for match in matches:
        # Skip empty matches
        if not match:
            continue
        if int(match) > num:
            new_url = pre + match + domain_postfix + post
            LOGGER.debug(f"new_url={new_url}")
            if new_url in url_count_map:
                url_count_map[new_url] += 1
            else:
                url_count_map[new_url] = 1

    if len(url_count_map) == 0:
        print("can't find new url")
        new_url = ""
        new_number = 0
    else:
        sorted_list = sorted(url_count_map.items(), key=lambda item: item[1], reverse=True)
        LOGGER.debug(sorted_list)
        new_url = sorted_list[0][0]
        m = re.search(new_pattern, new_url)
        if m:
            new_number = int(m.group(1))
    LOGGER.debug(f"new_url={new_url}, new_number={new_number}")
    return new_url, new_number


def get_url_pattern(url: str) -> tuple[str, str, int, str, str]:
    LOGGER.debug(f"# get_url_pattern(url={url})")
    new_pattern: str = ""
    pre: str = ""
    num: int = 0
    domain_postfix: str = ""
    post: str = ""
    m1 = re.search(r"(?P<pre>(?:https?:)?//[\w.\-]*?)(?P<num>\d+)(?P<domain_postfix>[^\d/:?#]*(?::\d+)?)(?P<post>[/?#].*|$)", url)
    if m1:
        pre = m1.group("pre")
        num = int(m1.group("num"))
        domain_postfix = m1.group("domain_postfix")
        post = m1.group("post")
        new_pattern = re.escape(pre) + r"(\d+)" + re.escape(domain_postfix) + r"(?:" + re.escape(post) + r")?"
        LOGGER.debug(f"type 1 pattern: {pre}, {domain_postfix}, {post}, {new_pattern}")
    return new_pattern, pre, num, domain_postfix, post


def print_new_url(url: str, new_url: str, new_number: int) -> None:
    if url == new_url:
        print("same url")
    else:
        print(f"no service from {url}")
        print(f"You can use a new url {new_url} from now on")
        print(f"New number: {new_number}")


# pre는 비어도 된다: grtoon은 번호가 도메인 맨 앞에 온다(006.grtoon.com).
DOMAIN_NUMBER_PATTERN = r"^(?P<pre>(?:.*\D)?)(?P<num>\d+)(?P<post>\..+)$"


def find_stale_feed_list(site_url: str, group_dir_path: Path) -> list[tuple[str, str]]:
    """site_config.json과 번호만 다른 도메인을 list_url_list에 쓰는 피드를 찾는다.

    site_config.json만 갱신되고 conf.json이 옛 도메인에 남으면 사이트 검사는 성공하지만 수집은 실패한다.
    """
    m = re.search(DOMAIN_NUMBER_PATTERN, URL.get_url_domain(site_url))
    if not m:
        return []
    pre, num, post = m.group("pre"), int(m.group("num")), m.group("post")
    stale_feed_list: list[tuple[str, str]] = []
    for conf_file_path in sorted(group_dir_path.glob("*/conf.json")):
        try:
            data = json.loads(conf_file_path.read_text(encoding="utf-8"))
            list_url_list = data["configuration"]["collection"]["list_url_list"]
        except (OSError, ValueError, KeyError, TypeError):
            LOGGER.warning("can't read list_url_list from '%s'", conf_file_path)
            continue
        for list_url in list_url_list:
            m2 = re.search(DOMAIN_NUMBER_PATTERN, URL.get_url_domain(list_url))
            if m2 and m2.group("pre") == pre and m2.group("post") == post and int(m2.group("num")) != num:
                stale_feed_list.append((conf_file_path.parent.name, list_url))
    return stale_feed_list


def get_domain_hint_from_cookies(url: str) -> str:
    """쿠키 파일에서 현재 URL보다 높은 번호의 도메인을 탐색한다."""
    cookie_file = Path.cwd() / "cookies.headlessbrowser.json"
    if not cookie_file.exists():
        return ""
    try:
        cookies = json.loads(cookie_file.read_text())
    except (json.JSONDecodeError, OSError):
        return ""
    current_domain = URL.get_url_domain(url)
    m = re.search(DOMAIN_NUMBER_PATTERN, current_domain)
    if not m:
        return ""
    pre, num, post = m.group("pre"), int(m.group("num")), m.group("post")
    best_num = num
    best_domain = ""
    for cookie in cookies:
        domain = cookie.get("domain", "").lstrip(".")
        m2 = re.search(DOMAIN_NUMBER_PATTERN, domain)
        if m2 and m2.group("pre") == pre and m2.group("post") == post:
            cookie_num = int(m2.group("num"))
            if cookie_num > best_num:
                best_num = cookie_num
                best_domain = domain
    return best_domain


def main() -> int:
    LOGGER.debug("# main()")

    site_conf_file_path = Path.cwd() / "site_config.json"
    if not site_conf_file_path.is_file():
        print("can't find site config file")
        return -1

    config = read_config(site_conf_file_path)
    url = config.get("url", "")
    print(f"url: {url}")

    new_pattern, pre, num, domain_postfix, post = get_url_pattern(url)
    LOGGER.debug(f"new_pattern='{new_pattern}', pre='{pre}', num={num}, domain_postfix='{domain_postfix}', post='{post}'")

    success, response, new_url = get(url, config)
    LOGGER.debug("success=%r, len(response)=%d, new_url='%s'", success, len(response), new_url)
    if not success:
        if new_url:
            _, _, num, _, _ = get_url_pattern(new_url)
            LOGGER.debug(f"num={num}")
            print_new_url(url, new_url, num)
        else:
            new_url, new_number = get_new_url(url=url, response=response, new_pattern=new_pattern, pre=pre, num=num, domain_postfix=domain_postfix, post=post)
            LOGGER.debug(f"new_url={new_url}, new_number={new_number}")
            if new_url:
                print_new_url(url, new_url, new_number)
            else:
                new_domain = get_domain_hint_from_cookies(url)
                if new_domain:
                    new_url = url.replace(URL.get_url_domain(url), new_domain)
                    _, _, new_number, _, _ = get_url_pattern(new_url)
                    print_new_url(url, new_url, new_number)
                else:
                    print("can't get new url from old url")

        return -1

    stale_feed_list = find_stale_feed_list(url, Path.cwd())
    if stale_feed_list:
        print(f"{len(stale_feed_list)} feed(s) still use old domain; run 'update_manga_site.py {num}'")
        for feed_name, list_url in stale_feed_list:
            print(f"- {feed_name}: {list_url}")
        return -1

    print("Ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
