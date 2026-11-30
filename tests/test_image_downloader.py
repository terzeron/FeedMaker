#!/usr/bin/env python
# -*- coding: utf-8 -*-


import unittest
import tempfile
from unittest.mock import patch, MagicMock
from pathlib import Path
from base64 import b64encode
from io import BytesIO
from typing import Optional

from PIL import Image

from utils.image_downloader import ImageDownloader
from bin.feed_maker_util import FileManager


class TestDownloadImageBlocked(unittest.TestCase):
    def test_blocked_domain_egloos(self) -> None:
        crawler = MagicMock()
        result = ImageDownloader.download_image(crawler, Path("/tmp/feed"), "http://www.egloos.com/img.jpg")
        self.assertEqual(result, (None, None))
        crawler.run.assert_not_called()

    def test_blocked_domain_hanafos(self) -> None:
        crawler = MagicMock()
        result = ImageDownloader.download_image(crawler, Path("/tmp/feed"), "http://hanafos.com/photo.png")
        self.assertEqual(result, (None, None))


class TestDownloadImageCacheHit(unittest.TestCase):
    @patch("utils.image_downloader.FileManager")
    @patch("utils.image_downloader.Env")
    def test_cache_hit_returns_cached(self, mock_env: MagicMock, mock_fm: MagicMock) -> None:
        crawler = MagicMock()
        mock_env.get.return_value = "http://img.example.com"

        mock_cache_path = MagicMock(spec=Path)
        mock_cache_path.is_file.return_value = True
        mock_cache_path.stat.return_value = MagicMock(st_size=1024)
        mock_cache_path.suffix = ".jpg"
        mock_cache_path.name = "abc123.jpg"
        mock_fm.get_cache_file_path.return_value = mock_cache_path
        mock_fm.get_cache_url.return_value = "http://img.example.com/feed/abc123.jpg"

        feed_dir = MagicMock(spec=Path)
        feed_dir.name = "feed"

        path, url = ImageDownloader.download_image(crawler, feed_dir, "http://example.com/photo.jpg")
        self.assertEqual(path, mock_cache_path)
        self.assertEqual(url, "http://img.example.com/feed/abc123.jpg")
        crawler.run.assert_not_called()


class TestDownloadImageExtensionlessCacheHit(unittest.TestCase):
    """확장자 없는 원본 캐시 파일이 남아 있어도 HTML에는 확장자 있는 URL이 나가야 한다."""

    @patch("utils.image_downloader.FileManager")
    @patch("utils.image_downloader.Env")
    def test_extensionless_cache_is_converted_to_jpg(self, mock_env: MagicMock, mock_fm: MagicMock) -> None:
        mock_env.get.return_value = "http://img.example.com"
        mock_fm.get_cache_url.side_effect = lambda prefix, url, suffix="": f"{prefix}/abc123{suffix}"

        with tempfile.TemporaryDirectory() as tmp:
            feed_dir = Path(tmp) / "feed"
            feed_dir.mkdir()
            raw = feed_dir / "abc123"  # 확장자 없는 캐시 파일
            Image.new("RGB", (10, 10), "red").save(raw, "PNG")
            mock_fm.get_cache_file_path.return_value = raw

            crawler = MagicMock()
            path, url = ImageDownloader.download_image(crawler, feed_dir, "http://example.com/photo.png")

            self.assertEqual(path, feed_dir / "abc123.jpg")
            with Image.open(feed_dir / "abc123.jpg") as img:
                self.assertEqual(img.format, "JPEG")
            self.assertFalse(raw.exists())
            self.assertEqual(url, "http://img.example.com/feed/abc123.jpg")
            crawler.run.assert_not_called()


class TestDownloadImageLegacyWebpCache(unittest.TestCase):
    """예전에 만든 .webp 캐시는 재사용하지 않고 다시 받아 .jpg로 만든다. 옛 HTML이 가리키는 .webp는 남긴다."""

    @patch("utils.image_downloader.Env")
    def test_legacy_webp_is_not_reused(self, mock_env: MagicMock) -> None:
        mock_env.get.return_value = "http://img.example.com"
        img_url = "http://example.com/photo.jpg"

        with tempfile.TemporaryDirectory() as tmp:
            feed_dir = Path(tmp)
            cache_path = FileManager.get_cache_file_path(feed_dir, img_url)
            legacy_webp = cache_path.with_suffix(".webp")
            Image.new("RGB", (10, 10), "red").save(legacy_webp, "WEBP")

            def download(_url: str, download_file: Path) -> tuple[bool, None, None]:
                Image.new("RGB", (10, 10), "blue").save(download_file, "PNG")
                return True, None, None

            crawler = MagicMock()
            crawler.run.side_effect = download
            path, url = ImageDownloader.download_image(crawler, feed_dir, img_url)

            crawler.run.assert_called_once()
            self.assertEqual(path, cache_path.with_suffix(".jpg"))
            assert url is not None
            self.assertTrue(url.endswith(".jpg"))
            self.assertTrue(legacy_webp.is_file())


class TestDownloadImageBase64(unittest.TestCase):
    @patch("utils.image_downloader.Env")
    def _download_data_uri(self, fmt: str, mime: str, mock_env: MagicMock) -> tuple[Path, Optional[Path], Optional[str]]:
        mock_env.get.return_value = "http://img.example.com"
        buf = BytesIO()
        Image.new("RGB", (10, 10), "red").save(buf, fmt)
        data_uri = f"data:image/{mime};base64,{b64encode(buf.getvalue()).decode()}"
        feed_dir = Path(self._tmp.name)
        path, url = ImageDownloader.download_image(MagicMock(), feed_dir, data_uri)
        return FileManager.get_cache_file_path(feed_dir, data_uri), path, url

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_base64_png_converts_to_jpg(self) -> None:
        cache_path, path, url = self._download_data_uri("PNG", "png")
        self.assertEqual(path, cache_path.with_suffix(".jpg"))
        assert url is not None
        self.assertTrue(url.endswith(".jpg"))
        self.assertFalse(cache_path.with_suffix(".png").exists())

    def test_base64_webp_converts_to_jpg(self) -> None:
        cache_path, path, _ = self._download_data_uri("WEBP", "webp")
        self.assertEqual(path, cache_path.with_suffix(".jpg"))
        assert path is not None
        with Image.open(path) as img:
            self.assertEqual(img.format, "JPEG")
        self.assertFalse(cache_path.with_suffix(".webp").exists())

    def test_base64_jpg_is_reencoded_in_place(self) -> None:
        cache_path, path, _ = self._download_data_uri("JPEG", "jpg")
        self.assertEqual(path, cache_path.with_suffix(".jpg"))
        assert path is not None
        with Image.open(path) as img:
            self.assertEqual(img.format, "JPEG")
            self.assertEqual(img.size, (10, 10))


class TestDownloadImageHTTP(unittest.TestCase):
    @patch("utils.image_downloader.ImageDownloader.convert_image_format")
    @patch("utils.image_downloader.FileManager")
    @patch("utils.image_downloader.Env")
    def test_http_success_first_try(self, mock_env: MagicMock, mock_fm: MagicMock, mock_convert: MagicMock) -> None:
        mock_env.get.return_value = "http://img.example.com"
        crawler = MagicMock()
        crawler.run.return_value = (True, None, None)

        mock_cache_path = MagicMock(spec=Path)
        mock_cache_path.is_file.return_value = False
        mock_cache_path.stat.return_value = MagicMock(st_size=0)
        mock_cache_miss = MagicMock(spec=Path)
        mock_cache_miss.is_file.return_value = False
        mock_cache_path.with_suffix.return_value = mock_cache_miss

        mock_converted = MagicMock(spec=Path)
        mock_converted.is_file.return_value = True
        mock_converted.suffix = ".jpg"
        mock_convert.return_value = mock_converted

        mock_fm.get_cache_file_path.return_value = mock_cache_path
        mock_fm.get_cache_url.return_value = "http://img.example.com/feed/abc.jpg"

        feed_dir = MagicMock(spec=Path)
        feed_dir.name = "feed"

        path, url = ImageDownloader.download_image(crawler, feed_dir, "http://example.com/img.jpg")
        self.assertEqual(path, mock_converted)
        self.assertEqual(crawler.run.call_count, 1)

    @patch("utils.image_downloader.time")
    @patch("utils.image_downloader.ImageDownloader.convert_image_format")
    @patch("utils.image_downloader.FileManager")
    @patch("utils.image_downloader.Env")
    def test_http_retry_success(self, mock_env: MagicMock, mock_fm: MagicMock, mock_convert: MagicMock, mock_time: MagicMock) -> None:
        mock_env.get.return_value = "http://img.example.com"
        crawler = MagicMock()
        crawler.run.side_effect = [(False, None, None), (True, None, None)]

        mock_cache_path = MagicMock(spec=Path)
        mock_cache_path.is_file.return_value = False
        mock_cache_path.stat.return_value = MagicMock(st_size=0)
        mock_cache_miss = MagicMock(spec=Path)
        mock_cache_miss.is_file.return_value = False
        mock_cache_path.with_suffix.return_value = mock_cache_miss

        mock_converted = MagicMock(spec=Path)
        mock_converted.is_file.return_value = True
        mock_converted.suffix = ".jpg"
        mock_convert.return_value = mock_converted

        mock_fm.get_cache_file_path.return_value = mock_cache_path
        mock_fm.get_cache_url.return_value = "http://img.example.com/feed/abc.jpg"

        feed_dir = MagicMock(spec=Path)
        feed_dir.name = "feed"

        path, url = ImageDownloader.download_image(crawler, feed_dir, "http://example.com/img.jpg")
        self.assertEqual(path, mock_converted)
        self.assertEqual(crawler.run.call_count, 2)
        mock_time.sleep.assert_called_once_with(5)

    @patch("utils.image_downloader.time")
    @patch("utils.image_downloader.FileManager")
    @patch("utils.image_downloader.Env")
    def test_http_fail_after_retry(self, mock_env: MagicMock, mock_fm: MagicMock, mock_time: MagicMock) -> None:
        mock_env.get.return_value = "http://img.example.com"
        crawler = MagicMock()
        crawler.run.return_value = (False, None, None)

        mock_cache_path = MagicMock(spec=Path)
        mock_cache_path.is_file.return_value = False
        mock_cache_path.stat.return_value = MagicMock(st_size=0)
        mock_cache_miss = MagicMock(spec=Path)
        mock_cache_miss.is_file.return_value = False
        mock_cache_path.with_suffix.return_value = mock_cache_miss

        mock_fm.get_cache_file_path.return_value = mock_cache_path

        feed_dir = MagicMock(spec=Path)
        feed_dir.name = "feed"

        path, url = ImageDownloader.download_image(crawler, feed_dir, "http://example.com/img.jpg")
        self.assertEqual((path, url), (None, None))
        self.assertEqual(crawler.run.call_count, 2)


class TestOptimizeForWebtoon(unittest.TestCase):
    def test_no_resize_needed(self) -> None:
        img = MagicMock(spec=Image.Image)
        img.width = 800
        img.height = 1200

        with patch("utils.image_downloader.ImageOps") as mock_ops:
            mock_ops.exif_transpose.return_value = img
            result = ImageDownloader.optimize_for_webtoon(img, max_width=1600)

        self.assertEqual(result, img)
        img.resize.assert_not_called()

    def test_resize_needed(self) -> None:
        img = MagicMock(spec=Image.Image)
        img.width = 3200
        img.height = 4800

        resized_img = MagicMock(spec=Image.Image)
        img.resize.return_value = resized_img

        with patch("utils.image_downloader.ImageOps") as mock_ops:
            mock_ops.exif_transpose.return_value = img
            result = ImageDownloader.optimize_for_webtoon(img, max_width=1600)

        img.resize.assert_called_once_with((1600, 2400), Image.Resampling.LANCZOS)
        self.assertEqual(result, resized_img)

    def test_exif_transpose_applied(self) -> None:
        original_img = MagicMock(spec=Image.Image)
        transposed_img = MagicMock(spec=Image.Image)
        transposed_img.width = 500
        transposed_img.height = 700

        with patch("utils.image_downloader.ImageOps") as mock_ops:
            mock_ops.exif_transpose.return_value = transposed_img
            result = ImageDownloader.optimize_for_webtoon(original_img)

        mock_ops.exif_transpose.assert_called_once_with(original_img)
        self.assertEqual(result, transposed_img)


class TestConvertImageFormatToJpeg(unittest.TestCase):
    """모든 입력 포맷을 지정 품질의 JPEG(.jpg)로 저장하고 원본 캐시는 지운다."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.raw = Path(self._tmp.name) / "abc123"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _assert_jpeg(self, result: Optional[Path], size: tuple[int, int]) -> None:
        self.assertEqual(result, self.raw.with_suffix(".jpg"))
        assert result is not None
        with Image.open(result) as img:
            self.assertEqual(img.format, "JPEG")
            self.assertEqual(img.size, size)
        self.assertFalse(self.raw.exists())

    def test_formats_convert_to_jpeg(self) -> None:
        for fmt, mode in (("PNG", "RGBA"), ("WEBP", "RGB"), ("GIF", "P"), ("JPEG", "RGB")):
            with self.subTest(fmt=fmt):
                Image.new(mode, (40, 60)).save(self.raw, fmt)
                self._assert_jpeg(ImageDownloader.convert_image_format(self.raw), (40, 60))
                self.raw.with_suffix(".jpg").unlink()

    def test_default_quality_is_80(self) -> None:
        Image.new("RGB", (40, 60), "red").save(self.raw, "PNG")
        with patch.object(Image.Image, "save", autospec=True) as mock_save:
            ImageDownloader.convert_image_format(self.raw)
        self.assertEqual(mock_save.call_args.args[2], "JPEG")
        self.assertEqual(mock_save.call_args.kwargs["quality"], 80)

    def test_wide_image_is_resized(self) -> None:
        Image.new("RGB", (2000, 100), "red").save(self.raw, "JPEG")
        self._assert_jpeg(ImageDownloader.convert_image_format(self.raw), (1600, 80))

    def test_same_path_jpg_is_overwritten(self) -> None:
        self.raw = self.raw.with_suffix(".jpg")
        Image.new("RGB", (2000, 100), "red").save(self.raw, "JPEG")
        result = ImageDownloader.convert_image_format(self.raw)
        self.assertEqual(result, self.raw)
        with Image.open(self.raw) as img:
            self.assertEqual(img.size, (1600, 80))

    @patch("utils.image_downloader.resvg_py")
    def test_svg_converts_to_jpeg(self, mock_resvg: MagicMock) -> None:
        self.raw.write_text("<svg xmlns='http://www.w3.org/2000/svg'><rect/></svg>")
        buf = BytesIO()
        Image.new("RGBA", (30, 20), "blue").save(buf, "PNG")
        mock_resvg.svg_to_bytes.return_value = buf.getvalue()
        self._assert_jpeg(ImageDownloader.convert_image_format(self.raw), (30, 20))
        self.assertFalse(self.raw.with_suffix(".png").exists())

    @patch("utils.image_downloader.pyheif")
    def test_heif_converts_to_jpeg(self, mock_pyheif: MagicMock) -> None:
        self.raw.write_bytes(b"\x00\x00\x00\x18ftypheic" + b"\x00" * 100)
        mock_pyheif.read.return_value = MagicMock(mode="RGB", size=(30, 20), data=b"\x00" * (30 * 20 * 3))
        self._assert_jpeg(ImageDownloader.convert_image_format(self.raw), (30, 20))

    def test_unidentified_image_returns_none(self) -> None:
        self.raw.write_bytes(b"not an image")
        self.assertIsNone(ImageDownloader.convert_image_format(self.raw))

    def test_save_failure_returns_none_and_keeps_original(self) -> None:
        Image.new("RGB", (40, 60), "red").save(self.raw, "PNG")
        with patch.object(Image.Image, "save", side_effect=OSError("disk full")):
            self.assertIsNone(ImageDownloader.convert_image_format(self.raw))
        self.assertTrue(self.raw.exists())


class TestImageDownloaderBase64Fails(unittest.TestCase):
    """Line 54: base64 data URI conversion returns None."""

    @patch("utils.image_downloader.Env")
    def test_base64_convert_fails_returns_none(self, mock_env):
        import tempfile
        import base64

        mock_env.get.return_value = "/img"

        crawler = MagicMock()

        with tempfile.TemporaryDirectory() as tmpdir:
            feed_img_dir = Path(tmpdir) / "feed"
            feed_img_dir.mkdir()

            tiny_png = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\x00" * 100).decode()
            data_uri = f"data:image/png;base64,{tiny_png}"

            with patch.object(ImageDownloader, "convert_image_format", return_value=None):
                result_path, result_url = ImageDownloader.download_image(crawler, feed_img_dir, data_uri)
            self.assertIsNone(result_path)
            self.assertIsNone(result_url)


class TestImageDownloaderNonHttpUrl(unittest.TestCase):
    """Line 74: non-http img_url (not base64, not http) returns None, None."""

    @patch("utils.image_downloader.Env")
    def test_non_http_non_base64_url(self, mock_env):
        import tempfile

        mock_env.get.return_value = "/img"

        crawler = MagicMock()

        with tempfile.TemporaryDirectory() as tmpdir:
            feed_img_dir = Path(tmpdir) / "feed"
            feed_img_dir.mkdir()
            result_path, result_url = ImageDownloader.download_image(crawler, feed_img_dir, "ftp://example.com/img.png")
        self.assertIsNone(result_path)
        self.assertIsNone(result_url)


# ────────────────────────────────────────────────────────
# Branch coverage improvements
# ────────────────────────────────────────────────────────
class TestHTTPConvertFailFallthrough(unittest.TestCase):
    """Branch 67->74: HTTP download OK but convert_image_format returns None."""

    @patch("utils.image_downloader.ImageDownloader.convert_image_format")
    @patch("utils.image_downloader.FileManager")
    @patch("utils.image_downloader.Env")
    def test_http_convert_returns_none(self, mock_env: MagicMock, mock_fm: MagicMock, mock_convert: MagicMock) -> None:
        mock_env.get.return_value = "http://img.example.com"
        crawler = MagicMock()
        crawler.run.return_value = (True, None, None)

        mock_cache_path = MagicMock(spec=Path)
        mock_cache_path.is_file.return_value = False
        mock_cache_path.stat.return_value = MagicMock(st_size=0)
        mock_cache_miss = MagicMock(spec=Path)
        mock_cache_miss.is_file.return_value = False
        mock_cache_path.with_suffix.return_value = mock_cache_miss
        mock_fm.get_cache_file_path.return_value = mock_cache_path

        mock_convert.return_value = None  # conversion fails

        feed_dir = MagicMock(spec=Path)
        feed_dir.name = "feed"

        path, url = ImageDownloader.download_image(crawler, feed_dir, "http://example.com/img.jpg")
        self.assertEqual((path, url), (None, None))


class TestExifTransposeReturnsNone(unittest.TestCase):
    """Branch 80->85: exif_transpose returns None, skip assignment."""

    def test_exif_transpose_returns_none(self) -> None:
        img = MagicMock(spec=Image.Image)
        img.width = 800
        img.height = 1200

        with patch("utils.image_downloader.ImageOps") as mock_ops:
            mock_ops.exif_transpose.return_value = None
            result = ImageDownloader.optimize_for_webtoon(img, max_width=1600)

        # Original img should be returned unchanged
        self.assertEqual(result, img)
        img.resize.assert_not_called()


class TestConvertImageFormatOversized(unittest.TestCase):
    """JPEG 차원 상한(65500px)을 넘는 이미지는 PNG로 남긴다."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.dir_path = Path(self.temp_dir.name)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_tall_image_is_saved_as_png(self) -> None:
        cache_path = self.dir_path / "abc1234"
        Image.new("RGB", (100, 600), color="white").save(cache_path, "JPEG")

        with patch.object(ImageDownloader, "JPEG_SIZE_LIMIT", 500):
            result = ImageDownloader.convert_image_format(cache_path)

        self.assertEqual(result, cache_path.with_suffix(".png"))
        assert result is not None
        with Image.open(result) as img:
            self.assertEqual(img.format, "PNG")
            self.assertEqual(img.size, (100, 600))
        self.assertFalse(cache_path.exists())

    @patch("utils.image_downloader.Env")
    def test_jpg_cache_hit_skips_download(self, mock_env: MagicMock) -> None:
        mock_env.get.return_value = "http://img.example.com"
        crawler = MagicMock()
        img_url = "http://example.com/tall.jpg"
        cache_path = FileManager.get_cache_file_path(self.dir_path, img_url).with_suffix(".jpg")
        cache_path.write_bytes(b"\xff\xd8\xff")

        path, url = ImageDownloader.download_image(crawler, self.dir_path, img_url)

        self.assertEqual(path, cache_path)
        assert url is not None
        self.assertTrue(url.endswith(".jpg"))
        crawler.run.assert_not_called()



# --- Merged from test_image_optimization.py ---


def create_test_image(width: int, height: int, format: str = "PNG") -> Path:
    """테스트용 이미지 생성"""
    temp_dir = Path(tempfile.mkdtemp())
    img_path = temp_dir / f"test_image_{width}x{height}.{format.lower()}"

    # 간단한 테스트 이미지 생성
    img = Image.new("RGB", (width, height), color="red")
    img.save(img_path, format)

    return img_path


def test_image_optimization():
    """이미지 최적화 테스트"""
    print("=== 이미지 최적화 테스트 시작 ===\n")

    test_cases = [{"width": 1200, "height": 800, "format": "PNG"}, {"width": 600, "height": 900, "format": "PNG"}, {"width": 1920, "height": 1080, "format": "JPEG"}, {"width": 400, "height": 600, "format": "PNG"}]

    for i, case in enumerate(test_cases, 1):
        print(f"테스트 케이스 {i}: {case['width']}x{case['height']} {case['format']}")

        # 원본 이미지 생성
        original_path = create_test_image(case["width"], case["height"], case["format"])
        original_size = original_path.stat().st_size

        print(f"  원본 파일: {original_path.name}")
        print(f"  원본 크기: {original_size:,} bytes")

        # 최적화 적용
        optimized_path = ImageDownloader.convert_image_format(original_path)

        if optimized_path and optimized_path.exists():
            optimized_size = optimized_path.stat().st_size
            reduction = (1 - optimized_size / original_size) * 100

            with Image.open(optimized_path) as img:
                print(f"  최적화 파일: {optimized_path.name}")
                print(f"  최적화 크기: {optimized_size:,} bytes")
                print(f"  용량 감소: {reduction:.1f}%")
                print(f"  최종 해상도: {img.width}x{img.height}")
                print(f"  최종 포맷: {img.format}")
        else:
            print("  최적화 실패!")

        print()

        # 임시 파일 정리
        original_path.unlink(missing_ok=True)
        if optimized_path:
            optimized_path.unlink(missing_ok=True)
        original_path.parent.rmdir()


class TestDownloadImageCorruptExtensionlessCache(unittest.TestCase):
    """확장자 없는 캐시가 손상돼 변환에 실패하면 다시 내려받아 복구한다."""

    @patch("utils.image_downloader.FileManager")
    @patch("utils.image_downloader.Env")
    def test_corrupt_cache_is_redownloaded(self, mock_env: MagicMock, mock_fm: MagicMock) -> None:
        mock_env.get.return_value = "http://img.example.com"
        mock_fm.get_cache_url.side_effect = lambda prefix, url, suffix="": f"{prefix}/abc123{suffix}"

        with tempfile.TemporaryDirectory() as tmp:
            feed_dir = Path(tmp) / "feed"
            feed_dir.mkdir()
            raw = feed_dir / "abc123"
            raw.write_bytes(b"not an image at all")
            mock_fm.get_cache_file_path.return_value = raw

            def download(_url: str, download_file: Path) -> tuple[bool, None, None]:
                Image.new("RGB", (10, 10), "blue").save(download_file, "JPEG")
                return True, None, None

            crawler = MagicMock()
            crawler.run.side_effect = download
            path, url = ImageDownloader.download_image(crawler, feed_dir, "http://example.com/photo.jpg")

            crawler.run.assert_called_once()
            assert path is not None
            self.assertEqual(path, feed_dir / "abc123.jpg")
            self.assertTrue(path.is_file())
            self.assertEqual(url, "http://img.example.com/feed/abc123.jpg")


def _write_truncated_jpeg(path: Path) -> None:
    Image.new("RGB", (200, 200), "red").save(path, "JPEG")
    data = path.read_bytes()
    path.write_bytes(data[: len(data) // 2])


class TestConvertImageFormatTruncated(unittest.TestCase):
    """잘린 이미지는 예외 대신 None을 돌려주고 손상된 캐시를 지운다."""

    def test_truncated_image_returns_none_and_removes_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / "abc123"
            _write_truncated_jpeg(raw)

            result = ImageDownloader.convert_image_format(raw, quality=75)

            self.assertIsNone(result)
            self.assertFalse(raw.exists())
            self.assertFalse(raw.with_suffix(".jpg").exists())

    @patch("utils.image_downloader.FileManager")
    @patch("utils.image_downloader.Env")
    def test_truncated_download_returns_none(self, mock_env: MagicMock, mock_fm: MagicMock) -> None:
        mock_env.get.return_value = "http://img.example.com"
        with tempfile.TemporaryDirectory() as tmp:
            feed_dir = Path(tmp) / "feed"
            feed_dir.mkdir()
            raw = feed_dir / "abc123"
            mock_fm.get_cache_file_path.return_value = raw

            def download(_url: str, download_file: Path) -> tuple[bool, None, None]:
                _write_truncated_jpeg(download_file)
                return True, None, None

            crawler = MagicMock()
            crawler.run.side_effect = download
            path, url = ImageDownloader.download_image(crawler, feed_dir, "http://example.com/photo.jpg")

            self.assertIsNone(path)
            self.assertIsNone(url)
            self.assertFalse(raw.exists())


def test_webtoon_optimization():
    """웹툰 최적화 기능 테스트"""
    print("=== 웹툰 최적화 기능 테스트 ===\n")

    # 큰 이미지로 테스트
    large_img = Image.new("RGB", (1500, 2000), color="blue")
    small_img = Image.new("RGB", (600, 800), color="green")

    print("큰 이미지 테스트 (1500x2000):")
    optimized_large = ImageDownloader.optimize_for_webtoon(large_img, max_width=800)
    print(f"  최적화 후: {optimized_large.width}x{optimized_large.height}")

    print("\n작은 이미지 테스트 (600x800):")
    optimized_small = ImageDownloader.optimize_for_webtoon(small_img, max_width=800)
    print(f"  최적화 후: {optimized_small.width}x{optimized_small.height}")

    print()


if __name__ == "__main__":
    unittest.main()