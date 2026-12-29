import pytest

from front_door.settings import SettingsError, check_origin, read_settings, write_origin

LEAST = 'origin = "https://agent.example.org"\n[[service]]\nname = "voice"\npath = "/"\nport = 9960\n'


def settings(tmp_path, text):
    file = tmp_path / "settings.toml"
    file.write_text(text)
    return read_settings(file)


def test_the_example_can_be_read():
    from pathlib import Path

    found = read_settings(Path(__file__).parents[1] / "settings.example.toml")
    assert (
        found.port is None
        and found.socket.name == "door.sock"
        and found.host == found.name == "agent.example.org"
    )


def test_the_longest_path_comes_first(tmp_path):
    more = '[[service]]\nname = "panel"\npath = "/panel/"\nport = 9940\nchanges_need_fresh_login = true\n'
    assert [one.path for one in settings(tmp_path, LEAST + more).services] == ["/panel/", "/"]


@pytest.mark.parametrize(
    "text",
    [
        "", "nonsense", 'origin = "https://a.example"', LEAST.replace("https", "http"), LEAST.replace(".org", ".org/x"), LEAST.replace("9960", "0"),
        LEAST.replace("9960", '"9960"'), LEAST.replace("9960", "true"), LEAST.replace('"/"', '"/panel"'), LEAST.replace('"/"', '"/front-door/"'),
        "typo = 1\n" + LEAST, 'visitor_header = "x-real-ip"\n' + LEAST, 'time_zone = "Mars/Base"\n' + LEAST, "fresh_login_agents = [1]\n" + LEAST, LEAST + LEAST[37:],
        LEAST + 'upstream = "http://10.0.0.1"\n',
    ],
)  # fmt: skip
def test_wrong_settings_are_named(tmp_path, text):
    with pytest.raises(SettingsError):
        settings(tmp_path, text)


@pytest.mark.parametrize(
    "origin",
    [
        "",
        "agent.example.org",
        "https://",
        "https://a b",
        "https://u:p@a.example",
        "https://a.example/#x",
        "http://a.example",
        "ftp://a",
    ],
)
def test_only_a_real_origin_is_a_name(origin):
    with pytest.raises(SettingsError):
        check_origin(origin)


def test_a_port_is_used_only_when_it_is_named(tmp_path):
    assert settings(tmp_path, LEAST).port is None
    assert settings(tmp_path, "port = 29970\n" + LEAST).port == 29970
    with pytest.raises(SettingsError):
        settings(tmp_path, "port = 0\n" + LEAST)


def test_a_new_name_changes_one_line_and_nothing_else(tmp_path):
    file = tmp_path / "settings.toml"
    text = f"# mine\n{LEAST}# the end\n"
    file.write_text(text)
    file.chmod(0o640)
    write_origin(file, "https://NEW.example.net/")
    assert file.read_text() == text.replace("https://agent.example.org", "https://new.example.net")
    assert file.stat().st_mode & 0o777 == 0o640 and len(list(tmp_path.iterdir())) == 1
    with pytest.raises(SettingsError):
        write_origin(file, "new.example.net")
