import pytest

from cd_ripper.paths import safe_path_component


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Radiohead", "Radiohead"),
        ("AC/DC", "AC-DC"),
        ("Back\\Slash", "Back-Slash"),
        ("What? Me: Worry*", "What Me Worry"),
        ('"Quoted" <Album>|', "Quoted Album"),
        ("  Lots   of   space  ", "Lots of space"),
        ("Tab\tand\nnewline", "Tab and newline"),
        ("Trailing dots...", "Trailing dots"),
        ("Sigur Rós", "Sigur Rós"),
    ],
)
def test_safe_path_component_cleans_names(name, expected):
    assert safe_path_component(name, "Fallback") == expected


@pytest.mark.parametrize("name", [None, "", "   ", ".", "..", " ... ", "???", "/"])
def test_safe_path_component_falls_back_when_nothing_is_left(name):
    expected = "-" if name == "/" else "Fallback"
    assert safe_path_component(name, "Fallback") == expected


@pytest.mark.parametrize("name", ["..", "../..", "../../etc", "a/../../b"])
def test_safe_path_component_never_escapes_parent(tmp_path, name):
    component = safe_path_component(name, "Fallback")
    assert "/" not in component
    assert component not in {".", ".."}
    assert (tmp_path / component).resolve().parent == tmp_path.resolve()
