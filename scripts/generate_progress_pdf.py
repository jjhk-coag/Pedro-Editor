"""Generate a clean Polish executive PDF progress report from progress_data.json."""

from __future__ import annotations

import argparse
import html
import io
import json
import shutil
from pathlib import Path
from typing import Any

import pymupdf

from pedro_editor.core.io_utils import atomic_output_path

FONTS_DIR = Path("C:/Windows/Fonts")
DEFAULT_DATA_PATH = Path("docs/milestones/progress_data.json")
DEFAULT_OUTPUT_PATH = Path("docs/milestones/RAPORT_POSTEPU.pdf")

STATUS_META: dict[str, tuple[str, str, str, str]] = {
    "done": ("WYKONANE", "#14532D", "#DCFCE7", "#86EFAC"),
    "in_progress": ("W TRAKCIE", "#92400E", "#FEF3C7", "#FCD34D"),
    "not_started": ("NIEROZPOCZĘTE", "#475569", "#F1F5F9", "#CBD5E1"),
}

PAGE_W = 595.0
PAGE_H = 842.0
CONTENT_RECT = pymupdf.Rect(38, 34, PAGE_W - 38, PAGE_H - 46)


def _count_statuses(data: dict[str, Any]) -> tuple[int, int, int, int]:
    done = in_progress = not_started = 0
    for stage in data["stages"]:
        for task in stage["tasks"]:
            st = task["status"]
            if st == "done":
                done += 1
            elif st == "in_progress":
                in_progress += 1
            elif st == "not_started":
                not_started += 1
            else:
                raise ValueError(f"Unknown status {st!r} on task #{task['id']}")
    return done, in_progress, not_started, done + in_progress + not_started


def _render_html(data: dict[str, Any]) -> str:
    done, in_progress, not_started, total = _count_statuses(data)
    esc = html.escape

    stages_html: list[str] = []
    for stage in data["stages"]:
        cards: list[str] = []
        for task in stage["tasks"]:
            label, fg, bg, border = STATUS_META[task["status"]]
            subtasks: list[str] = task.get("subtasks") or []
            subtasks_html = ""
            if subtasks:
                items = "".join(f"<li>{esc(item)}</li>" for item in subtasks)
                subtasks_html = f'<ul class="subtasks">{items}</ul>'

            cards.append(
                f"""
                <table class="task-card">
                  <tr>
                    <td class="badge-cell">
                      <div class="badge"
                           style="color:{fg}; background-color:{bg}; border:1px solid {border};">
                        {esc(label)}
                      </div>
                    </td>
                    <td class="task-body">
                      <div class="task-title">{int(task["id"])}. {esc(task["title"])}</div>
                      {subtasks_html}
                    </td>
                  </tr>
                </table>
                """
            )
        stages_html.append(
            f'<div class="stage-section">'
            f'<div class="stage-header">{esc(stage["name"])}</div>'
            f'{"".join(cards)}'
            f'</div>'
        )

    return f"""<!DOCTYPE html>
<html lang="pl">
<head>
<meta charset="utf-8">
<style>
  @font-face {{
    font-family: "SegoeUI";
    src: url("segoeui.ttf");
    font-weight: 400;
  }}
  @font-face {{
    font-family: "SegoeUI";
    src: url("segoeuib.ttf");
    font-weight: 700;
  }}
  body {{
    font-family: "SegoeUI", sans-serif;
    font-size: 9pt;
    line-height: 1.32;
    color: #0F172A;
    margin: 0;
    padding: 0;
  }}
  .banner {{
    background-color: #1B365D;
    color: #FFFFFF;
    padding: 14pt 16pt;
    margin-bottom: 10pt;
  }}
  .banner-title {{
    font-size: 16pt;
    font-weight: 700;
    margin: 0 0 3pt 0;
    letter-spacing: 0.2pt;
  }}
  .banner-sub {{
    font-size: 8.8pt;
    color: #DBEAFE;
    margin: 0;
  }}
  table.kpi {{
    width: 100%;
    border-collapse: collapse;
    margin-bottom: 8pt;
  }}
  table.kpi td {{
    border: 1px solid #CBD5E1;
    padding: 6pt 8pt;
    text-align: center;
    background-color: #F8FAFC;
    vertical-align: middle;
  }}
  .kpi-num {{
    font-size: 13pt;
    font-weight: 700;
    margin-bottom: 1pt;
  }}
  .kpi-label {{
    font-size: 7.4pt;
    color: #475569;
    text-transform: uppercase;
  }}
  .legend {{
    font-size: 7.6pt;
    color: #475569;
    margin-bottom: 10pt;
    padding: 4pt 8pt;
    background-color: #F8FAFC;
    border-left: 3pt solid #1B365D;
  }}
  .stage-section {{
    margin-top: 9pt;
  }}
  .stage-header {{
    background-color: #E2E8F0;
    color: #0F172A;
    font-size: 9.8pt;
    font-weight: 700;
    padding: 4.5pt 8pt;
    border-left: 4pt solid #1B365D;
    margin-bottom: 4pt;
    page-break-after: avoid;
  }}
  table.task-card {{
    width: 100%;
    border-collapse: collapse;
    margin-bottom: 3.5pt;
    border: 1px solid #E2E8F0;
    page-break-inside: avoid;
  }}
  td.badge-cell {{
    width: 96pt;
    padding: 5pt 6pt;
    vertical-align: top;
    text-align: center;
    background-color: #FFFFFF;
  }}
  .badge {{
    font-size: 7pt;
    font-weight: 700;
    padding: 2.5pt 4pt;
    text-align: center;
    border-radius: 3pt;
  }}
  td.task-body {{
    padding: 5pt 8pt 5pt 4pt;
    vertical-align: top;
    background-color: #FFFFFF;
  }}
  .task-title {{
    font-size: 9pt;
    font-weight: 700;
    color: #0F172A;
    margin: 0;
  }}
  ul.subtasks {{
    margin: 3.5pt 0 1pt 0;
    padding-left: 14pt;
    color: #334155;
    font-size: 8.2pt;
    line-height: 1.3;
  }}
  ul.subtasks li {{
    margin-bottom: 1.8pt;
  }}
  .note {{
    margin-top: 10pt;
    font-size: 7.8pt;
    color: #475569;
    padding: 5pt 8pt;
    background-color: #F8FAFC;
    border: 1px solid #E2E8F0;
  }}
</style>
</head>
<body>
  <div class="banner">
    <div class="banner-title">{esc(data["project"].upper())} — RAPORT POSTĘPU PROJEKTU</div>
    <div class="banner-sub">
      {esc(data["milestone"])} &nbsp;|&nbsp; Wersja: <b>{esc(data["version"])}</b>
      &nbsp;|&nbsp; Data: {esc(data["date"])} &nbsp;|&nbsp; Tag Git: {esc(data["git_tag"])}
    </div>
  </div>

  <table class="kpi">
    <tr>
      <td style="width:20%;">
        <div class="kpi-num" style="color:#14532D;">{done} / {total}</div>
        <div class="kpi-label">Wykonane</div>
      </td>
      <td style="width:20%;">
        <div class="kpi-num" style="color:#92400E;">{in_progress} / {total}</div>
        <div class="kpi-label">W trakcie</div>
      </td>
      <td style="width:20%;">
        <div class="kpi-num" style="color:#475569;">{not_started} / {total}</div>
        <div class="kpi-label">Nierozpoczęte</div>
      </td>
      <td style="width:40%;">
        <div class="kpi-num" style="color:#1B365D; font-size:9.2pt;">
          {esc(data["tests_summary"])}
        </div>
        <div class="kpi-label">Weryfikacja jakości</div>
      </td>
    </tr>
  </table>

  <div class="legend">
    <b>Legenda statusów:</b>
    &nbsp; <span style="color:#14532D; font-weight:700;">■ WYKONANE</span>
    — ukończone i zweryfikowane testami
    &nbsp; | &nbsp; <span style="color:#92400E; font-weight:700;">■ W TRAKCIE</span>
    — aktywnie realizowane
    &nbsp; | &nbsp; <span style="color:#475569; font-weight:700;">■ NIEROZPOCZĘTE</span>
    — w kolejce na kolejne etapy
    <br>
    Stała lista 16 zadań powtarza się w każdym kolejnym raporcie. Podczynności są wyświetlane
    wyłącznie wtedy, gdy zostały faktycznie wykonane dla danego zadania.
  </div>

  {"".join(stages_html)}

  <div class="note">
    Dokument generowany automatycznie na podstawie pliku <b>docs/milestones/progress_data.json</b>.
    Szczegóły techniczne, decyzje architektoniczne (ADR) i log commitów znajdują się w plikach
    <b>docs/ARCHITECTURE.md</b>, <b>docs/DECISIONS_LOG.md</b> oraz
    <b>docs/milestones/MILESTONE_REPORT.md</b>.
  </div>
</body>
</html>"""


def generate_pdf(data_path: Path, output_path: Path, snapshot_path: Path | None = None) -> Path:
    data = json.loads(data_path.read_text(encoding="utf-8"))
    html_content = _render_html(data)
    archive = pymupdf.Archive(str(FONTS_DIR))
    story = pymupdf.Story(html=html_content, archive=archive)

    page_rect = pymupdf.Rect(0, 0, PAGE_W, PAGE_H)

    def rectfn(rect_num: int, filled: pymupdf.Rect) -> tuple[pymupdf.Rect, pymupdf.Rect, None]:
        return page_rect, CONTENT_RECT, None

    buf = io.BytesIO()
    writer = pymupdf.DocumentWriter(buf)
    story.write(writer, rectfn)
    writer.close()

    with (
        atomic_output_path(output_path) as tmp_path,
        pymupdf.open(stream=buf.getvalue(), filetype="pdf") as doc,
    ):
        total_pages = doc.page_count
        footer_font_path = str(FONTS_DIR / "segoeui.ttf")
        for idx, page in enumerate(doc, start=1):
            page.insert_font(fontname="segoeuif", fontfile=footer_font_path)
            line_y = PAGE_H - 32
            page.draw_line(
                (38, line_y),
                (PAGE_W - 38, line_y),
                color=(0.8, 0.84, 0.88),
                width=0.6,
            )
            left_text = (
                f"{data['project']}  •  Raport Postępu ({data['version']})  •  {data['date']}"
            )
            right_text = f"Strona {idx} / {total_pages}"
            page.insert_text(
                (38, PAGE_H - 20),
                left_text,
                fontname="segoeuif",
                fontsize=7.6,
                color=(0.39, 0.45, 0.55),
            )
            page.insert_text(
                (PAGE_W - 92, PAGE_H - 20),
                right_text,
                fontname="segoeuif",
                fontsize=7.6,
                color=(0.39, 0.45, 0.55),
            )

        doc.save(tmp_path, garbage=4, deflate=True)

    resolved_out = output_path.resolve()
    if snapshot_path is not None:
        resolved_snap = snapshot_path.resolve()
        resolved_snap.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(resolved_out, resolved_snap)

    return resolved_out


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate Pedro-Editor Polish progress PDF.")
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA_PATH)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT_PATH)
    parser.add_argument("--snapshot", type=Path, default=None)
    args = parser.parse_args()

    out = generate_pdf(args.data, args.output, args.snapshot)
    print(f"Generated: {out}")
    if args.snapshot:
        print(f"Snapshot:  {args.snapshot.resolve()}")


if __name__ == "__main__":
    main()
