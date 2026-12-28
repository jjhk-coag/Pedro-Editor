"""Generate an executive English PDF progress report from progress_data.json."""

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
DEFAULT_DATA_PATH = Path("reports/milestones/progress_data.json")
DEFAULT_OUTPUT_PATH = Path("reports/milestones/PROGRESS_REPORT.pdf")

STATUS_META: dict[str, tuple[str, str, str, str]] = {
    "done": ("DONE", "#14532D", "#DCFCE7", "#86EFAC"),
    "in_progress": ("IN PROGRESS", "#92400E", "#FEF3C7", "#FCD34D"),
    "not_started": ("NOT STARTED", "#475569", "#F1F5F9", "#CBD5E1"),
}

TEST_STATUS_META: dict[str, tuple[str, str, str]] = {
    "PASS": ("#14532D", "#DCFCE7", "#86EFAC"),
    "FAIL": ("#991B1B", "#FEE2E2", "#FCA5A5"),
    "UNTESTED": ("#475569", "#F1F5F9", "#CBD5E1"),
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

    test_rows: list[str] = []
    for entry in data.get("test_history", []):
        res = str(entry["result"]).upper()
        fg, bg, border = TEST_STATUS_META.get(res, TEST_STATUS_META["UNTESTED"])
        test_rows.append(
            f"""
            <tr>
              <td class="t-task">{esc(entry["task"])}</td>
              <td class="t-commit">{esc(entry["commit"])}</td>
              <td class="t-date">{esc(entry["date"])}</td>
              <td class="t-res">
                <span class="t-badge"
                      style="color:{fg}; background-color:{bg}; border:1px solid {border};">
                  {esc(res)}
                </span>
              </td>
              <td class="t-summary">{esc(entry["summary"])}</td>
            </tr>
            """
        )

    test_history_html = ""
    if test_rows:
        test_history_html = f"""
        <div class="stage-section">
          <div class="stage-header">Test History &amp; Regression Log</div>
          <table class="test-log">
            <thead>
              <tr>
                <th style="width:24%;">Task</th>
                <th style="width:12%;">Commit</th>
                <th style="width:13%;">Date</th>
                <th style="width:12%;">Result</th>
                <th style="width:39%;">Short Report</th>
              </tr>
            </thead>
            <tbody>
              {"".join(test_rows)}
            </tbody>
          </table>
        </div>
        """

    return f"""<!DOCTYPE html>
<html lang="en">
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
    margin-top: 10pt;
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
    margin-bottom: 5pt;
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
  table.test-log {{
    width: 100%;
    border-collapse: collapse;
    font-size: 7.8pt;
    margin-top: 2pt;
    border: 1px solid #CBD5E1;
  }}
  table.test-log th {{
    background-color: #F1F5F9;
    color: #334155;
    font-weight: 700;
    text-align: left;
    padding: 4pt 6pt;
    border-bottom: 1px solid #CBD5E1;
  }}
  table.test-log td {{
    padding: 4pt 6pt;
    border-bottom: 1px solid #E2E8F0;
    vertical-align: middle;
  }}
  .t-task {{ font-weight: 700; color: #0F172A; }}
  .t-commit {{ font-family: monospace; color: #1B365D; }}
  .t-date {{ color: #475569; }}
  .t-res {{ text-align: center; }}
  .t-badge {{
    display: inline-block;
    font-size: 6.8pt;
    font-weight: 700;
    padding: 1.5pt 4pt;
    border-radius: 2pt;
  }}
  .t-summary {{ color: #334155; }}
</style>
</head>
<body>
  <div class="banner">
    <div class="banner-title">{esc(data["project"].upper())} — PROJECT PROGRESS REPORT</div>
    <div class="banner-sub">
      {esc(data["milestone"])} &nbsp;|&nbsp; Version: <b>{esc(data["version"])}</b>
      &nbsp;|&nbsp; Date: {esc(data["date"])} &nbsp;|&nbsp; Git Tag: {esc(data["git_tag"])}
    </div>
  </div>

  <table class="kpi">
    <tr>
      <td style="width:20%;">
        <div class="kpi-num" style="color:#14532D;">{done} / {total}</div>
        <div class="kpi-label">Done</div>
      </td>
      <td style="width:20%;">
        <div class="kpi-num" style="color:#92400E;">{in_progress}</div>
        <div class="kpi-label">In Progress</div>
      </td>
      <td style="width:20%;">
        <div class="kpi-num" style="color:#475569;">{not_started}</div>
        <div class="kpi-label">Not Started</div>
      </td>
      <td style="width:40%;">
        <div class="kpi-num" style="color:#1B365D; font-size:9.2pt;">
          {esc(data["tests_summary"])}
        </div>
        <div class="kpi-label">Quality Gate</div>
      </td>
    </tr>
  </table>

  <div class="legend">
    <b>Status legend:</b>
    &nbsp; <span style="color:#14532D; font-weight:700;">■ DONE</span>
    — completed and verified by tests
    &nbsp; | &nbsp; <span style="color:#92400E; font-weight:700;">■ IN PROGRESS</span>
    — actively being implemented
    &nbsp; | &nbsp; <span style="color:#475569; font-weight:700;">■ NOT STARTED</span>
    — queued for upcoming milestones
    <br>
    The fixed 16-item task list repeats in every report. Subtasks are displayed only when work
    has actually been performed for a given item.
  </div>

  {"".join(stages_html)}

  {test_history_html}

  <div class="note">
    Auto-generated from <b>reports/milestones/progress_data.json</b>.
    Technical details, architecture decisions (ADRs), and commit history are maintained in
    <b>docs/ARCHITECTURE.md</b>, <b>docs/DECISIONS_LOG.md</b>, and
    <b>reports/milestones/MILESTONE_REPORT.md</b>.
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
                f"{data['project']}  •  Progress Report ({data['version']})  •  {data['date']}"
            )
            right_text = f"Page {idx} / {total_pages}"
            page.insert_text(
                (38, PAGE_H - 20),
                left_text,
                fontname="segoeuif",
                fontsize=7.6,
                color=(0.39, 0.45, 0.55),
            )
            page.insert_text(
                (PAGE_W - 84, PAGE_H - 20),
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
    parser = argparse.ArgumentParser(description="Generate Pedro-Editor English progress PDF.")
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
