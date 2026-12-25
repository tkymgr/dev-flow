"""Render GitHub copy from the accepted run artifacts, including older reports."""

import re


DISPLAY_EVIDENCE = "ブラウザ・実機での確認"

BACKTICKS = re.compile(r"`+")
INLINE_MARKER = re.compile(r"<!--|`+")
FENCE = re.compile(r" {0,3}(`{3,}|~{3,})(.*)")
INDENTED_CODE = re.compile(r" {4}| {0,3}\t")
SINGLE_LINE_BLOCK = re.compile(r" {0,3}(?:#{1,6}(?:[ \t]|$)|[|>])")
BLOCK_BOUNDARY = re.compile(
    r" {0,3}(?:<!--|(?:[-+*]|[0-9]{1,9}[.)])(?:[ \t]|$)"
    r"|(?:(?:=+|-+)[ \t]*|(?:\*[ \t]*){3,}|(?:-[ \t]*){3,}|(?:_[ \t]*){3,})$)"
)


def opening_fence(content):
    match = FENCE.fullmatch(content)
    if match and not (match[1][0] == "`" and "`" in match[2]):
        return match[1]
    return ""


def inline_code_end(contents, index, opening):
    """Find a matching backtick run without crossing a Markdown block boundary."""
    first = contents[index]
    width = opening.end() - opening.start()
    for closing in BACKTICKS.finditer(first, opening.end()):
        if closing.end() - closing.start() == width:
            return index, closing.end()
    if SINGLE_LINE_BLOCK.match(first):
        return None
    for next_index in range(index + 1, len(contents)):
        content = contents[next_index]
        if (not content.strip(" \t") or SINGLE_LINE_BLOCK.match(content) or BLOCK_BOUNDARY.match(content)
                or INDENTED_CODE.match(content) or opening_fence(content)):
            break
        for closing in BACKTICKS.finditer(content):
            if closing.end() - closing.start() == width:
                return next_index, closing.end()
    return None


def mask_comments(contents, index, in_comment, inline_end):
    """Mask comments and carry a resolved inline code span to its closing line."""
    content = contents[index]
    pos = 0
    if inline_end:
        end_index, pos = inline_end
        if index < end_index:
            return content, False, inline_end
    while True:
        if in_comment:
            end = content.find("-->", pos)
            if end < 0:
                return content[:pos] + " " * (len(content) - pos), True, None
            stop = end + 3
            content = content[:pos] + " " * (stop - pos) + content[stop:]
            pos = stop
            in_comment = False
            continue
        token = INLINE_MARKER.search(content, pos)
        if not token:
            return content, False, None
        if token[0] == "<!--":
            pos = token.start()
            in_comment = True
            continue
        end = inline_code_end(contents, index, token)
        if end and end[0] > index:
            return content, False, end
        pos = end[1] if end else token.end()


def mask_code_blocks(text):
    """Mask code blocks and HTML comments without moving Markdown offsets."""
    lines = []
    fence = ""
    in_comment = False
    inline_end = None
    source = text.splitlines(keepends=True)
    contents = [line.rstrip("\r\n") for line in source]
    for index, content in enumerate(contents):
        ending = source[index][len(content):]
        if fence:
            match = FENCE.fullmatch(content)
            if match and match[1].startswith(fence) and not match[2].strip(" \t"):
                fence = ""
        elif not in_comment and (marker := opening_fence(content)):
            fence = marker
        elif in_comment or not INDENTED_CODE.match(content):
            content, in_comment, inline_end = mask_comments(contents, index, in_comment, inline_end)
            lines.append(content + ending)
            continue
        lines.append(" " * len(content) + ending)
    return "".join(lines)


def section(text, title, level=2, *, outside_code=False):
    """Extract a numbered or plain section, optionally ignoring code lines as headings."""
    source = mask_code_blocks(text) if outside_code else text
    match = re.search(rf"^{'#' * level}[ \t]+(?:\d+[.．][ \t]*)?(?:{title})[ \t]*$", source, re.M)
    if not match:
        return ""
    boundary = re.compile(rf"^#{{1,{level}}}[ \t]+", re.M).search(source, match.end())
    # Keep a comment opened on the heading line when re-parsing the section.
    start = match.end()
    if outside_code:
        marker = text.find("<!--", match.start(), start)
        if marker >= 0:
            start = marker
    content = text[start:boundary.start() if boundary else len(text)]
    return content.strip("\r\n").rstrip() if outside_code else content.strip()


def test_results(report, version):
    if version >= 2:
        return section(report, "テスト結果", outside_code=True)
    return section(report, "テスト結果|検証結果")


def evidence_items(text, title):
    """Read list fields in order from the named subsection of a test report."""
    items = []
    for match in re.finditer(
        r"^[ \t]*-[ \t]+(?:\*\*([^*:：\n]+)\*\*|([^*:：\n]+))[ \t]*[:：][ \t]*([^\n]*)$",
        section(mask_code_blocks(text), re.escape(title), level=3), re.M,
    ):
        label = (match[1] or match[2]).strip()
        items.append((label, match[3].strip()))
    return items


def evidence_fields(text, title):
    fields = {}
    for label, value in evidence_items(text, title):
        fields.setdefault(label, []).append(value)
    return fields


def public_text(text, run):
    root = run["worktree"]
    if re.match(r"^(?:[a-zA-Z]:|\\\\)", root):
        for separator in ("/", "\\"):
            prefix = root.replace("\\", separator).replace("/", separator).rstrip(separator) + separator
            text = re.sub(re.escape(prefix), "", text, flags=re.I)
    else:
        text = text.replace(root.rstrip("/") + "/", "")
    windows = r"(?:[a-zA-Z]:[\\/]|\\\\[^\\\s]+\\)"
    text = re.sub(r"\[([^\]]+)\]\(" + windows + r"[^)]+\)", r"\1", text)
    text = re.sub(r"(?<![\w:/])" + windows + r"[^\s`）)]+", "ローカル資料", text)
    text = re.sub(r"\[([^\]]+)\]\((?:/Users/|/home/|/private/|/var/|/tmp/|\.ai-runs/)[^)]+\)", r"\1", text)
    text = re.sub(r"(?<![\w:/])(?:/Users/|/home/|/private/|/var/|/tmp/|\.ai-runs/)[^\s`）)]+",
                  "ローカル資料", text)
    return text.strip()


def heading(markdown):
    match = re.search(r"^#[ \t]+(.+)$", markdown, re.M)
    return re.sub(r"^(?:\[NNN\]|\d{3})\s+", "", match[1].strip()) if match else ""


def render(folder, run, files, subject, title=None, body=None, existing=None):
    def report(role):
        name = run["artifacts"].get(role)
        return (folder / name).read_text(encoding='utf-8').strip() if name else ""

    plan = report("planner")
    if not plan:
        raise ValueError("Planner instruction is missing. Restore the accepted Planner report.")
    request = (folder / "request.md").read_text(encoding='utf-8')
    issue_title = heading(plan) or heading(request) or subject
    issue = plan
    if run.get("difficulty") and not re.search(r"^難易度[：:]", plan, re.M):
        issue += f"\n\n難易度は「{run['difficulty']}」です。"
    if body is None:
        builder = report("builder")
        reviewer = report("reviewer")
        prep = report("commit-prep")
        version = run.get("quality_version", 1)
        tests = test_results(prep, version)
        if version < 2:
            tests = tests or test_results(builder, version)
            if not tests:
                tests = next((line for line in prep.splitlines() if line.startswith(("検証結果：", "検証結果:"))), "")
            tests = tests or builder
        checks = section(plan, ".*実機.*確認.*|動作確認.*") or section(request, ".*実機.*確認.*|動作確認.*")
        review = section(reviewer, "判定") or reviewer.split("\n\n")[0]
        findings = section(reviewer, "指摘事項")
        impact = section(prep, "影響範囲と互換性|影響範囲") or section(builder, "影響範囲と互換性|影響範囲")
        cases = section(prep, "テストケースと期待結果") or test_cases(plan)
        evidence = section(reviewer, "確認根拠") or section(reviewer, "テスト評価")
        if run.get("quality_version"):
            checks = section(prep, "実機確認") or checks
            cases = section(prep, "テストケースと期待結果")
            if not re.search(r"^\s*[-*] \[[ xX]\]", checks, re.M):
                checks = ""
        if not re.search(r"^## ", reviewer, re.M):
            # Early runs stored review evidence as paragraphs following the verdict.
            paragraphs = reviewer.split("\n\n")[1:]
            rationale = []
            for paragraph in paragraphs:
                if any(f"`{path.split('/')[-1]}`" in paragraph for path in files):
                    # Line references in earlier reviews can point to comments or move on rebase.
                    text = re.sub(r"の[0-9]+行目(?:以降)?で", "で", paragraph)
                    text = re.sub(r"の[0-9]+行目以降に", "に", text)
                    text = re.sub(r"[0-9]+行目の[ ]*", "", text)
                    rationale.append(re.sub(r"[0-9]+行目で ", "", text))
            if rationale:
                impact = impact or rationale[0]
                evidence = evidence or "\n\n".join(rationale[1:])
        if version >= 2:
            display = evidence_fields(tests, DISPLAY_EVIDENCE)
            if display.get("状態") == ["未実施"] or re.search(r"^[ \t]*[-*] \[ \]", checks, re.M):
                references = "「テスト」と「動作確認（人間担当）」" if checks else "「テスト」"
                note = f"実表示の未確認項目については{references}を参照してください。"
                impact = "\n\n".join(filter(None, (impact, note)))
        background = section(prep, "変更の背景") or section(plan, "背景|変更の背景")
        if not background and existing is not None:
            overview = section(plan, "概要")
            cause = re.search(r"^### (?:コード上の原因|背景)[ \t]*\n(.*?)(?=^### |\Z)", overview, re.M | re.S)
            if cause:
                background = cause[1].strip()
        parts = [
            ("概要", section(report("intake"), "依頼要約") or section(plan, "概要") or issue_title),
            ("変更の背景", background),
            ("採用方針", section(plan, "採用方針")),
            ("実装内容", section(builder, "実装内容") or section(plan, "実装指示|実装内容")),
            ("影響範囲と互換性", impact),
            ("変更ファイル", "\n".join(f"- `{path}`" for path in files)),
            ("テスト", tests),
            ("テストケースと期待結果", cases),
            ("レビュー判定", "\n\n".join(filter(None, (review, findings, evidence)))),
            ("動作確認（人間担当）", checks),
        ]
        body = "\n\n".join(f"## {label}\n\n{content}" for label, content in parts if content)
        if existing is not None:
            body = refresh_body(existing, public_text(body, run), public_text(evidence, run))
    return dict(issue_title=public_text(issue_title, run),
                issue_body=public_text(issue, run) + f"\n\n<!-- dev-flow:{run['id']} -->",
                title=public_text(title if title is not None else issue_title, run),
                body=body if existing is not None else public_text(body, run))


def refresh_body(existing, generated, details):
    """Enrich an existing PR while keeping authored sections and checkbox state."""
    additions = [
        ("変更の背景", "背景|変更の背景|変更前の課題", "採用方針|実装内容|変更ファイル|テスト"),
        ("影響範囲と互換性", "影響範囲.*", "テスト"),
        ("テストケースと期待結果", "テストケース.*", "独立レビュー|レビュー判定"),
        ("レビューの根拠", "レビューの根拠", ".*実機確認|動作確認"),
    ]
    for label, aliases, anchor in additions:
        content = details if label == "レビューの根拠" else section(generated, label)
        if not content or content in existing or section(existing, aliases):
            continue
        boundary = re.search(rf"^## (?:{anchor})", existing, re.M) or re.search(r"^Closes #", existing, re.M)
        index = boundary.start() if boundary else len(existing)
        heading_text = "変更前の課題" if label == "変更の背景" else label
        existing = existing[:index].rstrip() + f"\n\n## {heading_text}\n\n{content}\n\n" + existing[index:]
    return existing.strip()


def test_cases(plan):
    strategy = section(plan, "テスト方針")
    tables = []
    for block in re.split(r"\n\s*\n", strategy):
        if block.startswith("|") and "期待" in block.splitlines()[0]:
            tables.append(block)
    return "\n\n".join(tables)
