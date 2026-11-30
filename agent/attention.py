"""Select which screenshot pixels the Explorer sees at full detail."""

from collections import Counter
from dataclasses import dataclass
from hashlib import blake2b
from io import BytesIO
from pathlib import Path
from typing import Literal

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageStat

from browser.reading_layout import TextBlock

AttentionMode = Literal["off", "saliency", "scan"]
ATTENTION_MODES = ("off", "saliency", "scan")
MAX_EXTRA_LOOKS = 2
Box = tuple[int, int, int, int]


@dataclass(frozen=True)
class Focus:
    box: Box
    kind: str
    words: int = 0


@dataclass(frozen=True)
class AttentionView:
    png: bytes
    heatmap: str
    model_view: str
    regions: tuple[Focus, ...]
    words: int
    looks_remaining: int


def _png(image: Image.Image) -> bytes:
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _saliency(image: Image.Image) -> Image.Image:
    small = image.copy()
    small.thumbnail((256, 256), Image.Resampling.LANCZOS)
    gray = small.convert("L")
    contrast = ImageChops.difference(gray, gray.filter(ImageFilter.GaussianBlur(5)))
    detail = ImageChops.difference(gray, gray.filter(ImageFilter.GaussianBlur(1.3)))
    saturation = small.convert("HSV").getchannel("S")
    structure = Image.blend(contrast, detail, 0.35).filter(ImageFilter.GaussianBlur(3))
    field = Image.blend(structure, saturation.filter(ImageFilter.GaussianBlur(4)), 0.23)
    peak = field.getextrema()[1]
    return field.point(lambda value: round(255 * value / peak)) if peak else field


def _overlap(a: Box, b: Box) -> int:
    return max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))


def _outside(box: Box, covered: Box) -> list[Box]:
    if not _overlap(box, covered):
        return [box]
    x1, y1, x2, y2 = box
    left, top = max(x1, covered[0]), max(y1, covered[1])
    right, bottom = min(x2, covered[2]), min(y2, covered[3])
    pieces = [(x1, y1, x2, top), (x1, bottom, x2, y2), (x1, top, left, bottom), (right, top, x2, bottom)]
    return [piece for piece in pieces if piece[0] < piece[2] and piece[1] < piece[3]]


def _reading_focus(block: TextBlock, *, full: bool = False) -> list[Focus]:
    focus = []
    for index, line in enumerate(block["lines"]):
        if full or index == 0:
            focus.append(Focus(tuple(line["box"]), "read" if full else "scan_first_line", line["words"]))
        elif index == 1:
            focus.append(Focus(tuple(line["short"]), "scan_second_line", line["short_words"]))
        else:
            focus.append(Focus(tuple(line["lead"]), "scan_line_start", line["lead_words"]))
    return focus


class Attention:
    def __init__(self, mode: AttentionMode, output: Path) -> None:
        self.mode = mode
        self.output = output
        self.visits: Counter[tuple[str, Box, bytes]] = Counter()
        self.looks: Counter[tuple[str, bytes]] = Counter()
        self.last_screen: tuple[str, bytes] | None = None
        self.revealed: list[Focus] = []
        self.sequence = 0

    def observe(
        self, screenshot: bytes, *, url: str, prose: list[TextBlock], point: tuple[int, int] | None,
    ) -> AttentionView:
        with Image.open(BytesIO(screenshot)) as source:
            image = source.convert("RGB")
        width, height = image.size
        if self.mode != "scan":
            prose = []
        screen = (url, blake2b(image.tobytes(), digest_size=12).digest())
        if screen != self.last_screen:
            self.revealed.clear()
            self.last_screen = screen
        field = _saliency(image).resize(image.size, Image.Resampling.BILINEAR)
        if point is None:
            focused = self._select(image, field, url, prose)
        else:
            self.looks[screen] += 1
            focused = self._look(point, image.size, prose)
        new_words = 0
        for focus in focused:
            seen_words = max(
                (previous.words for previous in self.revealed
                 if previous.box[1::2] == focus.box[1::2] and _overlap(previous.box, focus.box)),
                default=0,
            )
            new_words += max(0, focus.words - seen_words)
        self.revealed.extend(focus for focus in focused if focus not in self.revealed)

        # Preserve viewport coordinates while limiting legible detail to the revealed pixels.
        overview = image.resize((max(1, width // 16), max(1, height // 16)), Image.Resampling.BOX)
        view = overview.resize(image.size, Image.Resampling.BILINEAR)
        for focus in self.revealed:
            view.paste(image.crop(focus.box), focus.box[:2])
        self.sequence += 1
        folder = self.output / "attention"
        folder.mkdir(exist_ok=True)
        prefix = f"attention/{self.sequence:03d}"
        heatmap_path, view_path = f"{prefix}-heatmap.png", f"{prefix}-model-view.png"
        colors = Image.merge("RGB", (
            field.point(lambda x: min(255, x * 3)),
            field.point(lambda x: min(255, max(0, (x - 85) * 2))),
            field.point(lambda x: max(0, 110 - x)),
        ))
        heatmap = Image.composite(colors, image, field.point(lambda x: round(x * 0.68)))
        draw = ImageDraw.Draw(heatmap)
        for focus in self.revealed:
            draw.rectangle((focus.box[0], focus.box[1], focus.box[2] - 1, focus.box[3] - 1), outline="#71efff", width=2)
        heatmap.save(self.output / heatmap_path)
        data = _png(view)
        (self.output / view_path).write_bytes(data)
        return AttentionView(data, heatmap_path, view_path, tuple(self.revealed),
                             new_words, max(0, MAX_EXTRA_LOOKS - self.looks[screen]))

    def _select(self, image: Image.Image, field: Image.Image, url: str, prose: list[TextBlock]) -> list[Focus]:
        width, height = image.size
        candidates = [
            (width * col // 3, height * row // 3, width * (col + 1) // 3, height * (row + 1) // 3)
            for row in range(3) for col in range(3)
        ] if width >= 3 and height >= 3 else [(0, 0, width, height)]
        by_box = {tuple(block["box"]): block for block in prose}
        if by_box:
            # Tiles crossing the same paragraph offer the same scan, so rank it once.
            resolved = []
            for tile in candidates:
                block_box = max(by_box, key=lambda box: _overlap(tile, box))
                resolved.append(block_box if _overlap(tile, block_box) else tile)
            candidates = [*resolved, *by_box]
        ranked = []
        for box in dict.fromkeys(candidates):
            crop = image.crop(box).resize((48, 32), Image.Resampling.BOX)
            key = (url, box, blake2b(crop.tobytes(), digest_size=8).digest())
            saliency = ImageStat.Stat(field.crop(box)).mean[0]
            ranked.append((box, key, saliency))
        # Let overlooked regions get time even when the page has a dominant hotspot.
        sample_cooler = self.sequence % 4 == 3
        box, key, _ = max(ranked, key=lambda candidate: (
            -self.visits[candidate[1]],
            -candidate[2] if sample_cooler else candidate[2],
        ))
        self.visits[key] += 1
        if box in by_box:
            return _reading_focus(by_box[box])
        return [Focus(box, "cooler_region" if sample_cooler else "saliency")]

    def _look(self, point: tuple[int, int], size: tuple[int, int], prose: list[TextBlock]) -> list[Focus]:
        x, y = point
        for block in prose:
            left, top, right, bottom = block["box"]
            if left <= x < right and top <= y < bottom:
                scanned = any(focus.kind.startswith("scan") and _overlap(focus.box, tuple(block["box"]))
                              for focus in self.revealed)
                return _reading_focus(block, full=scanned)
        width, height = size
        half_width, half_height = max(1, width // 3), max(1, height // 5)
        crop = (max(0, x - half_width), max(0, y - half_height),
                min(width, x + half_width), min(height, y + half_height))
        pieces = [crop]
        for block in prose:
            pieces = [piece for box in pieces for piece in _outside(box, tuple(block["box"]))]
        regions = [Focus(piece, "requested") for piece in pieces]
        if prose:
            nearest = max(prose, key=lambda block: _overlap(crop, tuple(block["box"])))
            if _overlap(crop, tuple(nearest["box"])):
                regions.extend(_reading_focus(nearest))
        return regions
