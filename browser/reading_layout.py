from typing import TypedDict


class TextLine(TypedDict):
    box: list[int]
    words: int
    lead: list[int]
    lead_words: int
    short: list[int]
    short_words: int


class TextBlock(TypedDict):
    box: list[int]
    lines: list[TextLine]


# Consume text locally only to build boxes at actual rendered word boundaries.
VISIBLE_PROSE = r"""(screenshot) => {
    const root = document.querySelector('main, [role="main"], #body') || document.body;
    const segmenter = new Intl.Segmenter(undefined, {granularity: 'word'});
    const blocks = [];
    const visual = window.visualViewport;
    const left = visual?.offsetLeft || 0, top = visual?.offsetTop || 0;
    const width = visual?.width || innerWidth, height = visual?.height || innerHeight;
    const viewport = {left, top, right: left + width, bottom: top + height};
    const scaleX = screenshot ? screenshot.width / width : 1;
    const scaleY = screenshot ? screenshot.height / height : 1;
    const project = ([x1, y1, x2, y2]) => [
        Math.floor((x1 - left) * scaleX), Math.floor((y1 - top) * scaleY),
        Math.ceil((x2 - left) * scaleX), Math.ceil((y2 - top) * scaleY),
    ];
    const clip = (r, bounds) => [
        Math.max(bounds.left, Math.floor(r.left)), Math.max(bounds.top, Math.floor(r.top)),
        Math.min(bounds.right, Math.ceil(r.right)), Math.min(bounds.bottom, Math.ceil(r.bottom)),
    ];
    const present = b => b[2] > b[0] && b[3] > b[1];
    const union = boxes => [
        Math.min(...boxes.map(b => b[0])), Math.min(...boxes.map(b => b[1])),
        Math.max(...boxes.map(b => b[2])), Math.max(...boxes.map(b => b[3])),
    ];
    for (const element of root.querySelectorAll('p, blockquote, [role=paragraph]')) {
        if (element.querySelector('p, blockquote, [role=paragraph]') ||
                element.closest('nav, header, footer, aside, button, [role=navigation]') ||
                !element.checkVisibility({opacityProperty: true, visibilityProperty: true})) continue;
        const bounds = element.getBoundingClientRect();
        if (!present(clip(bounds, viewport))) continue;
        const style = getComputedStyle(element);
        if (style.writingMode !== 'horizontal-tb') continue;
        const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
        const words = [];
        const range = document.createRange();
        let total = 0;
        for (let node = walker.nextNode(); node && total < 500; node = walker.nextNode()) {
            if (!node.parentElement.checkVisibility({opacityProperty: true, visibilityProperty: true})) continue;
            range.selectNodeContents(node);
            if (!present(clip(range.getBoundingClientRect(), viewport))) continue;
            for (const part of segmenter.segment(node.textContent)) {
                if (!part.isWordLike) continue;
                if (++total > 500) break;
                range.setStart(node, part.index);
                range.setEnd(node, part.index + part.segment.length);
                for (const rect of range.getClientRects()) {
                    const box = clip(rect, viewport);
                    if (present(box) && element.contains(document.elementFromPoint(
                        (box[0] + box[2]) / 2, (box[1] + box[3]) / 2,
                    ))) words.push(box);
                }
            }
        }
        if (words.length < 14) continue;
        const lines = [];
        for (const box of words.sort((a, b) => (a[1] + a[3]) - (b[1] + b[3]))) {
            const line = lines.at(-1);
            const center = (box[1] + box[3]) / 2;
            if (line && Math.abs(line.center - center) < Math.max(3, (box[3] - box[1]) / 3)) line.words.push(box);
            else lines.push({center, words: [box]});
        }
        if (lines.length < 3) continue;
        const direction = style.direction === 'rtl' ? -1 : 1;
        const geometry = lines.map(line => {
            const sorted = line.words.sort((a, b) => direction * (a[0] - b[0]));
            const lead = Math.max(1, Math.ceil(sorted.length * 0.24));
            const short = Math.max(1, Math.ceil(sorted.length * 0.55));
            return {
                box: project(union(sorted)), words: sorted.length,
                lead: project(union(sorted.slice(0, lead))), lead_words: lead,
                short: project(union(sorted.slice(0, short))), short_words: short,
            };
        });
        blocks.push({box: union(geometry.map(line => line.box)), lines: geometry});
        if (blocks.length >= 8) break;
    }
    return blocks;
}"""
