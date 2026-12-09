"""门禁层：主动找本人的关键词与消息指纹。"""

from app.agents.guard import match_manual_escalation, message_fingerprint


def test_manual_escalation_keywords_matched():
    assert match_manual_escalation("麻烦转人工") == "转人工"
    assert match_manual_escalation("能不能让你本人回复我")
    assert match_manual_escalation("叫老板来说")
    assert match_manual_escalation("方便的话电话联系")


def test_normal_message_not_matched():
    assert match_manual_escalation("这个卫衣有黑色吗") == ""
    assert match_manual_escalation("") == ""


def test_shop_phone_question_is_not_manual_escalation():
    """问店铺号码不等于要老板电话，不能直接拉黑。"""
    assert match_manual_escalation("你们电话多少") == ""
    assert match_manual_escalation("店铺的电话是多少") == ""
    assert match_manual_escalation("你的电话多少")
    assert match_manual_escalation("老板电话发我")


def test_fingerprint_stable_and_distinct():
    first = message_fingerprint("张三", "有货吗")
    assert first == message_fingerprint("张三", "有货吗")
    assert first != message_fingerprint("李四", "有货吗")
    assert first != message_fingerprint("张三", "有货吗？")


def test_fingerprint_includes_images():
    base = message_fingerprint("张三", "")
    assert base != message_fingerprint("张三", "", ["data:image/png;base64,aaa"])
