#!/usr/bin/env python


import sys
import re
import json
import getopt
import subprocess
import logging.config
from pprint import pprint
from typing import Any
from pathlib import Path
from urllib.parse import urlsplit
from bin.feed_maker_util import Process, Config, NotFoundConfigFileError, InvalidConfigFileError, NotFoundConfigItemError


logging.config.fileConfig(Path(__file__).parent.parent / "logging.conf")
LOGGER = logging.getLogger()

# Constants
SITE_CONFIG_FILE = "site_config.json"
URL_PATTERN = r"^(?P<pre>https?://[\w.\-]*?)(?P<variant_postfix>\d+)(?P<post>[^\d/:?#]*(?::\d+)?)(?=[/?#]|$)"


def print_usage() -> None:
    """Print usage information."""
    print("Usage:\t%s [ -t ] <site number>")
    print("\t\t\t-t: run for test (without updating)")


def load_site_config(site_config_path: Path) -> dict[str, Any]:
    """Load and validate site configuration file."""
    if not site_config_path.is_file():
        raise NotFoundConfigFileError(f"can't find configuration file '{site_config_path}'")

    with site_config_path.open("r", encoding="utf-8") as f:
        site_config: dict[str, Any] = json.load(f)
        if not site_config:
            raise InvalidConfigFileError(f"can't get configuration from '{site_config_path}' with invalid format")
        return site_config


def validate_site_config(site_config: dict[str, Any]) -> tuple[str, str]:
    """Validate site configuration and return url and referer."""
    url = site_config.get("url", "")
    if not url:
        raise NotFoundConfigItemError("can't get configuration item 'url'")

    referer = site_config.get("referer", "")
    # Note: referer can be empty, only url is required

    return url, referer


def update_url_pattern(url: str, new_number: int) -> str:
    """Update URL pattern with new number."""

    def replace(match: re.Match[str]) -> str:
        old_number = match.group("variant_postfix")
        number = str(new_number).zfill(len(old_number)) if old_number.startswith("0") else str(new_number)
        return match.group("pre") + number + match.group("post")

    return re.sub(URL_PATTERN, replace, url)


def update_list_url_pattern(list_url: str, new_number: int) -> str:
    """Update list URL pattern with new number."""
    return update_url_pattern(list_url, new_number)


def save_site_config(site_config: dict[str, Any], site_config_path: Path, test_run: bool) -> None:
    """Save site configuration to file."""
    if test_run:
        print(site_config.get("url", ""))
        print(site_config.get("referer", ""))
        pprint(site_config)
    else:
        temp_site_conf_file_path = site_config_path.with_suffix(site_config_path.suffix + ".temp")
        with temp_site_conf_file_path.open("w", encoding="utf-8") as outfile:
            json.dump(site_config, outfile, indent=2, ensure_ascii=False)
            temp_site_conf_file_path.rename(site_config_path)


def run_git(args: list[str]) -> tuple[bool, str]:
    """git을 직접 실행해 (성공 여부, stderr)를 돌려준다.

    Process.exec_cmd는 피드 설정이 실행할 명령을 allowlist로 제한하고, git은 그 목록에 없다.
    피드 설정에 git 실행을 열지 않도록 allowlist는 그대로 두고 여기서만 직접 실행한다.
    """
    try:
        p = subprocess.run(["git", *args], cwd=Path.cwd(), capture_output=True, text=True, encoding="utf-8", check=False)
    except OSError as e:
        return False, str(e)
    return p.returncode == 0, p.stderr.strip()


def git_add_file(file_path: Path) -> None:
    """Add file to git."""
    # 배치 임시 피드(wtwt_<id> 등)는 .gitignore 대상이라 add하면 실패한다.
    is_ignored, _ = run_git(["check-ignore", "-q", "--", str(file_path)])
    if is_ignored:
        LOGGER.info("skip git add for ignored file '%s'", file_path)
        return
    ok, error = run_git(["add", "--", str(file_path)])
    if not ok:
        LOGGER.error("can't add '%s' to git, %r", file_path, error)


def update_feed_config(conf_file_path: Path, new_number: int, test_run: bool) -> None:
    """Update feed configuration file."""
    if not conf_file_path.is_file():
        return  # Skip if conf.json doesn't exist

    temp_conf_file_path = conf_file_path.with_suffix(conf_file_path.suffix + ".temp")

    with conf_file_path.open("r", encoding="utf-8") as infile:
        data = json.load(infile)
        configuration = data.get("configuration", {})
        rss = configuration.get("rss", {})
        list_urls = configuration.get("collection", {}).get("list_url_list", [])
        # url_prefix_for_guid는 갱신하지 않아 옛 도메인에 머문다. 현재 호스트는 list_url_list로 판별한다.
        origin = list_urls[0] if list_urls else rss.get("url_prefix_for_guid", "")

        if "configuration" in data and "collection" in data["configuration"] and "list_url_list" in data["configuration"]["collection"]:
            new_list_url_list: list[str] = []
            for list_url in data["configuration"]["collection"]["list_url_list"]:
                new_list_url = update_list_url_pattern(list_url, new_number)
                new_list_url_list.append(new_list_url)
            data["configuration"]["collection"]["list_url_list"] = new_list_url_list

        # 원래 호스트와 새 호스트만 바꾼다. 이미지 CDN과 공개 RSS 주소는 보존한다.
        # rss.url_prefix_for_guid는 GUID 생성 기준이라 바꾸지 않는다. 바꾸면 기존 항목이 모두 새 글로 보인다.
        source_hosts = {urlsplit(origin).hostname, urlsplit(update_url_pattern(origin, new_number)).hostname}
        for section in (configuration.get("collection", {}), configuration.get("extraction", {}), rss):
            for key in ("referer",):
                if isinstance(section.get(key), str) and urlsplit(section[key]).hostname in source_hosts:
                    section[key] = update_url_pattern(section[key], new_number)
            for key, value in section.get("headers", {}).items():
                if isinstance(value, str) and urlsplit(value).hostname in source_hosts:
                    section["headers"][key] = update_url_pattern(value, new_number)

    if test_run:
        pprint(data)
        return

    with temp_conf_file_path.open("w", encoding="utf-8") as outfile:
        json.dump(data, outfile, indent=2, ensure_ascii=False)
        temp_conf_file_path.rename(conf_file_path)


def cleanup_feed_directory(entry_path: Path) -> None:
    """Clean up feed directory by removing newlist and xml files."""
    # Remove newlist directory
    newlist_path = entry_path / "newlist"
    if newlist_path.is_dir():
        for file_path in newlist_path.iterdir():
            file_path.unlink()
        newlist_path.rmdir()

    # Remove xml files
    try:
        xml_file_path = (entry_path / f"{entry_path.name}").with_suffix(".xml")
        old_xml_file_path = xml_file_path.with_suffix(xml_file_path.suffix + ".old")
        xml_file_path.unlink(missing_ok=True)
        old_xml_file_path.unlink(missing_ok=True)
    except FileNotFoundError:
        pass


def process_feed_directory(entry_path: Path, new_number: int, test_run: bool) -> None:
    """Process a single feed directory."""
    print(f"- {entry_path}: ", end="")
    conf_file_path = entry_path / Config.DEFAULT_CONF_FILE

    if not test_run:
        print(".", end="")

    update_feed_config(conf_file_path, new_number, test_run)

    if not test_run:
        print(".", end="")
        if conf_file_path.is_file():
            git_add_file(conf_file_path)

        print(".", end="")
        cleanup_feed_directory(entry_path)

        print(".", end="")
        print("")


def git_commit(new_url: str) -> None:
    """Commit changes to git."""
    ok, error = run_git(["commit", "-m", f"modify site url to {new_url}"])
    if not ok:
        LOGGER.error("can't commit to git, %r", error)


def update_domain(test_run: bool, new_number: int) -> bool:
    """Update domain numbers in site configuration and feed configurations."""
    print("--- updating domain ---")

    # Update site config file
    print("- site_config.json")
    site_config_path = Path.cwd() / SITE_CONFIG_FILE

    # Load and validate site config
    site_config = load_site_config(site_config_path)
    url, referer = validate_site_config(site_config)

    # Update URLs
    if test_run:
        m = re.search(URL_PATTERN, url)
        if m:
            print(m.group("pre"))
            print(str(new_number))
            print(m.group("post"))

    new_url = update_url_pattern(url, new_number)
    new_referer = update_url_pattern(referer, new_number) if referer else ""

    # Update site config
    site_config["url"] = new_url
    if new_referer:
        site_config["referer"] = new_referer

    # Save site config
    save_site_config(site_config, site_config_path, test_run)

    # Git add site config
    if not test_run:
        git_add_file(site_config_path)

    # Update feed configurations
    for entry_path in Path.cwd().iterdir():
        if not entry_path.is_dir() or entry_path.name.startswith("."):
            continue

        process_feed_directory(entry_path, new_number, test_run)

        if test_run:
            break  # Only process first feed in test mode

    # Git commit
    if not test_run:
        print("- git commit")
        git_commit(new_url)

    return True


def check_site() -> bool:
    """Check site functionality."""
    print("--- checking site ---")
    cmd = "check_manga_site.py"
    result, error = Process.exec_cmd(cmd)
    if result:
        print(result)
    else:
        print(error)
    return True


def main() -> int:
    """Main function."""
    test_run = False
    optlist, args = getopt.getopt(sys.argv[1:], "t")
    for o, _ in optlist:
        if o == "-t":
            test_run = True

    if len(args) < 1:
        print_usage()
        return -1

    new_number = int(args[0])
    if update_domain(test_run, new_number) and not test_run:
        check_site()

    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
