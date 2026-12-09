"""重新生成手机页面用的圆体字体子集（只在改了界面文字后需要运行）。

字体：Resource Han Rounded CN（思源柔黑，SIL OFL 1.1），
下载 https://github.com/CyanoHao/Resource-Han-Rounded/releases 里的 RHR-CN-*.7z 并解压。

用法：
    pip install fonttools brotli
    python scripts/make-fonts.py <解压后的字体目录>

只收录实际会显示的字：web-app/index.html（页面文字）+ app/*.py（后端返回的日志、
报错、国家名、州名）+ ASCII + 常用补充字，输出 web-app/assets/n.woff2（常规）
和 m.woff2（中粗）。
"""
import sys
from pathlib import Path

from fontTools import subset

ROOT = Path(__file__).resolve().parent.parent
SOURCES = [ROOT / "web-app" / "index.html", *sorted((ROOT / "app").glob("*.py"))]
# 运行时才拼出来、源码里可能没有的常用字（数字单位、状态词等）
EXTRA = "零一二三四五六七八九十百千万亿秒分时天周月年个次条项已未正在请稍后重试成功失败错误警告提示确定取消关闭复制保存删除添加放弃保留停止开始继续"


def collect_chars():
    chars = {chr(c) for c in range(0x20, 0x7F)}
    for path in SOURCES:
        text = path.read_text(encoding="utf-8")
        chars.update(ch for ch in text if ord(ch) > 0x7E and not 0xD800 <= ord(ch) <= 0xDFFF)
    chars.update(EXTRA)
    return "".join(sorted(chars))


def main():
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    font_dir = Path(sys.argv[1])
    text = collect_chars()
    print(f"收录字符：{len(text)} 个")
    out_dir = ROOT / "web-app" / "assets"
    for weight, name in (("Normal", "n.woff2"), ("Medium", "m.woff2")):
        src = font_dir / f"ResourceHanRoundedCN-{weight}.ttf"
        out = out_dir / name
        subset.main([
            str(src), f"--text={text}", "--flavor=woff2", "--layout-features=*",
            "--no-hinting", "--desubroutinize", f"--output-file={out}",
        ])
        print(f"{name}：{out.stat().st_size // 1024} KB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
