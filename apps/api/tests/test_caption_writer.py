"""Claude caption writer without the network (R1.11)."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from affilio.core.config import Settings
from affilio.modules.autopilot.captions import (
    DISCLOSURE_COMMENT,
    CaptionRequest,
    CaptionResult,
    CaptionWriterError,
    ClaudeCaptionWriter,
    clean,
)

REQUEST = CaptionRequest(
    page_name="ANTOR Men",
    page_voice="Năng động",
    video_title="Vid 1",
    products=[{"name": "Áo polo", "price_vnd": "350.000", "category": None}],
    has_links=True,
    recent_captions=["cũ"],
)


class FakeMessages:
    def __init__(self, reply) -> None:
        self.reply = reply
        self.kwargs = None

    def create(self, **kwargs):
        self.kwargs = kwargs
        return self.reply


def _writer(reply) -> tuple[ClaudeCaptionWriter, FakeMessages]:
    writer = ClaudeCaptionWriter(Settings(anthropic_api_key="k"))
    messages = FakeMessages(reply)
    writer._client = SimpleNamespace(beta=SimpleNamespace(messages=messages))
    return writer, messages


def _reply(text: str, stop: str = "end_turn"):
    return SimpleNamespace(stop_reason=stop, content=[SimpleNamespace(type="text", text=text)])


def test_sends_structured_request_with_fallback_and_reads_json():
    writer, messages = _writer(_reply(json.dumps({"caption": "Hay!", "hashtags": ["polo"]})))
    result = writer.write(REQUEST)
    assert result == CaptionResult(caption="Hay!", hashtags=["polo"])
    sent = messages.kwargs
    assert sent["model"] == "claude-opus-5-5"
    assert sent["fallbacks"] == "default"
    assert sent["betas"] == ["server-side-fallback-2026-07-01"]
    assert sent["output_config"]["format"]["type"] == "json_schema"
    assert "Áo polo" in sent["messages"][0]["content"][-1]["text"]


def test_refusal_and_bad_json_are_errors():
    writer, _ = _writer(_reply("", stop="refusal"))
    with pytest.raises(CaptionWriterError):
        writer.write(REQUEST)
    writer, _ = _writer(_reply("not json"))
    with pytest.raises(CaptionWriterError):
        writer.write(REQUEST)


def test_no_key_no_writer():
    with pytest.raises(CaptionWriterError):
        ClaudeCaptionWriter(Settings())


def test_clean_keeps_disclosure_and_tidies_tags():
    out = clean(CaptionResult("  Áo đẹp  ", ["#a", "a", "b c", ""]), has_links=True)
    assert out.caption == f"Áo đẹp\n{DISCLOSURE_COMMENT}"
    assert out.hashtags == ["a", "bc"]
    assert clean(CaptionResult("x", []), has_links=False).caption == "x"
    with pytest.raises(CaptionWriterError):
        clean(CaptionResult("   ", []), has_links=False)


def test_the_video_frame_goes_before_the_facts():
    from dataclasses import replace

    from affilio.modules.autopilot.captions import user_content

    blocks = user_content(replace(REQUEST, image_jpeg=b"\xff\xd8jpeg"))
    assert [b["type"] for b in blocks] == ["image", "text"]
    assert blocks[0]["source"]["media_type"] == "image/jpeg"
    assert "frame of the video" in blocks[1]["text"]
    assert [b["type"] for b in user_content(REQUEST)] == ["text"]


def test_the_page_s_voice_and_template_lead_the_prompt() -> None:
    """Owner, 2026-12-17: what the Page's Autopilot settings say comes before the built-in
    style; the template goes to the model only when the Page has one."""
    from dataclasses import replace

    from affilio.modules.autopilot.captions import SYSTEM_PROMPT, clean, user_prompt

    assert '"page_voice" wins' in SYSTEM_PROMPT and "page_template" in SYSTEM_PROMPT
    assert "the only instruction on how a caption is written" in SYSTEM_PROMPT
    assert "page_template" not in user_prompt(REQUEST)
    shaped = replace(REQUEST, page_template="{title}\\n{hashtags}\\n#phimAIchomeo")
    assert '"page_template": "{title}' in user_prompt(shaped)
    # A Page that names seven tags keeps all seven.
    tags = [f"tag{i}" for i in range(12)]
    assert len(clean(CaptionResult("Một dòng", tags), has_links=False).hashtags) == 10
