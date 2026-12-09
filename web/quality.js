/* 质量条件与检测网站支持能力联动（纯函数，不依赖 DOM，可在 node 下测试）。
 *
 * 规则：只要有任何一个选中的网站支持该项就可用，全部都不支持才置灰。
 * 提示文字说“需要什么”，例如“原生 IP：需要勾选 IPPure、Ping0”。
 */
"use strict";

var QUALITY_ITEMS = [
  { key: "reqResidential", label: "家宽", supportKey: "residential" },
  { key: "reqNative", label: "原生 IP", supportKey: "native" },
  { key: "reqClean", label: "黑名单干净", supportKey: "blacklist" },
  { key: "reqNotProxy", label: "不被识别为代理", supportKey: "proxy" },
];
var FRAUD_LABEL = "纯净度";

function _supporters(allDetectors, supportKey) {
  return (allDetectors || []).filter(function (d) {
    return d.supports && d.supports[supportKey] === true;
  });
}

function _needHint(label, supporters, nameOf) {
  if (!supporters.length) return label + "：没有检测网站支持此项";
  return label + "：需要勾选 " + supporters.map(function (d) { return nameOf(d.id); }).join("、");
}

/* selected: 已选中的检测网站对象数组（{id, supports}）；
 * allDetectors: 全部检测网站；nameOf(id) 返回网站显示名。
 * 返回 { disabled: {条件key: 是否置灰}, fraudDisabled, reasons: [提示文字] } */
function computeQualityAvailability(selected, allDetectors, nameOf) {
  var name = typeof nameOf === "function" ? nameOf : function (id) { return id; };
  var disabled = {};
  var reasons = [];
  QUALITY_ITEMS.forEach(function (item) {
    var supported = (selected || []).some(function (d) {
      return d.supports && d.supports[item.supportKey] === true;
    });
    disabled[item.key] = !supported;
    if (!supported) {
      reasons.push(_needHint(item.label, _supporters(allDetectors, item.supportKey), name));
    }
  });
  var fraudSupported = (selected || []).some(function (d) {
    return d.supports && d.supports.fraud === true;
  });
  if (!fraudSupported) {
    reasons.push(_needHint(FRAUD_LABEL, _supporters(allDetectors, "fraud"), name));
  }
  return { disabled: disabled, fraudDisabled: !fraudSupported, reasons: reasons };
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = { QUALITY_ITEMS: QUALITY_ITEMS, computeQualityAvailability: computeQualityAvailability };
}
