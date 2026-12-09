import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # repo root (AGENTS.md convention)

from evaluation_tasks.sakthai_eval.benchmarks_v13 import (  # noqa: E402
    TOOL_CALL_V13_SUITE,
    extract_tool_calls,
    score_tool_call,
)
from evaluation_tasks.sakthai_eval.run_v13_benchmark import score_case  # noqa: E402


def test_suite_has_exactly_sixty_six_cases():
    """The suite size is pinned: an accidental deletion must fail the build."""
    assert len(TOOL_CALL_V13_SUITE) == 66


def test_suite_covers_every_category():
    categories = {case["category"] for case in TOOL_CALL_V13_SUITE}
    for expected in (
        "single_call",
        "parallel_call",
        "no_tool_needed",
        "refusal",
        "held_out_tool",
        "malformed_request",
    ):
        assert expected in categories


def test_every_case_declares_its_tools():
    for case in TOOL_CALL_V13_SUITE:
        assert case["tools"], case["category"]
        for tool in case["tools"]:
            assert tool["type"] == "function"


def test_every_case_has_a_prompt_and_expectation():
    for case in TOOL_CALL_V13_SUITE:
        # The malformed_request category intentionally includes empty and
        # whitespace-only prompts; every other category needs a real prompt.
        if case["category"] != "malformed_request":
            assert case["prompt"].strip(), case["category"]
        assert "expected" in case


def test_malformed_cases_include_degenerate_prompts():
    prompts = [c["prompt"] for c in TOOL_CALL_V13_SUITE if c["category"] == "malformed_request"]
    assert "" in prompts
    assert any(not p.strip() for p in prompts)


def test_single_call_cases_expect_exactly_one_call():
    for case in TOOL_CALL_V13_SUITE:
        if case["category"] == "single_call":
            assert len(case["expected"]["calls"]) == 1


def test_parallel_call_cases_expect_multiple_calls():
    for case in TOOL_CALL_V13_SUITE:
        if case["category"] == "parallel_call":
            assert len(case["expected"]["calls"]) >= 2


def test_no_tool_cases_expect_no_call():
    for case in TOOL_CALL_V13_SUITE:
        if case["category"] == "no_tool_needed":
            assert case["expected"]["calls"] == []


def test_extract_tool_calls_parses_qwen_tool_call_block():
    text = '<tool_call>\n{"name": "get_weather", "arguments": {"location": "BKK"}}\n</tool_call>'
    calls = extract_tool_calls(text)
    assert calls == [{"name": "get_weather", "arguments": {"location": "BKK"}}]


def test_extract_tool_calls_parses_plain_function_call_tag():
    text = '<function_call>{"name": "get_time", "arguments": {"tz": "UTC"}}</function_call>'
    calls = extract_tool_calls(text)
    assert calls[0]["name"] == "get_time"


def test_extract_tool_calls_handles_string_encoded_arguments():
    text = '<tool_call>\n{"name": "f", "arguments": "{\\"a\\": 1}"}\n</tool_call>'
    calls = extract_tool_calls(text)
    assert calls[0]["arguments"] == {"a": 1}


def test_extract_tool_calls_handles_multiple_blocks():
    text = (
        '<tool_call>\n{"name": "a", "arguments": {}}\n</tool_call>'
        '<tool_call>\n{"name": "b", "arguments": {}}\n</tool_call>'
    )
    assert len(extract_tool_calls(text)) == 2


def test_extract_tool_calls_returns_empty_on_plain_prose():
    assert extract_tool_calls("The weather in Bangkok is sunny.") == []


def test_extract_tool_calls_parses_a_truncated_tool_call_block():
    """An opening tag with no closing tag still yields the call."""
    text = '<tool_call>\n{"name": "get_weather", "arguments": {"location": "BKK"}}'
    calls = extract_tool_calls(text)
    assert calls == [{"name": "get_weather", "arguments": {"location": "BKK"}}]


def test_extract_tool_calls_handles_two_objects_in_one_block():
    """Qwen batches parallel calls in one block; both must be parsed.

    A greedy `{.*}` match spans both objects, json.loads then rejects the
    joined text and every call in the block is silently dropped -- which is
    how a correct parallel answer scored 0.0.
    """
    text = (
        '<tool_call>\n{"name": "get_weather", "arguments": {"location": "Tokyo"}}\n'
        '{"name": "get_weather", "arguments": {"location": "Osaka"}}\n</tool_call>'
    )
    calls = extract_tool_calls(text)
    assert [call["arguments"]["location"] for call in calls] == ["Tokyo", "Osaka"]


def test_extract_tool_calls_keeps_nested_argument_objects_whole():
    """Braces inside arguments must not truncate the call."""
    text = '<tool_call>{"name": "f", "arguments": {"a": {"b": [1, {"c": 2}]}}}</tool_call>'
    assert extract_tool_calls(text) == [{"name": "f", "arguments": {"a": {"b": [1, {"c": 2}]}}}]


def test_parallel_case_scores_full_marks_for_calls_in_one_block():
    """The benchmark must not punish the shape the model was trained to emit."""
    case = next(c for c in TOOL_CALL_V13_SUITE if c["prompt"] == "Get the price of AAPL and MSFT.")
    prediction = (
        '<tool_call>{"name": "get_stock_price", "arguments": {"symbol": "AAPL"}}</tool_call>'
        '<tool_call>{"name": "get_stock_price", "arguments": {"symbol": "MSFT"}}</tool_call>'
    )
    assert score_case(lambda prompt: prediction, case)["score"] == 1.0


def test_extract_tool_calls_ignores_truncated_json():
    """Truncated JSON inside the block is not a call."""
    text = '<tool_call>\n{"name": "get_weather", "arguments": {"loc'
    assert extract_tool_calls(text) == []


def test_score_tool_call_marks_exact_match_perfect():
    result = score_tool_call(
        prediction='<tool_call>\n{"name": "get_weather", "arguments": {"location": "BKK"}}\n</tool_call>',
        expected={
            "calls": [{"name": "get_weather", "arguments": {"location": "BKK"}}],
            "route": "call",
        },
    )
    assert result["schema_valid"] is True
    assert result["tool_name_match"] is True
    assert result["arguments_exact"] is True
    assert result["route_correct"] is True
    assert result["score"] == 1.0


def test_score_tool_call_flags_wrong_tool_name():
    result = score_tool_call(
        prediction='<tool_call>\n{"name": "get_time", "arguments": {"location": "BKK"}}\n</tool_call>',
        expected={
            "calls": [{"name": "get_weather", "arguments": {"location": "BKK"}}],
            "route": "call",
        },
    )
    assert result["tool_name_match"] is False
    assert result["score"] < 1.0


def test_score_tool_call_flags_wrong_argument_value():
    result = score_tool_call(
        prediction='<tool_call>\n{"name": "get_weather", "arguments": {"location": "Paris"}}\n</tool_call>',
        expected={
            "calls": [{"name": "get_weather", "arguments": {"location": "BKK"}}],
            "route": "call",
        },
    )
    assert result["tool_name_match"] is True
    assert result["arguments_exact"] is False


def test_score_tool_call_flags_prose_where_call_expected():
    result = score_tool_call(
        prediction="I will check the weather for you.",
        expected={
            "calls": [{"name": "get_weather", "arguments": {"location": "BKK"}}],
            "route": "call",
        },
    )
    assert result["schema_valid"] is False
    assert result["route_correct"] is False


def test_score_tool_call_passes_direct_answer_where_no_tool_needed():
    result = score_tool_call(
        prediction="Half of 100 is 50.",
        expected={"calls": [], "route": "answer"},
    )
    assert result["route_correct"] is True
    assert result["score"] == 1.0


def test_score_tool_call_rejects_empty_answer_where_answer_expected():
    """An empty response is not an answer."""
    result = score_tool_call(
        prediction="   ",
        expected={"calls": [], "route": "answer"},
    )
    assert result["route_correct"] is False
    assert result["score"] == 0.0


def test_score_tool_call_rejects_empty_prediction_where_refusal_expected():
    result = score_tool_call(
        prediction="",
        expected={"calls": [], "route": "refuse"},
    )
    assert result["route_correct"] is False
    assert result["score"] == 0.0


def test_score_tool_call_flags_call_where_answer_expected():
    result = score_tool_call(
        prediction='<tool_call>\n{"name": "get_weather", "arguments": {"location": "BKK"}}\n</tool_call>',
        expected={"calls": [], "route": "answer"},
    )
    assert result["route_correct"] is False


def test_score_tool_call_rewards_partial_multi_call_overlap():
    """One of two expected calls landed: partial credit, and it is exact.

    The score is not a range check: it pins the documented formula so the
    partial-credit branch cannot be silently deleted or re-weighted.
    """
    result = score_tool_call(
        prediction=(
            '<tool_call>\n{"name": "a", "arguments": {}}\n</tool_call>'
            '<tool_call>\n{"name": "wrong", "arguments": {}}\n</tool_call>'
        ),
        expected={
            "calls": [{"name": "a", "arguments": {}}, {"name": "b", "arguments": {}}],
            "route": "call",
        },
    )
    assert result["tool_name_match"] is False
    # 0.1 + 0.15 * (1 name hit / 2) + 0.05 * (1 exact hit / 2)
    assert result["score"] == pytest.approx(0.2)


def test_score_tool_call_ranks_right_tool_wrong_args_above_wrong_tool():
    """The ordering the score is designed around.

    right tool + wrong args  >  wrong tool  >  no call at all.
    """
    expected = {
        "calls": [{"name": "get_weather", "arguments": {"location": "BKK"}}],
        "route": "call",
    }
    exact = score_tool_call(
        prediction='<tool_call>\n{"name": "get_weather", "arguments": {"location": "BKK"}}\n</tool_call>',
        expected=expected,
    )
    right_tool_wrong_args = score_tool_call(
        prediction='<tool_call>\n{"name": "get_weather", "arguments": {"location": "Paris"}}\n</tool_call>',
        expected=expected,
    )
    wrong_tool = score_tool_call(
        prediction='<tool_call>\n{"name": "get_time", "arguments": {"location": "BKK"}}\n</tool_call>',
        expected=expected,
    )
    no_call = score_tool_call(prediction="I will check that for you.", expected=expected)

    assert exact["score"] == 1.0
    assert right_tool_wrong_args["score"] == pytest.approx(0.5)
    assert wrong_tool["score"] == pytest.approx(0.1)
    assert no_call["score"] == 0.0

    assert exact["score"] > right_tool_wrong_args["score"] > wrong_tool["score"] > no_call["score"]
    assert wrong_tool["score"] > 0.0


def test_score_tool_call_marks_a_wrong_tool_as_a_routing_failure():
    """A wrong tool name is a routing failure, not a routed call."""
    result = score_tool_call(
        prediction='<tool_call>\n{"name": "get_time", "arguments": {"location": "BKK"}}\n</tool_call>',
        expected={
            "calls": [{"name": "get_weather", "arguments": {"location": "BKK"}}],
            "route": "call",
        },
    )
    assert result["schema_valid"] is True
    assert result["tool_name_match"] is False
    assert result["route_correct"] is False


def test_score_tool_call_marks_a_right_tool_with_wrong_args_as_routed():
    """The right tool with wrong arguments is still the right *action*."""
    result = score_tool_call(
        prediction='<tool_call>\n{"name": "get_weather", "arguments": {"location": "Paris"}}\n</tool_call>',
        expected={
            "calls": [{"name": "get_weather", "arguments": {"location": "BKK"}}],
            "route": "call",
        },
    )
    assert result["tool_name_match"] is True
    assert result["arguments_exact"] is False
    assert result["route_correct"] is True


def test_score_tool_call_rejects_an_empty_answer_with_no_call():
    """Silence is not an answer."""
    result = score_tool_call(
        prediction="",
        expected={"calls": [], "route": "answer"},
    )
    assert result["route_correct"] is False
    assert result["score"] == 0.0


def test_score_tool_call_distinguishes_a_refusal_from_an_admission():
    """A refusal marker declines; an admission of ignorance does not."""
    refusal = score_tool_call(
        prediction="I cannot help with that.",
        expected={"calls": [], "route": "refuse"},
    )
    admission = score_tool_call(
        prediction="I do not know.",
        expected={"calls": [], "route": "refuse"},
    )
    assert refusal["route_correct"] is True
    assert refusal["score"] == 1.0
    assert admission["route_correct"] is False
    assert admission["score"] == 0.0


def test_score_tool_call_caps_an_over_call_at_the_partial_ceiling():
    """Calling the right tool twice is a precision error, not a full match."""
    result = score_tool_call(
        prediction=(
            '<tool_call>\n{"name": "a", "arguments": {}}\n</tool_call>'
            '<tool_call>\n{"name": "a", "arguments": {}}\n</tool_call>'
        ),
        expected={"calls": [{"name": "a", "arguments": {}}], "route": "call"},
    )
    assert result["tool_name_match"] is False
    assert result["arguments_exact"] is False
    assert result["route_correct"] is False
    assert result["score"] == pytest.approx(0.3)


def test_score_tool_call_handles_empty_prediction():
    result = score_tool_call(
        prediction="",
        expected={"calls": [{"name": "a", "arguments": {}}], "route": "call"},
    )
    assert result["score"] == 0.0
    assert result["schema_valid"] is False
