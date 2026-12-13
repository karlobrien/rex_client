import pytest

from rexclient.keys import KeyError_, parse_key


def test_named_keys_and_aliases():
    assert parse_key("enter")["key"] == "enter"
    assert parse_key("Return")["key"] == "enter"
    assert parse_key("esc")["key"] == "escape"
    assert parse_key("up")["key"] == "arrow_up"
    assert parse_key("pgdn")["key"] == "page_down"
    assert parse_key("F5")["key"] == "f5"


def test_ctrl_letter_types_no_text():
    k = parse_key("ctrl+c")
    assert (k["key"], k["mods"], k["text"], k["unshifted_codepoint"]) == ("key_c", "ctrl", "", 99)


def test_plain_letter_types_its_text():
    k = parse_key("a")
    assert (k["key"], k["mods"], k["text"], k["unshifted_codepoint"]) == ("key_a", "", "a", 97)


def test_capital_letter_is_shifted_and_consumes_shift():
    k = parse_key("A")
    assert (k["key"], k["mods"], k["consumed_mods"], k["text"]) == ("key_a", "shift", "shift", "A")


def test_shifted_punctuation():
    k = parse_key("?")
    assert (k["key"], k["mods"], k["text"], k["unshifted_codepoint"]) == ("slash", "shift", "?", ord("/"))
    assert parse_key("!")["key"] == "digit_1"


def test_modifier_order_is_fixed_whatever_the_spelling():
    assert parse_key("alt+ctrl+shift+x")["mods"] == "shift+ctrl+alt"
    assert parse_key("shift+tab")["mods"] == "shift"


def test_plus_key():
    assert parse_key("+")["key"] == "equal"
    k = parse_key("ctrl++")
    assert k["key"] == "equal" and "ctrl" in k["mods"]


def test_space_types_a_space():
    k = parse_key("space")
    assert (k["key"], k["text"], k["unshifted_codepoint"]) == ("space", " ", 32)


def test_action_can_be_release():
    assert parse_key("a", action="release")["action"] == "release"


@pytest.mark.parametrize("bad", ["", "ctrl+", "hyper+a", "nonsense", "ctrl+notakey"])
def test_bad_keys_are_rejected(bad):
    with pytest.raises(KeyError_):
        parse_key(bad)
