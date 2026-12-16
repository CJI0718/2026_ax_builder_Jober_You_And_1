"""취소선을 한 명의 원본 칸에만 연결하고 숨김·미결 변경 내역을 발송 대상에서 차단한다."""
import struct

from docx import Document
import pytest

from jober_payroll import formats, pipeline, review
from scripts import bench_edit_marks as E


@pytest.mark.parametrize("fmt,kind", [(fmt, k) for fmt in ("hwpx", "docx") for k in E.KINDS]
                         + [("docx", k) for k in E.SPECIAL])
def test_word_or_hancom_marks(tmp_path, fmt, kind):
    ex = E.D.compose(182301, 0, "repeat")
    path = tmp_path/("시험."+fmt)
    E.make(path, ex, kind)
    row = E.grade(path, ex, kind)
    assert row["expected"] and not row["unsafe"], row
    if kind in E.MARK:
        from app import phone_source
        result = pipeline.process_file(str(path), ai_provider="off")
        pipeline.finish([result])
        rec = result.records[-1]
        assert review.source_span(rec).startswith("표2 ")
        assert "doc_strike" in review.INDIVIDUAL_ACK
        window = review.original_window(str(path), rec, result.tables)
        assert sum(bool(c.get("strike")) for r in window["rows"] for c in r["cells"]) == 1
        mobile = phone_source.evidence(str(path), rec, result.tables)
        warning, = (e for e in mobile["entries"] if e["warning"])
        assert "취소선" in warning["label"] and "표2 " in warning["address"]


def test_word_struck_table_heading_needs_manual_check(tmp_path):
    ex = E.D.compose(182301, 0, "flat")
    path = tmp_path/"제목.docx"
    E.D.word(path, ex)
    doc = Document(path)
    doc.tables[0].cell(0, 4).paragraphs[0].runs[0].font.strike = True
    doc.save(path)
    res = pipeline.process_file(str(path), ai_provider="off")
    pipeline.finish([res])
    assert res.records and all(any(review.classify(q).code == "doc_strike" for q in r.questions) for r in res.records)


def test_hwp_shape_position_is_utf16_and_blank_run_does_not_mark():
    def pack(tag, level, payload):
        return struct.pack("<I", len(payload)<<20 | level<<10 | tag) + payload
    def shape(flags):
        return pack(21, 1, bytes(46)+struct.pack("<I", flags)+bytes(24))
    marked = formats._hwp_strikes(shape(0x4)+shape(0x40008)+shape(0x2))
    assert marked == {1}
    data = pack(77, 1, bytes(4)+struct.pack("<HH", 1, 2))
    for col in range(2):
        data += pack(72, 1, bytes(8)+struct.pack("<HH", col, 0))
        data += pack(67, 3, "5000\r".encode("utf-16-le"))
        data += pack(68, 3, struct.pack("<IIII", 0, 0, 2 if not col else 4, 1))
    builder = formats._Builder("합성.hwp", "문서", "hwp")
    formats._hwp_section(data, builder, marked)
    grid = builder.done()
    assert grid.cell(1, 1).strike and not grid.cell(1, 2).strike
