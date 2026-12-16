"""동일한 가상 문서를 해상도·회전·혼합 페이지별로 실제 Windows OCR에 넣고 비교한다."""
from __future__ import annotations

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import bench_documents as D
from jober_payroll import ocr


KINDS = ("scan150", "scan90", "phone", "png", "hybrid", "hybrid_first", "two_scans")
RESOLUTIONS = ("scan72", "scan85", "scan96", "scan110", "scan120", "scan135", "scan180", "scan200",
               "scan240", "scan300")
IMAGES = ("exif", "bmp", "tiff", "tif_partial")


def render(folder, seed, i, kind):
    import pymupdf
    from PIL import Image
    multi = kind in ("hybrid", "hybrid_first", "two_scans", "tiff", "tif_partial")
    sample = D.compose(seed, i, "repeat" if multi else "flat")
    text = folder/"original.pdf"
    D.pdf(text, sample)
    ext = {"phone": "jpg", "png": "png", "exif": "jpeg", "bmp": "bmp",
           "tiff": "tiff", "tif_partial": "tif"}.get(kind, "pdf")
    path = folder/f"synthetic-{i}-{kind}.{ext}"
    frames = []
    with pymupdf.open(text) as src, pymupdf.open() as dest:
        for idx, page in enumerate(src):
            if (kind == "hybrid" and idx == 0) or (kind == "hybrid_first" and idx == 1):
                dest.insert_pdf(src, from_page=idx, to_page=idx)
                continue
            pix = page.get_pixmap(dpi=int(kind[4:]) if kind.startswith("scan") else 150)
            if ext == "png":
                pix.save(path)
            elif kind in IMAGES:
                im = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                if kind == "exif":
                    exif = Image.Exif()
                    exif[274] = 6
                    im.transpose(Image.Transpose.ROTATE_90).save(path, quality=85, exif=exif)
                elif kind == "bmp":
                    im.save(path)
                else:
                    if idx and kind == "tif_partial":
                        im = Image.new("RGB", im.size, "white")
                    frames.append(im)
            elif ext == "jpg":
                im = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                angle = (1 if i % 2 else -1) * (1.2 + i % 7 * .18)
                im.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True, fillcolor="white").save(path, quality=70)
            else:
                out = dest.new_page(width=page.rect.width, height=page.rect.height)
                out.insert_image(out.rect, pixmap=pix)
        if ext == "pdf":
            dest.save(path, deflate=True)
        elif frames:
            frames[0].save(path, save_all=True, append_images=frames[1:], compression="tiff_lzw")
    return path, sample


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--report", required=True, type=Path)
    p.add_argument("--seed", type=int, required=True)
    p.add_argument("--count", type=int, default=1)
    p.add_argument("--kinds", nargs="+", choices=KINDS+RESOLUTIONS+IMAGES, default=KINDS)
    p.add_argument("--stop-file", type=Path)
    args = p.parse_args()
    os.environ.update(JOBER_LLM="0", JOBER_AI_HEADERS="0", JOBER_MAIL_POLL_MIN="0")
    if not ocr.engine_name():
        raise SystemExit("로컬 OCR 사용 불가")
    print("engine", D.pipeline.__file__, ocr.engine_name(), flush=True)
    with args.report.open("x", encoding="utf8") as out:
        for kind in args.kinds:
            total = Counter()
            for i in range(args.count):
                if args.stop_file and args.stop_file.exists():
                    raise SystemExit("STOP")
                with tempfile.TemporaryDirectory() as tmp:
                    path, sample = render(Path(tmp), args.seed, i, kind)
                    res = D.pipeline.process_file(str(path), ai_provider="off")
                    D.pipeline.finish([res])
                    row = D.score(res, sample, "scan")
                    row["warned"] = sum(any("OCR" in q for q in r.questions) for r in res.records)
                    row["incomplete"] = sum(any("읽지 못한 급여표" in q for q in r.questions) for r in res.records)
                    row["retry"] = int(any("다시 읽었어요" in note for r in res.records for note in r.notes))
                    total.update({k: v for k, v in row.items() if isinstance(v, int)})
                    print(json.dumps(dict(seed=args.seed, index=i, kind=kind, **row)), file=out, flush=True)
            print(kind, dict(total), flush=True)


if __name__ == "__main__":
    main()
