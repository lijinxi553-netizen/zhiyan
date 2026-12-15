# versions/__init__.py
# 微信版本注册表：映射版本标签 → 模块路径
#
# 「自动适配（全版本）」放在最前面并作为默认值：
#   它用结构特征定位控件（不写死 Depth），微信升级小版本后一般不需要再改代码。
# 老版本专用文件保留下来作为兜底：万一某个版本的结构确实特殊，可以在页面上
# 手动切到对应版本标签。
# 需要新增精确适配时，复制最新版本文件并在此处新增一行（最新版本放最前面）。
VERSIONS = {
    "自动适配（全版本）": "versions.generic",
    "微信 4.2.1.52": "versions.wechat_4_2_1_52",
    "微信 4.2.1.11": "versions.wechat_4_2_1_11",
    "微信 4.1.15.56": "versions.wechat_4_1_15_56",
    "微信 4.1.9.57": "versions.wechat_4_1_9_57",
    "微信 4.1.9.30": "versions.wechat_4_1_9_30",
    "微信 4.1.9.21": "versions.wechat_4_1_9_21",
    "微信 4.1.8.107": "versions.wechat_4_1_8_107",
}


def get_version_labels():
    """返回版本标签列表，用于GUI/网页下拉框"""
    return list(VERSIONS.keys())


def get_default_version():
    """返回默认版本标签（自动适配，覆盖所有版本）"""
    return next(iter(VERSIONS.keys()))
