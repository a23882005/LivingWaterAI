from hashlib import sha256
import json
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory
import unittest
import zlib
from zipfile import ZipFile


W8 = Path(__file__).resolve().parents[1] / "系統工程/Family/W8"
sys.path.insert(0, str(W8))
from menu14_v70_appendix import (
    DRIVE_SOURCE_FILE_ID, DRIVE_SOURCE_SCHEMA, SOURCE, TITLE, appendix_blocks, read_drive_snapshot, read_snapshot,
)


GUIDE = ('<div id="v70-sixteen-reading-guide"><h3>完整說明</h3>'
         '<p>第一段包含原文與<strong>粗體</strong>。</p><p>第二段<br>保留完整句子。</p></div>')


def _png(value):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    width, height = 480, 320
    pixels = (b"\0" + bytes([value, 70, 120]) * width) * height
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b""))


def write_snapshot(root, *, version="合成 V70 A", count=16, guide=GUIDE, bad_chart=None):
    root.mkdir(parents=True, exist_ok=True)
    namespace = "v70-sixteen-engineering-fixture"
    (root / namespace).mkdir(exist_ok=True)
    figures = []
    rows = []
    for n in range(1, count + 1):
        path = f"{namespace}/chart-{n:02d}.png"
        image = _png(n if version.endswith("A") else n + 24)
        (root / path).write_bytes(b"invalid" if n == bad_chart else image)
        rows.append({"path": path, "sha256": sha256(image).hexdigest()})
        figures.append(f'<figure id="v70-chart-{n:02d}"><figcaption>{n:02d}｜原標題 {n:02d}</figcaption>'
                       f'<a href="{path}"><img src="{path}" alt="SPY 三個月之後的實際收盤價"></a></figure>')
    page = ('<html><body><section id="v70-family-spy-approved">' + ''.join(figures)
            + guide + '</section></body></html>').encode()
    (root / "index.html").write_bytes(page)
    receipt = {"source_url": SOURCE, "release_reference": "合成正式發布憑證", "version": version,
               "observed_on": "2026-12-05", "published_at": "2026-12-06T16:01:00Z",
               "index_sha256": sha256(page).hexdigest(), "guide_sha256": sha256(guide.encode()).hexdigest(),
               "charts": rows}
    (root / "manifest.json").write_text(json.dumps(receipt), encoding="utf-8")
    return receipt


class V70AppendixTest(unittest.TestCase):
    def test_drive_reads_fresh_version_and_names_the_missing_chart(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            fetched = []
            def fetch(file_id):
                fetched.append(file_id)
                path = root / 'current.zip'
                return {'file_id': file_id, 'path': path, 'sha256': sha256(path.read_bytes()).hexdigest()}

            def replace_source(version, omitted=''):
                source = root / 'snapshot'
                receipt = write_snapshot(source, version=version)
                receipt.update(schema=DRIVE_SOURCE_SCHEMA, observed_on='BY_CHART')
                (source/'manifest.json').write_text(json.dumps(receipt))
                with ZipFile(root/'current.zip', 'w') as archive:
                    for file in source.rglob('*'):
                        if file.is_file() and file.name != omitted:
                            archive.write(file, file.relative_to(source).as_posix())

            replace_source('合成 V70 A')
            first = read_drive_snapshot(fetch)
            self.assertEqual((first[0]['state'], first[0]['version']), ('COMPLETE', '合成 V70 A'))
            self.assertIn('各自觀測日期', first[0]['observed_on'])
            replace_source('合成 V70 B', 'chart-11.png')
            second = read_drive_snapshot(fetch)
            self.assertEqual((second[0]['state'], second[0]['chart_count']), ('INCOMPLETE', 15))
            self.assertIn('第 11 張', ''.join(second[0]['missing']))
            self.assertFalse(second[1] or second[3])
            self.assertEqual(fetched, [DRIVE_SOURCE_FILE_ID, DRIVE_SOURCE_FILE_ID])

    def test_original_order_date_and_full_guide(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            receipt = write_snapshot(root)
            release = read_snapshot(root)
            summary, charts, guide, files = release
            self.assertEqual(summary["state"], "COMPLETE")
            self.assertEqual(summary["chart_count"], 16)
            self.assertEqual(summary["published_at_taipei"], "2026-12-07T00:01:00+08:00")
            self.assertEqual(summary["observed_on"], "2026-12-05")
            self.assertEqual([card["sha256"] for card in charts], [row["sha256"] for row in receipt["charts"]])
            self.assertEqual(files["reading-guide.html"], GUIDE.encode())
            self.assertEqual(guide, [["h3", "完整說明"], ["p", "第一段包含原文與粗體。"], ["p", "第二段\n保留完整句子。"]])
            blocks = appendix_blocks(14, release, "2026-12-08T08:00:00+08:00")
            self.assertEqual(blocks[0]["title"], TITLE)
            self.assertEqual(len(blocks), 18)
            self.assertIn("第二段<br>保留完整句子。", blocks[-1]["parts"][-1])

    def test_unavailable_missing_chart_guide_or_receipt(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            self.assertEqual(read_snapshot(None)[0]["state"], "INCOMPLETE")
            for kwargs, expected in (({"count": 15}, "原發布頁圖數 15"),
                                     ({"guide": ""}, "最後完整說明"),
                                     ({"bad_chart": 12}, "第 12 張")):
                with self.subTest(**kwargs):
                    write_snapshot(root, **kwargs)
                    release = read_snapshot(root)
                    self.assertEqual(release[0]["state"], "INCOMPLETE")
                    self.assertIn(expected, "".join(release[0]["missing"]))
                    self.assertFalse(release[1] or release[3])
            write_snapshot(root)
            (root / "index.html").write_text("其他發布輪", encoding="utf-8")
            self.assertIn("指紋不符", "".join(read_snapshot(root)[0]["missing"]))
