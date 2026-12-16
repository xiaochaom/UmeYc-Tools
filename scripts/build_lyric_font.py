"""Build a redistributable HUD font from Noto Sans Mono CJK SC Bold."""

import argparse
from pathlib import Path

from fontTools.fontBuilder import FontBuilder
from fontTools.pens.cu2quPen import Cu2QuPen
from fontTools.pens.transformPen import TransformPen
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTFont


def build(source, index, output):
    if output.resolve() == source.resolve():
        raise ValueError('Output must not overwrite a source font')
    lyrics = TTFont(source, fontNumber=index)
    if lyrics['name'].getDebugName(1) != 'Noto Sans Mono CJK SC' or lyrics['name'].getDebugName(2) != 'Bold':
        raise ValueError('Expected Noto Sans Mono CJK SC Bold')

    source_map = lyrics.getBestCmap()
    glyphs = lyrics.getGlyphSet()
    pixels_per_unit = 24 / 1200
    target_height = 800
    outlines = {'.notdef': TTGlyphPen(None).glyph()}
    metrics = {'.notdef': (600, 0)}
    additions = {}
    for start, end in [(0x20, 0xff), (0x2000, 0x206f), (0x3000, 0x30ff), (0x31f0, 0x31ff),
                       (0x4e00, 0x9faf), (0xff01, 0xffef), (0xfffd, 0xfffd)]:
        for code in range(start, end + 1):
            latin = 0xff01 <= code <= 0xff5e
            name = source_map.get(code - 0xfee0 if latin else code)
            if not name:
                continue
            reading = code <= 0xff
            scale = (21.5 if latin or reading else 19.25) / pixels_per_unit / lyrics['head'].unitsPerEm
            offset = target_height / 2 - (370 if latin or reading else 380) * scale
            horizontal = 1.22 if reading else scale
            pen = TTGlyphPen(None)
            quadratic = Cu2QuPen(pen, max_err=1, reverse_direction=True)
            glyphs[name].draw(TransformPen(quadratic, (horizontal, 0, 0, scale, 0, offset)))
            new_name = f'lyric{code:04X}'
            glyph = pen.glyph()
            glyph.recalcBounds(None)
            outlines[new_name] = glyph
            metrics[new_name] = round(lyrics['hmtx'][name][0] * horizontal), glyph.xMin
            additions[code] = new_name

    builder = FontBuilder(1000, isTTF=True)
    builder.setupGlyphOrder(list(outlines))
    builder.setupCharacterMap(additions)
    builder.setupGlyf(outlines)
    builder.setupHorizontalMetrics(metrics)
    builder.setupHorizontalHeader(ascent=957, descent=-243)
    builder.setupNameTable({'familyName': 'UmeYc HUD', 'styleName': 'Bold',
                            'fullName': 'UmeYc HUD Bold', 'psName': 'UmeYcHUD-Bold',
                            'copyright': lyrics['name'].getDebugName(0),
                            'licenseDescription': lyrics['name'].getDebugName(13),
                            'licenseInfoURL': lyrics['name'].getDebugName(14)})
    builder.setupOS2(sTypoAscender=957, sTypoDescender=-243, usWinAscent=1100,
                     usWinDescent=300, usWeightClass=700)
    builder.setupPost(keepGlyphNames=False)
    builder.font['head'].created = builder.font['head'].modified = lyrics['head'].created
    builder.font.recalcTimestamp = False
    builder.save(output)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('index', type=int)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    build(args.source, args.index, args.output)
