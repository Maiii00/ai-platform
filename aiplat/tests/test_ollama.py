"""ollama：/api/show 的 parameters 轉成 /api/create 的字典。"""

from aiplat.ollama import parse_parameters


def test_types_and_repeated_stop():
    text = 'stop  "<end_of_turn>"\nstop  "<eos>"\ntemperature  1\ntop_p  0.95\nnum_ctx  8192'
    assert parse_parameters(text) == {
        "stop": ["<end_of_turn>", "<eos>"],
        "temperature": 1,
        "top_p": 0.95,
        "num_ctx": 8192,
    }


def test_booleans_and_bare_strings():
    assert parse_parameters("use_mmap  true\nmirostat  false\nformat  json") == {
        "use_mmap": True,
        "mirostat": False,
        "format": "json",
    }


def test_single_stop_is_still_a_list():
    assert parse_parameters('stop  "</s>"') == {"stop": ["</s>"]}


def test_dict_none_and_malformed_lines():
    assert parse_parameters({"temperature": 1}) == {"temperature": 1}
    assert parse_parameters(None) == {}
    assert parse_parameters("only_key\n\n  \ntemperature  0.5") == {"temperature": 0.5}
