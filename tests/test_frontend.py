"""提示框按钮文字检查（七.1，静态检查，不启动浏览器）。

根因：web/style.css 里 .prompt-bar { display: flex } 覆盖了浏览器的
默认 [hidden] { display: none }，提示框在页面加载时就露出来，而
keep/drop 两个按钮只有 showPrompt 运行时才被填上文字，于是按钮是空的。
检查两点：按钮在 HTML 里自带默认文字；CSS 里有 [hidden] 强制隐藏规则。
"""
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

WEB_DIR = Path(__file__).resolve().parent.parent / "web"


class _PromptBarParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_prompt_bar = False
        self.depth = 0
        self.current_button = None
        self.buttons = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "div" and attrs.get("id") == "promptBar":
            self.in_prompt_bar = True
            self.depth = 1
            return
        if self.in_prompt_bar:
            self.depth += 1
            if tag == "button":
                self.current_button = {"id": attrs.get("id", ""), "text": ""}

    def handle_endtag(self, tag):
        if self.in_prompt_bar:
            if tag == "button" and self.current_button is not None:
                self.buttons.append(self.current_button)
                self.current_button = None
            self.depth -= 1
            if self.depth == 0:
                self.in_prompt_bar = False

    def handle_data(self, data):
        if self.current_button is not None:
            self.current_button["text"] += data


def test_prompt_bar_buttons_have_default_text():
    parser = _PromptBarParser()
    parser.feed((WEB_DIR / "index.html").read_text(encoding="utf-8"))
    assert parser.buttons, "提示框里没有找到按钮"
    for btn in parser.buttons:
        assert btn["text"].strip(), f"按钮 #{btn['id']} 没有默认文字"


def test_hidden_attribute_is_forced_in_css():
    css = (WEB_DIR / "style.css").read_text(encoding="utf-8")
    match = re.search(r"\[hidden\]\s*\{[^}]*display\s*:\s*none\s*!important", css)
    assert match, "style.css 里没有 [hidden] { display: none !important } 强制隐藏规则"


def test_showprompt_sets_text_for_all_kinds():
    """showPrompt 给每种提示都填按钮文字（单槽满和多账号两种分支）。"""
    js = (WEB_DIR / "app.js").read_text(encoding="utf-8")
    assert "promptKeepBtn" in js and "promptDropBtn" in js
    assert js.count("promptKeepBtn.textContent") >= 2
    assert js.count("promptDropBtn.textContent") >= 2
