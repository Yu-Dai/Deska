"""git 的檢查與設定、打包時間的標示、從另一個資料夾啟動時的辨認。"""
import json
import subprocess

import pytest

from deska import buildinfo, gitsetup, paths, singleinstance, teamdefaults


@pytest.fixture()
def git_home(tmp_path, monkeypatch):
    """讓 git 的全域設定寫在測試自己的資料夾，不碰到這台電腦真正的設定。"""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(home / ".gitconfig"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("DESKA_RESOURCE_ROOT", str(tmp_path / "install"))
    (tmp_path / "install").mkdir()
    return home


def test_identity_is_missing_then_set_and_read_back(git_home):
    state = gitsetup.state()
    assert state["installed"] is True and state["ready"] is False and (state["name"], state["email"]) == ("", "")

    # 填錯的不寫進去，並講出是哪裡不對
    assert gitsetup.set_identity("  ", "ming@example.com") == {"ok": False, "message": "請填名字"}
    assert "格式不對" in gitsetup.set_identity("王小明", "不是信箱")["message"]
    assert gitsetup.state()["ready"] is False

    assert gitsetup.set_identity(" 王小明 ", " ming@example.com ") == {"ok": True}
    state = gitsetup.state()
    assert state["ready"] is True and (state["name"], state["email"]) == ("王小明", "ming@example.com")
    # 真的寫進 git 的設定了，不是只記在 Deska 裡
    read = subprocess.run(["git", "config", "--global", "user.name"], capture_output=True, text=True, encoding="utf-8", check=True)
    assert read.stdout.strip() == "王小明"


def test_missing_git_is_reported_with_the_installer_folder(git_home, tmp_path, monkeypatch):
    monkeypatch.setattr(gitsetup, "find_git", lambda: None)
    assert gitsetup.state() == {"ok": True, "ready": False, "installed": False, "name": "", "email": "", "installerDir": ""}
    assert "找不到 git" in gitsetup.set_identity("王小明", "ming@example.com")["message"]
    # 沒有設定安裝程式的位置：講清楚，不假裝打開了
    assert "沒有設定" in gitsetup.open_installer_dir()["message"]

    # 位置寫在團隊預設設定檔，改了檔案就生效
    defaults = tmp_path / "install" / teamdefaults.FILE_NAME
    defaults.write_text(json.dumps({"git_installer_dir": str(tmp_path / "不存在")}), encoding="utf-8")
    assert gitsetup.state()["installerDir"] == str(tmp_path / "不存在")
    assert "找不到這個位置" in gitsetup.open_installer_dir()["message"]
    # 這個欄位不會被當成使用者設定抄走
    assert teamdefaults.read() == {}


def test_build_time_is_shown_next_to_the_version(tmp_path, monkeypatch):
    from deska import __version__

    monkeypatch.setenv("DESKA_RESOURCE_ROOT", str(tmp_path))
    assert buildinfo.label() == __version__  # 開發時沒有打包時間
    (tmp_path / buildinfo.FILE_NAME).write_text('{"built": "2026-12-28 17:05"}', encoding="utf-8")
    assert buildinfo.label() == f"{__version__}（2026-12-28 17:05 打包）"
    (tmp_path / buildinfo.FILE_NAME).write_text("壞掉", encoding="utf-8")
    assert buildinfo.label() == __version__


def test_running_instance_tells_where_it_was_started_from(tmp_path, monkeypatch):
    monkeypatch.setenv("DESKA_RESOURCE_ROOT", str(tmp_path / "舊的那一份"))
    received = []
    assert singleinstance.acquire() is True
    singleinstance.listen(received.append)
    # 詢問位置不會讓執行中的那一份做任何事（不會跳出視窗）
    assert singleinstance.running_install_dir(wait_seconds=3) == str(tmp_path / "舊的那一份")
    assert received == []
    assert singleinstance.hand_off({"action": "ask"}, wait_seconds=3) is True
    assert received == [{"action": "ask"}]
    assert paths.install_dir() == tmp_path / "舊的那一份"
