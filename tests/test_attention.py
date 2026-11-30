import io
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

from agent.attention import Attention
from models.decision import FlatDecision, MobileFlatDecision


def image_bytes(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


class AttentionTest(unittest.TestCase):
    def test_saliency_reveals_hot_area_then_prioritizes_unseen_areas(self):
        image = Image.new("RGB", (300, 210), "white")
        ImageDraw.Draw(image).rectangle((218, 151, 287, 197), fill="#f40032")
        with tempfile.TemporaryDirectory() as directory:
            attention = Attention("saliency", Path(directory))
            first = attention.observe(image_bytes(image), url="http://test/", prose=[], point=None)
            self.assertEqual(first.regions[0].box, (200, 140, 300, 210))
            self.assertEqual(Image.open(io.BytesIO(first.png)).getpixel((218, 151)), image.getpixel((218, 151)))
            second = attention.observe(image_bytes(image), url="http://test/", prose=[], point=None)
            self.assertEqual(len(second.regions), 2)
            self.assertNotEqual(second.regions[0].box, second.regions[1].box)
            self.assertTrue((Path(directory) / second.heatmap).is_file())

    def test_scan_and_requested_reading_expose_only_selected_pixels(self):
        image = Image.new("RGB", (300, 120), "white")
        draw = ImageDraw.Draw(image)
        for y in (15, 35, 55, 75):
            draw.text((12, y), "The route requires a blue permit after noon", fill="black")
        lines = [
            {"box": [12, y, 239, y + 13], "words": 8, "lead": [12, y, 43, y + 13], "lead_words": 2,
             "short": [12, y, 125, y + 13], "short_words": 4}
            for y in (15, 35, 55, 75)
        ]
        prose = [{"box": [12, 15, 239, 88], "lines": lines}]
        with tempfile.TemporaryDirectory() as directory:
            attention = Attention("scan", Path(directory))
            scan = attention.observe(image_bytes(image), url="http://test/", prose=prose, point=None)
            read = attention.observe(image_bytes(image), url="http://test/", prose=prose, point=(90, 60))
            self.assertEqual([focus.kind for focus in scan.regions],
                             ["scan_first_line", "scan_second_line", "scan_line_start", "scan_line_start"])
            self.assertEqual((scan.words, read.words, read.looks_remaining), (16, 16, 1))
            scan_image = Image.open(io.BytesIO(scan.png))
            read_image = Image.open(io.BytesIO(read.png))
            suffix = (125, 55, 239, 68)
            self.assertNotEqual(scan_image.crop(suffix).tobytes(), image.crop(suffix).tobytes())
            self.assertEqual(read_image.crop(suffix).tobytes(), image.crop(suffix).tobytes())

    def test_flat_look_uses_full_viewport_coordinates_on_both_devices(self):
        for schema in (FlatDecision, MobileFlatDecision):
            decision = schema(reason="Check text", operation="look", x=500, y=750, dx=0, dy=0, ms=0, text="")
            self.assertIn('"point": {"x": 50, "y": 150}', decision.decision_json(101, 201))
