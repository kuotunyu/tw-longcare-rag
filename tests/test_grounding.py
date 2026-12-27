"""Phase 3：grounding.py 分句 splitter 與 judge 純函式測試（不打模型）。"""

import json

import pytest

from twlongcare.grounding import (
    GroundingResult,
    REFUSAL_FINAL_TEXT,
    REFUSAL_RERANK_THRESHOLD,
    SentenceVerdict,
    _is_substantive,
    apply_grounding,
    log_grounding,
    should_refuse_before_generation,
    split_sentences,
)
from twlongcare.observability import redact_pii
from twlongcare.retriever import RetrievedChunk


# ---------- 案例一：列舉（項次不應被誤判為句界） ----------

def test_split_enumeration_each_item_is_one_sentence() -> None:
    text = (
        "六十五歲以上或因原住民身分為五十五歲以上者，且符合下列任一條件：\n"
        "一、領有身心障礙證明。\n"
        "二、罹患失智症。\n"
        "三、評估期間符合急性後期整合照護計畫之收案對象。"
    )
    sentences = split_sentences(text)
    assert sentences == [
        "六十五歲以上或因原住民身分為五十五歲以上者，且符合下列任一條件：",
        "一、領有身心障礙證明。",
        "二、罹患失智症。",
        "三、評估期間符合急性後期整合照護計畫之收案對象。",
    ]


def test_split_enumeration_ascii_numbering_not_treated_as_sentence_end() -> None:
    """「1.」用半形句點，不是句尾標點，不該在此處切分。"""
    text = "1. 年滿六十五歲。但具原住民身分者，為五十五歲以上。"
    sentences = split_sentences(text)
    assert sentences == [
        "1. 年滿六十五歲。",
        "但具原住民身分者，為五十五歲以上。",
    ]


# ---------- 案例二：引號/括號內的句尾標點不切分 ----------

def test_split_skips_period_inside_quotes() -> None:
    text = "機構應標示「禁止使用。」等字樣於明顯處，違者依規定處罰緩鍰。"
    sentences = split_sentences(text)
    assert sentences == [text]  # 引號內的句號不切，整句只有一句


def test_split_skips_period_inside_parens() -> None:
    text = "應檢附切結書（格式如附表一。內容不得虛偽）並送主管機關審核之。"
    sentences = split_sentences(text)
    assert sentences == [text]


def test_unbalanced_close_bracket_does_not_make_depth_negative() -> None:
    """多餘的右括號不能讓 depth 變負：若 depth 從 -1 起算，後面正常的「」
    開合只會回到 0，會讓引號內的句號被誤判為在括號外而切開。"""
    text = "）多餘右括號開場之後出現「內含句號。」的正常引號才真正結束。"
    sentences = split_sentences(text)
    # 全文只有一個句尾標點（結尾的。），引號內的。不該造成切分
    assert sentences == [text]


# ---------- 案例三：句尾 citation 併回前句 ----------

def test_citation_tail_with_extra_period_merges_back() -> None:
    """實測真實案例格式：句號 + 方括號 + 多餘句號。"""
    text = "補助基準由中央主管機關訂定。[老人福利法 §15]。"
    sentences = split_sentences(text)
    assert sentences == ["補助基準由中央主管機關訂定。[老人福利法 §15]。"]


def test_multiple_citations_before_period_merge_back() -> None:
    text = "額度調整為附表二規定的百分之三十 [長期照顧服務申請及給付辦法 §10]。"
    sentences = split_sentences(text)
    assert sentences == [text]


def test_multiple_bracket_citations_no_trailing_period_merge_back() -> None:
    """引用前的多餘空白併回時會正規化掉（不影響後續 judge 判讀）。"""
    text = "可能有補助，但須經評估且符合資格才能決定是否給付。 [長期照顧服務法 §8][給付辦法 §2]"
    sentences = split_sentences(text)
    assert sentences == [
        "可能有補助，但須經評估且符合資格才能決定是否給付。[長期照顧服務法 §8][給付辦法 §2]"
    ]


def test_citation_does_not_merge_across_paragraph_boundary() -> None:
    """引用只併回同段落內的前一句，不會跨段落誤吃（真實生成的多段落格式）。"""
    text = (
        "第一段第一句話內容足夠長。[甲法 §1]\n"
        "第二段第一句話內容也足夠長。[乙法 §2]"
    )
    sentences = split_sentences(text)
    assert sentences == [
        "第一段第一句話內容足夠長。[甲法 §1]",
        "第二段第一句話內容也足夠長。[乙法 §2]",
    ]


# ---------- 過濾規則 ----------

def test_standalone_acknowledgement_filtered() -> None:
    assert split_sentences("是的。\n這句話的長度足夠被保留下來測試。") == [
        "這句話的長度足夠被保留下來測試。"
    ]


def test_short_claims_are_checked_but_citations_alone_are_not() -> None:
    assert not _is_substantive("[長期照顧服務申請及給付辦法 §12]。")
    assert _is_substantive("補助多。[長期照顧服務申請及給付辦法 §12]")
    assert _is_substantive("補助金額很充分。[長期照顧服務申請及給付辦法 §12]")


def test_refusal_sentence_filtered() -> None:
    text = "查無明確法源。建議您撥打 1966 長照服務專線洽詢。"
    assert split_sentences(text) == []


def test_referral_hotline_sentence_filtered_but_content_kept() -> None:
    text = (
        "喘息服務額度每年給付一次。[長期照顧服務申請及給付辦法 §12]\n"
        "若您需要確認天數細節，建議您可以撥打 1966 長照服務專線洽詢。"
    )
    sentences = split_sentences(text)
    assert sentences == ["喘息服務額度每年給付一次。[長期照顧服務申請及給付辦法 §12]"]


def test_pure_punctuation_paragraph_filtered() -> None:
    assert split_sentences("============================================================") == []


def test_empty_and_whitespace_input() -> None:
    assert split_sentences("") == []
    assert split_sentences("\n\n   \n") == []


# ---------- apply_grounding（不打模型，直接注入 judge 結果驗證重組邏輯） ----------

class _FakeModel:
    """回傳固定 JSON 判定，驗證 apply_grounding 的重組/過濾邏輯不依賴真實模型。"""

    def __init__(self, verdict_json: str) -> None:
        self._verdict_json = verdict_json

    def invoke(self, _messages):
        class _Reply:
            content = self._verdict_json  # noqa: RUF012

        return _Reply()


_FAKE_ARTICLES = [
    ("甲法", "1", "甲法第一條內容"),
    ("乙法", "2", "乙法第二條內容"),
    ("丙法", "3", "丙法第三條內容"),
]


@pytest.mark.parametrize("condition", [
    "不得重複請領。[甲法 §1]",
    "不得併用。",
    "額度依附表規定，細節建議撥打 1966 洽詢。[甲法 §1]",
    "查無明確法源，但本項仍受限制。[甲法 §1]",
])
def test_short_or_mixed_claims_require_a_verdict(monkeypatch, condition):
    import twlongcare.grounding as g

    monkeypatch.setattr(g, "dedup_articles", lambda *_: _FAKE_ARTICLES)
    first = "申請人得提出申請。[甲法 §1]"
    text = first + "\n" + condition
    model = _FakeModel('[{"index":1,"supported":true,"context_no":1},'
                       '{"index":2,"supported":true,"context_no":1}]')
    kept = apply_grounding(text, [], None, model)
    assert kept.final_text == text
    assert [v.sentence for v in kept.verdicts] == [first, condition]

    missing = _FakeModel('[{"index":1,"supported":true,"context_no":1}]')
    result = apply_grounding(text, [], None, missing)
    assert result.final_text == first
    assert result.removed_count == 1
    assert not result.verdicts[1].supported


def test_apply_grounding_removes_unsupported_and_keeps_paragraph_shape(monkeypatch) -> None:
    import twlongcare.grounding as g

    monkeypatch.setattr(g, "dedup_articles", lambda *_a, **_k: _FAKE_ARTICLES)

    text = (
        "第一段第一句內容足夠長且正確。[甲法 §1]\n"
        "第二段第一句內容捏造亂講一通。[乙法 §2]\n第二段第二句正確且保留。[丙法 §3]"
    )
    fake_verdicts = (
        '[{"index":1,"supported":true,"context_no":1,"reason":"ok"},'
        '{"index":2,"supported":false,"context_no":null,"reason":"條文未提及"},'
        '{"index":3,"supported":true,"context_no":3,"reason":"ok"}]'
    )
    model = _FakeModel(fake_verdicts)

    result = apply_grounding(text, retrieved=[], lookup=None, model=model)

    assert isinstance(result, GroundingResult)
    assert result.removed_count == 1
    assert "捏造亂講" not in result.final_text
    assert "第一段第一句內容足夠長且正確" in result.final_text
    assert "第二段第二句正確且保留" in result.final_text
    # 段落結構保留：第一段與第二段殘留內容以換行分隔
    assert result.final_text.count("\n") == 1


def test_apply_grounding_all_unsupported_falls_back_to_refusal(monkeypatch) -> None:
    import twlongcare.grounding as g

    monkeypatch.setattr(g, "dedup_articles", lambda *_a, **_k: _FAKE_ARTICLES)

    text = "整句都被判定不支持的內容足夠長。[甲法 §1]"
    model = _FakeModel(
        '[{"index":1,"supported":false,"context_no":null,"reason":"查無支持"}]'
    )
    result = apply_grounding(text, retrieved=[], lookup=None, model=model)
    assert result.final_text == REFUSAL_FINAL_TEXT
    assert result.removed_count == 1


def test_apply_grounding_context_no_out_of_range_treated_as_unsupported(monkeypatch) -> None:
    """judge 若填了不存在的 context_no（超出參考條文編號範圍），視為不支持
    而非硬解出錯——防止指到不存在條文卻被當成有效引用放行。"""
    import twlongcare.grounding as g

    monkeypatch.setattr(g, "dedup_articles", lambda *_a, **_k: _FAKE_ARTICLES)

    text = "這句話宣稱有支持但編號其實超出範圍不存在。[某法 §99]"
    model = _FakeModel(
        '[{"index":1,"supported":true,"context_no":99,"reason":"（模型誤指）"}]'
    )
    result = apply_grounding(text, retrieved=[], lookup=None, model=model)
    assert result.final_text == REFUSAL_FINAL_TEXT
    assert result.removed_count == 1


@pytest.mark.parametrize("item", [
    {"index": 1, "supported": "false", "context_no": 1},
    {"index": 1, "supported": 1, "context_no": 1},
    {"index": 1, "supported": True, "context_no": 0},
    {"index": 1, "supported": True, "context_no": -1},
    {"index": 1, "supported": True, "context_no": 1.4},
    {"index": 1, "supported": True, "context_no": True},
    {"index": 1, "supported": True, "context_no": "1"},
    {"index": 1, "supported": True},
    {"index": True, "supported": True, "context_no": 1},
    {"index": "1", "supported": True, "context_no": 1},
    {"index": 1.4, "supported": True, "context_no": 1},
    {"index": None, "supported": True, "context_no": 1},
    {"index": 1, "supported": True, "context_no": float("inf")},
    1,
    None,
])
def test_invalid_judge_fields_do_not_support_a_sentence(monkeypatch, item):
    import twlongcare.grounding as g

    monkeypatch.setattr(g, "dedup_articles", lambda *_: _FAKE_ARTICLES)
    result = apply_grounding(
        "這是一句需要核對來源的完整敘述。", [], None, _FakeModel(json.dumps([item]))
    )
    assert result.final_text == REFUSAL_FINAL_TEXT
    assert result.removed_count == 1
    assert result.verdicts[0].article_no is None


@pytest.mark.parametrize("duplicate", [False, True])
def test_ambiguous_or_missing_index_only_removes_that_sentence(monkeypatch, duplicate):
    import twlongcare.grounding as g

    monkeypatch.setattr(g, "dedup_articles", lambda *_: _FAKE_ARTICLES)
    first = "第一句沒有唯一有效的判定。"
    second = "第二句有唯一的判定和來源。"
    items = [{"index": 2, "supported": True, "context_no": 3}]
    if duplicate:
        items.extend([
            {"index": 1, "supported": False, "context_no": None},
            {"index": 1, "supported": True, "context_no": 1},
        ])
    result = apply_grounding(first + second, [], None, _FakeModel(json.dumps(items)))
    assert result.final_text == second
    assert result.removed_count == 1
    assert [v.article_no for v in result.verdicts] == [None, "丙法 §3"]


def _rc(rerank_score: float | None) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id="X-1", text="…", law_name="測試法", pcode="X", article_no="1",
        chapter="", url="", parent_id="X-1", part=0, rrf_score=0.1,
        rerank_score=rerank_score,
    )


def test_refuse_before_generation_empty_retrieval() -> None:
    assert should_refuse_before_generation([]) is True


def test_refuse_before_generation_below_threshold() -> None:
    assert should_refuse_before_generation([_rc(REFUSAL_RERANK_THRESHOLD - 0.001)]) is True


def test_refuse_before_generation_above_threshold() -> None:
    assert should_refuse_before_generation([_rc(REFUSAL_RERANK_THRESHOLD + 0.001)]) is False


def test_refuse_before_generation_no_rerank_score_skips_rule() -> None:
    """--no-rerank 模式沒有 rerank_score，不套用此規則（交給 grounding 事後查核）。"""
    assert should_refuse_before_generation([_rc(None)]) is False


def test_apply_grounding_missing_verdict_index_defaults_unsupported() -> None:
    """judge 漏判某句時，保守視為不支持而非預設通過（避免放行未查核的幻覺）。"""
    text = "這句話沒有出現在 judge 回覆的索引清單裡足夠長。[甲法 §1]"
    model = _FakeModel("[]")
    result = apply_grounding(text, retrieved=[], lookup=None, model=model)
    assert result.removed_count == 1
    assert result.final_text == REFUSAL_FINAL_TEXT


# ---------- 查核紀錄的去識別化 ----------

def test_redact_pii_handles_values_next_to_chinese_characters() -> None:
    """中文與英數字相連、沒有空格時也要遮蔽；一般金額與日期不受影響。"""
    text = redact_pii("我的信箱是test@example.com，電話0912-345-678，身分證A123456789")
    assert text == "我的信箱是[EMAIL]，電話[PHONE]，身分證[NATIONAL_ID]"
    kept = "每月10020元，2026-12-22 起適用第8-1條，府社長字第11300123456號"
    assert redact_pii(kept) == kept


def test_log_grounding_redacts_common_identifiers(tmp_path) -> None:
    """查核紀錄與 trace 同樣去識別化，問題、回答與逐句內容都不留原文。"""
    pii = "A123456789、0912345678、test@example.com"
    log_path = tmp_path / "grounding" / "fake.jsonl"
    log_grounding(
        log_path,
        f"我的資料是 {pii}，可以申請嗎？",
        "fake",
        GroundingResult(
            original_text=f"原始回答提到 {pii}。",
            final_text=f"最終回答提到 {pii}。",
            verdicts=[SentenceVerdict(f"這句提到 {pii}。", True, "甲法 §1", f"理由提到 {pii}")],
        ),
    )

    line = log_path.read_text(encoding="utf-8")
    for raw in pii.split("、"):
        assert raw not in line
    record = json.loads(line)
    masked = "[NATIONAL_ID]、[PHONE]、[EMAIL]"
    assert record["question"] == f"我的資料是 {masked}，可以申請嗎？"
    assert record["original_text"] == f"原始回答提到 {masked}。"
    assert record["final_text"] == f"最終回答提到 {masked}。"
    assert record["verdicts"] == [
        {
            "sentence": f"這句提到 {masked}。",
            "supported": True,
            "article_no": "甲法 §1",
            "reason": f"理由提到 {masked}",
        }
    ]
