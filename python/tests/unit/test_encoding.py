from n2s.ingest.encoding import detect_encoding

SAMPLE = (
    "我冒了严寒，回到相隔二千余里，别了二十余年的故乡去。时候既然是深冬；渐近故乡时，天气又阴晦了。"
)


def test_utf8_bom() -> None:
    guess = detect_encoding(b"\xef\xbb\xbf" + SAMPLE.encode("utf-8"))
    assert guess is not None and guess.encoding == "utf-8-sig"


def test_plain_utf8() -> None:
    guess = detect_encoding(SAMPLE.encode("utf-8"))
    assert guess is not None and guess.encoding == "utf-8"


def test_gbk_family_is_promoted_to_gb18030() -> None:
    raw = (SAMPLE * 3).encode("gbk")
    guess = detect_encoding(raw)
    assert guess is not None
    assert guess.encoding == "gb18030"
    assert raw.decode(guess.encoding) == SAMPLE * 3


def test_short_gbk_text() -> None:
    guess = detect_encoding("他说：“你好。”".encode("gbk"))
    assert guess is not None and guess.encoding == "gb18030"


def test_non_chinese_legacy_encoding_falls_back_to_statistics() -> None:
    text = "Ça va très bien, merci. Où êtes-vous allé hier soir après le dîner ? " * 3
    guess = detect_encoding(text.encode("cp1252"))
    assert guess is not None
    assert guess.encoding != "gb18030"
