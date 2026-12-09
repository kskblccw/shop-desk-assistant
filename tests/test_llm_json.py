"""LLM 客户端：JSON 提取与多模态消息拼装。"""

from app.services.llm import build_user_content, extract_json


def test_extract_json_plain_object():
    assert extract_json('{"decision": "answer", "reply": "好的"}') == {
        "decision": "answer",
        "reply": "好的",
    }


def test_extract_json_with_code_fence():
    assert extract_json('```json\n{"decision": "silent"}\n```')["decision"] == "silent"


def test_extract_json_returns_none_on_invalid():
    assert extract_json("模型返回了一段普通文本") is None
    assert extract_json("") is None
    assert extract_json("[1, 2, 3]") is None


def test_extract_json_with_extra_text_around():
    """前后带说明文字时仍能取到第一个完整对象。"""
    text = '好的，结果如下：{"decision": "answer", "reply": "有货"} 以上。'
    assert extract_json(text)["reply"] == "有货"


def test_extract_json_multiple_objects_takes_first():
    """模型一次返回多个对象时，贪婪正则会串成非法 JSON，这里只取第一个。"""
    text = '{"decision": "answer", "reply": "A"}\n{"decision": "silent"}'
    assert extract_json(text) == {"decision": "answer", "reply": "A"}


def test_build_user_content_without_images_returns_str():
    assert build_user_content("你好", []) == "你好"


def test_build_user_content_limits_images_to_three():
    images = [f"data:image/png;base64,a{i}" for i in range(5)]
    parts = build_user_content("看图", images)
    assert isinstance(parts, list)
    assert len([item for item in parts if item["type"] == "image_url"]) == 3


def test_build_user_content_ignores_non_data_url():
    assert build_user_content("", ["http://example.com/a.png"]) == ""
