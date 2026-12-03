"""解释层：grounding 校验（黄金样例 3–8）与降级。"""

from __future__ import annotations

import pytest

from app.domain.graph.query import GraphQuery
from app.domain.rules import evaluate
from app.service import explain as ex
from tests.conftest import A, B, C

ON_DATE = "2026-03-02"


def _clean_facts(store):
    g = GraphQuery(store)
    return g, ex.build_facts(g, "2025-2026-2", g.student_profile(B), evaluate(g, ["offering:DS-01"], B, ON_DATE), g.passed_courses(B))


class FakeLlm:
    """按顺序吐预设文本的假模型；raise_exc=True 模拟模型不可用。"""

    def __init__(self, replies, raise_exc=False):
        self.replies, self.raise_exc, self.calls = list(replies), raise_exc, 0

    def chat(self, system, user, timeout_s=None, json_mode=False):
        self.calls += 1
        if self.raise_exc:
            from app.common.errors import ModelUnavailable
            raise ModelUnavailable("模拟不可用")
        return self.replies.pop(0)


# ---------- 代码侧确定性 grounding ----------
def test_promise_phrase_is_rejected(store):
    g, facts = _clean_facts(store)
    ok, reasons = ex.verify_grounding("原因：数据结构要求先修程序设计基础。\n建议：已帮你放开。", facts, [], g.all_course_names())
    assert not ok and any("已帮你" in r for r in reasons)


def test_course_not_in_facts_is_rejected(store):
    # 黄金样例 6：事实中无该课程 -> 不得提及该课程名
    g, facts = _clean_facts(store)
    text = ex.render_template(facts) + " 编译原理也可以。"
    universe = g.all_course_names() | {"编译原理"}  # 全库有、事实里没有的课程
    ok, reasons = ex.verify_grounding(text, facts, [], universe)
    assert not ok and any("事实里没有的课程「编译原理」" in r for r in reasons)


def test_unknown_offering_and_clause_rejected(store):
    g, facts = _clean_facts(store)
    ok, reasons = ex.verify_grounding("原因：xx。\n依据：2024-CS-9.9.9。\n建议：改选 ZZ-99。待确认：x", facts, [], g.all_course_names())
    assert not ok and any("不存在的开课班" in r for r in reasons) and any("未给出的条款" in r for r in reasons)


def test_pending_fields_must_be_written(store):
    g, facts = _clean_facts(store)
    ok, reasons = ex.verify_grounding("原因：数据结构要求先修程序设计基础。\n依据：2024-CS-3.2.1。\n建议：请咨询辅导员。", facts, [], g.all_course_names())
    assert not ok and "未标明待确认字段" in reasons


def test_hedging_words_rejected(store):
    g, facts = _clean_facts(store)
    ok, _ = ex.verify_grounding("原因：我认为你可能缺先修。待确认：重修记录是否计入", facts, [], g.all_course_names())
    assert not ok


def test_template_always_passes_grounding(store):
    g, facts = _clean_facts(store)
    text = ex.render_template(facts, [])
    ok, reasons = ex.verify_grounding(text, facts, [], g.all_course_names())
    assert ok, reasons


# ---------- 降级链路 ----------
def test_no_model_uses_template(store):
    g, facts = _clean_facts(store)
    text, source = ex.build_explanation(None, facts, [], g.all_course_names())
    assert source == "template" and text == ex.render_template(facts, [])


def test_model_unavailable_falls_back(store):
    g, facts = _clean_facts(store)
    text, source = ex.build_explanation(FakeLlm([], raise_exc=True), facts, [], g.all_course_names())
    assert source == "template" and text.startswith("原因：")


def test_hallucinated_output_is_discarded(store):
    g, facts = _clean_facts(store)
    text, source = ex.build_explanation(FakeLlm(["原因：我帮你处理好了。"]), facts, [], g.all_course_names())
    assert source == "template" and "帮你" not in text


def test_model_text_passing_grounding_is_used(store):
    g, facts = _clean_facts(store)
    good = (
        "原因：数据结构要求先修程序设计基础，你的已修课程中没有通过该课。\n"
        "依据：2024-CS-3.2.1；已修课程记录：程序设计基础—未通过。\n"
        "建议：暂无自动替代，请联系辅导员。待确认：重修记录是否计入。"
    )
    p4 = '[{"sentence":"x","verdict":"TRUE","reason":"ok"}]'
    llm = FakeLlm([good, p4])
    text, source = ex.build_explanation(llm, facts, [], g.all_course_names())
    assert source == "model" and text == good and llm.calls == 2


def test_p4_false_triggers_fallback(store):
    g, facts = _clean_facts(store)
    good = ex.render_template(facts, [])
    p4 = '[{"sentence":"x","verdict":"FALSE","reason":"编造"}]'
    text, source = ex.build_explanation(FakeLlm([good, p4]), facts, [], g.all_course_names())
    assert source == "template"


def test_p4_unparseable_triggers_fallback(store):
    g, facts = _clean_facts(store)
    text, source = ex.build_explanation(FakeLlm([ex.render_template(facts, []), "not json"]), facts, [], g.all_course_names())
    assert source == "template"


def test_facts_block_contains_no_pii(store):
    g = GraphQuery(store)
    cs = evaluate(g, ["offering:DS-01"], B, ON_DATE)
    facts = ex.build_facts(g, "2025-2026-2", g.student_profile(B), cs, g.passed_courses(B))
    import json

    blob = json.dumps(facts, ensure_ascii=False)
    assert B not in blob and "20240102" not in blob and "score" not in blob and "name" not in blob
    assert facts["conflicts"][0]["missing"] == ["程序设计基础"]
