"""Enforce the handoff contract before advancing a development run."""

import re

from publication import (DISPLAY_EVIDENCE, evidence_fields, evidence_items, heading, mask_code_blocks,
                         public_text, section, test_results)


BASELINE_EVIDENCE = "変更前の確認"
AFTER_EVIDENCE = "変更後の自動テスト"
EVIDENCE_FIELDS = {
    BASELINE_EVIDENCE: ("対象", "コマンド", "結果"),
    AFTER_EVIDENCE: ("対象", "コマンド", "結果"),
    "ソース比較": ("比較元", "対象", "結果"),
    DISPLAY_EVIDENCE: ("対象", "結果"),
}
EVIDENCE_SECTIONS = (*EVIDENCE_FIELDS, "未確認事項")


REQUIRED = {
    "intake": ("依頼要約", "目的", "対象範囲", "不明点"),
    "planner": ("概要", "対象ファイル", "対象外", "採用方針", "実装指示", "完了条件",
                "テスト方針", "検証手順", "Reviewer 判定観点", "停止条件"),
    "builder": ("変更ファイル", "実装内容", "テストコード変更", "テスト結果", "未確認事項"),
    "reviewer": ("判定", "指摘事項", "スコープ外変更", "テスト評価", "確認根拠", "未確認事項"),
    "commit-prep": ("コミット対象ファイル", "対象外差分", "テストコード差分確認", "コミットメッセージ案",
                    "変更の背景", "影響範囲と互換性", "テスト結果", "テストケースと期待結果", "実機確認"),
}


def instructions(role, version=1):
    if role not in REQUIRED:
        return ""
    headings = "、".join(f"「## {name}」" for name in REQUIRED[role])
    prompt = (f"完了・承認時に report に必要な独立した見出しは {headings}。"
              "見出し名はこの表記を使い、番号の付加は可。各節に具体的な本文を書く。"
              "該当なしの場合はその理由を書く。停止・要修正時は根拠と次の対応を優先する。")
    if version >= 2:
        if role == "commit-prep":
            prompt += ("\n「## テスト結果」の本文には {{BUILDER_TESTS}} の一行だけを書く。"
                       "制御側が Builder の「### 変更前の確認」「### 変更後の自動テスト」を含む原文を挿入する。追加検証は独立した「## 追加検証」に書く。"
                       "必ず「## テストケースと期待結果」を独立した節として記載する。")
        elif role == "builder":
            fields = "、".join(f"「### {title}」（{'・'.join(labels)}）" for title, labels in EVIDENCE_FIELDS.items())
            prompt += (
                f"\n「## テスト結果」に {fields} と「### 未確認事項」を置く。"
                "見出しと必須項目はコードブロックの外に書く。"
                "必須項目の箇条書きは行頭の空白を3スペースまでとする。"
                "前の4区分には「- 状態: 実施」のように状態を1行書く。状態は実施・未実施・対象外。"
                "失敗したテストも実行していれば実施とする。実施の場合は括弧内の項目を"
                "「- ラベル: 値」の形式で1行ずつ書き、複数のコマンドや結果は行を繰り返す。"
                "未実施・対象外の場合は「- 理由: 理由」を書く。"
                "変更前の対象には基準コミットの識別子とテスト対象を含める。"
                "小見出しの未確認事項には本文を書き、該当がなければ「なし」と書く。"
            )
        elif role == "planner":
            prompt += "\n「テスト方針」で変更前、変更後の自動テスト、ソース比較、ブラウザ・実機の各確認と未確認の見込みを分けて計画する。"
        elif role == "reviewer":
            prompt += "\n承認の場合は「## 判定」の直下を「承認。」で始める。「テスト評価」で変更前後の自動テスト、ソース比較、ブラウザ・実機確認、未確認事項の証跡を照合する。"
    return prompt


def has_content(value):
    return bool(value) and not re.fullmatch(r"[-*\s]*|(?:TODO|TBD|未記入|<[^>]+>)", value, re.I)


def missing_evidence(tests):
    tests = mask_code_blocks(tests)
    missing = []
    for title in EVIDENCE_SECTIONS:
        if not has_content(section(tests, title, level=3)):
            missing.append(title)
            continue
        if title not in EVIDENCE_FIELDS:
            continue
        fields = evidence_fields(tests, title)
        states = fields.get("状態", [])
        if states == ["実施"]:
            required = EVIDENCE_FIELDS[title]
        elif states in (["未実施"], ["対象外"]):
            required = ("理由",)
        else:
            missing.append(f"{title}の状態（実施・未実施・対象外）")
            continue
        for label in required:
            values = fields.get(label, [])
            if not values or not all(has_content(value) for value in values):
                missing.append(f"{title}の{label}")
    return missing


def missing_handoff_evidence(source, destination, run):
    """Check that each executed test's ordered evidence survives the handoff."""
    def normalized_items(items, labels):
        for label, value in items:
            if label in labels:
                yield label, " ".join(public_text(value, run).split())

    missing = []
    for title in (BASELINE_EVIDENCE, AFTER_EVIDENCE):
        expected = evidence_items(source, title)
        if [value for label, value in expected if label == "状態"] != ["実施"]:
            continue
        actual = evidence_items(destination, title)
        if [value for label, value in actual if label == "状態"] != ["実施"]:
            missing.append(f"{title}の状態「実施」")
            continue
        # Each membership check consumes the destination through the next match.
        labels = EVIDENCE_FIELDS[title]
        retained = normalized_items(actual, labels)
        for label, value in normalized_items(expected, labels):
            if (label, value) not in retained:
                missing.append(f"{title}の{label}（不足内容 {value}。順序と重複行を保持してください）")
                break
    return missing


def missing_publication_evidence(body, prep, run):
    tests = section(body, "テスト", outside_code=True)
    missing = missing_evidence(tests)
    missing.extend(missing_handoff_evidence(test_results(prep, run["quality_version"]), tests, run))
    return [f"テストの{name}" for name in missing]


def validate(role, text, verdict=None, version=1):
    if verdict in ("stop", "fix"):
        return
    missing = []
    for name in REQUIRED[role]:
        if version >= 2 and name == "テスト結果":
            value = test_results(text, version)
            missing.extend(missing_evidence(value))
        else:
            value = section(text, re.escape(name))
        if not has_content(value):
            missing.append(name)
    if role == "planner" and not heading(text):
        missing.append("H1 タイトル")
    if role == "commit-prep":
        title = section(text, "コミットメッセージ案")
        if title and not re.search(r"[ぁ-んァ-ヶ一-龯]", title):
            missing.append("日本語のコミット件名")
    if role == "reviewer" and verdict == "approve":
        if not re.match(r"^(?:\*\*)?承認(?:\*\*|[。\s]|$)", section(text, "判定")):
            missing.append("承認判定との整合")
    if missing:
        raise ValueError(f"{role} の報告を修正してください。不足項目 " + "、".join(missing))


def validate_handoff(folder, run, role, report):
    """Cross-check later reports against the accepted plan and review."""
    if role not in ("planner", "commit-prep"):
        return
    request = (folder / "request.md").read_text(encoding='utf-8')
    plan = report if role == "planner" else (folder / run["artifacts"]["planner"]).read_text(encoding='utf-8')
    checks = section(request, ".*実機.*確認.*|動作確認.*")
    if role == "commit-prep":
        checks += "\n" + section(plan, ".*実機.*確認.*|動作確認.*")
    if re.search(r"^\s*[-*] \[[ xX]\]", checks, re.M):
        actual = section(report, ".*実機.*確認.*|動作確認.*")
        if not re.search(r"^\s*[-*] \[[ xX]\]", actual, re.M):
            raise ValueError("実機確認の必須項目をチェックボックスで引き継いでください。")

    version = run.get("quality_version", 1)
    if role == "commit-prep" and version >= 2:
        builder = (folder / run["artifacts"]["builder"]).read_text(encoding='utf-8')
        missing = missing_handoff_evidence(test_results(builder, version), test_results(report, version), run)
        if missing:
            raise ValueError("Builder の証跡を引き継いでください。不足項目 " + "、".join(missing))


def validate_publication(folder, run, files, copy):
    """Validate first-time automatic publication against the final approved artifacts."""
    if run["phase"] not in ("awaiting-commit", "committing", "awaiting-publish", "publishing"):
        return
    version = run.get("quality_version", 1)
    for role in REQUIRED:
        report = (folder / run["artifacts"][role]).read_text(encoding='utf-8')
        validate(role, report, "approve" if role == "reviewer" else None, version)
        validate_handoff(folder, run, role, report)
    body = copy["body"]
    if not re.search(r"[ぁ-んァ-ヶ一-龯]", copy["title"]):
        raise ValueError("日本語の PR タイトルを指定してください。")
    missing = [name for name in ("概要", "変更の背景", "採用方針", "実装内容", "影響範囲と互換性",
                                 "変更ファイル", "テスト", "テストケースと期待結果", "レビュー判定")
               if not section(body, name)]
    prep = (folder / run["artifacts"]["commit-prep"]).read_text(encoding='utf-8')
    checks = section(prep, "実機確認")
    if re.search(r"^\s*[-*] \[[ xX]\]", checks, re.M) and not section(body, "動作確認（人間担当）"):
        missing.append("動作確認（人間担当）")
    if version >= 2:
        missing.extend(missing_publication_evidence(body, prep, run))
    file_list = section(body, "変更ファイル")
    missing.extend(path for path in files if f"`{path}`" not in file_list)
    if missing:
        raise ValueError("PR 本文に必要な項目がありません。" + "、".join(missing))


def assemble_report(folder, run, role, decision, report):
    """Normalize automated reports only. Keep the model's original response on disk."""
    if role == "reviewer" and decision == "approve" and report.startswith("承認。"):
        # Move an explicit verdict, never infer one from the structured decision alone.
        body = section(report, "判定", outside_code=True)
        if body and not re.search(r"承認|要修正|停止|却下|差し戻し|保留|見送り", body):
            match = re.search(r"^##[ \t]+判定[ \t]*$", mask_code_blocks(report), re.M)
            if match:
                return (report[3:match.end()].strip() + "\n承認。" + report[match.end():]).strip()
    if role != "commit-prep" or decision != "complete" or run.get("quality_version", 1) < 2:
        return report
    builder = (folder / run["artifacts"]["builder"]).read_text(encoding="utf-8")
    source = test_results(builder, run["quality_version"])
    if not source or missing_evidence(source):
        raise RuntimeError("Builder の検証記録が不完全です。原本を確認してください。")
    masked = mask_code_blocks(report)
    headers = list(re.finditer(r"^##[ \t]+(?:\d+[.．][ \t]*)?テスト結果[ \t]*$", masked, re.M))
    if len(headers) > 1:
        raise ValueError("「## テスト結果」は一つだけにしてください。")
    if not headers:
        return report + "\n\n## テスト結果\n" + source
    start = headers[0].end()
    boundary = re.compile(r"^#{1,2}[ \t]+", re.M).search(masked, start)
    end = boundary.start() if boundary else len(report)
    extra = report[start:end].strip()
    # Older prompts may include a copy. Preserve additional observations separately.
    if extra and extra not in (source, "{{BUILDER_TESTS}}"):
        source += "\n\n### Commit Prep の補足（Builder 原文とは別記）\n" + extra
    return (report[:start] + "\n" + source + "\n\n" + report[end:]).strip()
