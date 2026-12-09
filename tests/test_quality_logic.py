"""质量条件联动逻辑测试（node 跑 web/quality.js，纯函数）。

覆盖三：只要有任何一个选中的网站支持该项就可用，全部都不支持才置灰；
提示文字说“需要什么”。
检测网站的 supports 数据直接从 app.detectors 取，保持与后端一致。
"""
import json
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from app.detectors import DETECTORS  # noqa: E402

QUALITY_JS = Path(__file__).resolve().parent.parent / "web" / "quality.js"
NODE = shutil.which("node")

CASES = {
    "ipapi_only": ["ipapi"],
    "ipapi_ippure": ["ipapi", "ippure"],
    "ipapi_scamalytics": ["ipapi", "scamalytics"],
    "all": ["ipapi", "ippure", "scamalytics", "proxycheck", "ping0"],
}

_NODE_SCRIPT = """
const fs = require("fs");
const q = require(process.argv[1]);
const detectors = JSON.parse(process.argv[2]);
// 与 web/app.js 的 DETECTOR_NAMES 一致：提示里显示用户在界面上看到的名字。
const names = { ipapi: "ipapi", ippure: "IPPure", scamalytics: "Scamalytics",
                proxycheck: "ProxyCheck", ping0: "Ping0" };
const out = {};
for (const [name, ids] of Object.entries(JSON.parse(process.argv[3]))) {
  const selected = detectors.filter((d) => ids.includes(d.id));
  out[name] = q.computeQualityAvailability(selected, detectors, (id) => names[id] || id);
}
console.log(JSON.stringify(out));
"""


def _run_cases():
    result = subprocess.run(
        [NODE, "-e", _NODE_SCRIPT, str(QUALITY_JS),
         json.dumps(DETECTORS), json.dumps(CASES)],
        capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.mark.skipif(not NODE, reason="需要 node")
def test_ipapi_only_greys_out_unsupported_with_need_hints():
    """单选 ipapi（必选）：原生、黑名单、纯净度都置灰，提示需要谁。"""
    out = _run_cases()["ipapi_only"]
    assert out["disabled"]["reqResidential"] is False  # ipapi 支持家宽
    assert out["disabled"]["reqNative"] is True
    assert out["disabled"]["reqClean"] is True
    assert out["disabled"]["reqNotProxy"] is False  # ipapi 支持代理识别
    assert out["fraudDisabled"] is True
    hints = "；".join(out["reasons"])
    assert "原生 IP：需要勾选 IPPure、Ping0" in hints
    assert "黑名单干净：需要勾选 Scamalytics" in hints
    assert "纯净度：需要勾选" in hints
    assert "IPPure" in hints and "Ping0" in hints


@pytest.mark.skipif(not NODE, reason="需要 node")
def test_checking_ippure_enables_native_and_fraud():
    """勾选 IPPure 后：原生可用、纯净度可用；黑名单仍置灰。"""
    out = _run_cases()["ipapi_ippure"]
    assert out["disabled"]["reqNative"] is False
    assert out["fraudDisabled"] is False
    assert out["disabled"]["reqClean"] is True
    assert any("黑名单干净：需要勾选 Scamalytics" in r for r in out["reasons"])


@pytest.mark.skipif(not NODE, reason="需要 node")
def test_checking_scamalytics_enables_blacklist():
    out = _run_cases()["ipapi_scamalytics"]
    assert out["disabled"]["reqClean"] is False
    assert out["disabled"]["reqNative"] is True
    assert out["fraudDisabled"] is False  # Scamalytics 提供欺诈分


@pytest.mark.skipif(not NODE, reason="需要 node")
def test_all_detectors_nothing_disabled():
    out = _run_cases()["all"]
    assert all(v is False for v in out["disabled"].values())
    assert out["fraudDisabled"] is False
    assert out["reasons"] == []
