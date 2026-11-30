#!/usr/bin/env python


import re
import time
import logging
from pathlib import Path
from base64 import b64decode
from io import BytesIO
from typing import Optional
import resvg_py
import pyheif
from PIL import Image, ImageOps, UnidentifiedImageError
from bin.feed_maker_util import FileManager, PathUtil, Env
from bin.crawler import Crawler


LOGGER = logging.getLogger(__name__)


class ImageDownloader:
    BLOCKED_DOMAINS = ["egloos.com", "hanafos.com"]
    # JPEG 인코더의 한 변 최대 크기
    JPEG_SIZE_LIMIT = 65500

    @staticmethod
    def _save_as_jpeg(cache_file_path: Path, img: Image.Image, quality: int) -> Optional[Path]:
        # 최종 산출물인 PDF가 JPEG를 다시 인코딩 없이 담을 수 있으므로 모든 이미지를 JPEG로 저장한다.
        # JPEG 상한을 넘는 긴 이미지만 PNG로 남긴다. 이후 merge_and_split 등이 잘라 쓴다.
        # 원본과 저장 경로가 같을 수 있으므로 저장 전에 픽셀을 모두 읽는다.
        img.load()
        optimized_img = ImageDownloader.optimize_for_webtoon(img)
        is_oversized = max(optimized_img.size) > ImageDownloader.JPEG_SIZE_LIMIT
        target_path = cache_file_path.with_suffix(".png" if is_oversized else ".jpg")
        try:
            if is_oversized:
                optimized_img.save(target_path, "PNG")
            else:
                optimized_img.convert("RGB").save(target_path, "JPEG", quality=quality)
        except (OSError, IOError, TypeError, ValueError, RuntimeError) as e:
            LOGGER.warning(f"이미지 저장 실패: {e}")
            return None
        if cache_file_path != target_path:
            cache_file_path.unlink(missing_ok=True)
        return target_path

    @staticmethod
    def download_image(crawler: Crawler, feed_img_dir_path: Path, img_url: str, quality: int = 80) -> tuple[Optional[Path], Optional[str]]:
        LOGGER.debug(f"Downloading image: {img_url[:30]}")

        # Check for blocked domains
        if any(domain in img_url for domain in ImageDownloader.BLOCKED_DOMAINS):
            LOGGER.warning(f"Skipping download from blocked domain: {img_url}")
            return None, None

        cache_file_path = FileManager.get_cache_file_path(feed_img_dir_path, img_url)
        if cache_file_path.is_file() and cache_file_path.stat().st_size > 0:
            if cache_file_path.suffix:
                return cache_file_path, FileManager.get_cache_url(Env.get("WEB_SERVICE_IMAGE_URL_PREFIX") + "/" + feed_img_dir_path.name, img_url, suffix=cache_file_path.suffix)
            # 확장자 없는 원본이 남아 있으면 변환 전 상태다. 그대로 쓰면 HTML에 확장자 없는 URL이 나가
            # 변환 후 파일을 찾지 못하므로, 여기서 변환하고 변환된 경로와 URL을 돌려준다.
            converted_path = ImageDownloader.convert_image_format(cache_file_path, quality=quality)
            if converted_path and converted_path.is_file():
                return converted_path, FileManager.get_cache_url(Env.get("WEB_SERVICE_IMAGE_URL_PREFIX") + "/" + feed_img_dir_path.name, img_url, suffix=converted_path.suffix)
            LOGGER.warning(f"확장자 없는 캐시 파일 변환 실패, 다시 내려받는다: {cache_file_path}")
        # 변환된 파일이 이미 존재하는지 확인 (JPEG 상한을 넘는 이미지는 .png로 남는다).
        # 예전에 만든 .webp는 재사용하지 않는다. 다시 받아 .jpg로 만들고, 옛 HTML이 가리키는 .webp는 지우지 않는다.
        for converted_suffix in (".jpg", ".png"):
            converted_cache_path = cache_file_path.with_suffix(converted_suffix)
            if converted_cache_path.is_file() and converted_cache_path.stat().st_size > 0:
                return converted_cache_path, FileManager.get_cache_url(Env.get("WEB_SERVICE_IMAGE_URL_PREFIX") + "/" + feed_img_dir_path.name, img_url, suffix=converted_suffix)

        # 데이터 URI (base64) 처리
        m = re.search(r"^data:image/(?P<ext>png|jpeg|jpg|webp);base64,(?P<data>.+)", img_url)
        if m:
            img_data = m.group("data")
            ext = m.group("ext")
            suffix = f".{ext}"
            temp_img_file_path = cache_file_path.with_suffix(suffix)
            with open(temp_img_file_path, "wb") as outfile:
                outfile.write(b64decode(img_data))

            # 원본 포맷과 관계없이 JPEG로 변환한다
            new_cache_file_path = ImageDownloader.convert_image_format(temp_img_file_path, quality=quality)
            if new_cache_file_path and new_cache_file_path.is_file():
                return new_cache_file_path, FileManager.get_cache_url(Env.get("WEB_SERVICE_IMAGE_URL_PREFIX") + "/" + feed_img_dir_path.name, img_url, suffix=new_cache_file_path.suffix)
            return None, None

        # HTTP 다운로드 처리
        if img_url.startswith("http"):
            result, _, _ = crawler.run(img_url, download_file=cache_file_path)
            if not result:
                time.sleep(5)
                result, _, _ = crawler.run(img_url, download_file=cache_file_path)
                if not result:
                    return None, None

            # 파일 포맷 확인 및 변환
            new_cache_file_path = ImageDownloader.convert_image_format(cache_file_path, quality=quality)
            if new_cache_file_path and new_cache_file_path.is_file():
                suffix = new_cache_file_path.suffix
                cache_url = FileManager.get_cache_url(Env.get("WEB_SERVICE_IMAGE_URL_PREFIX") + "/" + feed_img_dir_path.name, img_url, suffix=suffix)
                url_img_short = img_url if not img_url.startswith("data:image") else img_url[:30]
                LOGGER.debug("%s -> %s / %s", url_img_short, PathUtil.short_path(new_cache_file_path), cache_url)
                return new_cache_file_path, cache_url

        return None, None

    @staticmethod
    def optimize_for_webtoon(img: Image.Image, max_width: int = 1600) -> Image.Image:
        oriented_img = ImageOps.exif_transpose(img)
        if oriented_img:
            img = oriented_img

        # 너비 제한 (iPad Pro 12.9" 세로 모드 최적화 - 2048px 너비)
        # 실제로는 1600px 정도면 충분히 선명하면서도 용량 절약
        if img.width > max_width:
            ratio = max_width / img.width
            new_height = int(img.height * ratio)
            img = img.resize((max_width, new_height), Image.Resampling.LANCZOS)

        return img

    @staticmethod
    def convert_image_format(cache_file_path: Path, quality: int = 80) -> Optional[Path]:
        with cache_file_path.open("rb") as infile:
            header = infile.read(1024)

        if header.startswith(b"<svg"):
            svg_content = cache_file_path.read_text()
            png_bytes = resvg_py.svg_to_bytes(svg_string=svg_content)
            with Image.open(BytesIO(png_bytes)) as img:
                return ImageDownloader._save_as_jpeg(cache_file_path, img, quality)

        if any(ftyp in header for ftyp in [b"ftypheic", b"ftypheix", b"ftyphevc", b"ftyphevx"]):
            heif_file = pyheif.read(str(cache_file_path))
            img = Image.frombytes(heif_file.mode, heif_file.size, heif_file.data)
            return ImageDownloader._save_as_jpeg(cache_file_path, img, quality)

        try:
            with Image.open(cache_file_path) as img:
                return ImageDownloader._save_as_jpeg(cache_file_path, img, quality)
        except UnidentifiedImageError:
            LOGGER.warning(f"Cannot identify image format: {cache_file_path}")
        except (OSError, ValueError) as e:
            # 잘린 이미지 등 디코딩 실패: 이 이미지만 건너뛰고, 손상된 캐시를 지워 다음 실행에서 다시 받게 한다.
            LOGGER.warning(f"이미지 디코딩 실패, 건너뛴다: {PathUtil.short_path(cache_file_path)} ({e})")
            cache_file_path.unlink(missing_ok=True)

        return None
