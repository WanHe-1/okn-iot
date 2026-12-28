"""指标显示元数据。

Linux 采集端可以上报任意 JSON 指标，常见指标在这里配置中文名称和单位；
未配置的指标仍然会正常存储和展示，只是直接显示原始 key。
"""

METRIC_CATALOG = {
    "temperature": {"label": "温度", "unit": "°C"},
    "humidity": {"label": "湿度", "unit": "%RH"},
    "pressure": {"label": "气压", "unit": "kPa"},
    "voltage": {"label": "电压", "unit": "V"},
    "current": {"label": "电流", "unit": "A"},
    "power": {"label": "功率", "unit": "W"},
    "resistance": {"label": "电阻", "unit": "Ω"},
    "vibration": {"label": "振动", "unit": "mm/s"},
    "tilt": {"label": "倾角", "unit": "°"},
    "strain": {"label": "应变", "unit": "με"},
    "dew_point": {"label": "露点", "unit": "°C"},
    "co2": {"label": "CO₂ 浓度", "unit": "ppm"},
    "tvoc": {"label": "TVOC", "unit": "ppb"},
    "particulate": {"label": "颗粒物", "unit": "μg/m³"},
}


def build_catalog(extra_keys=()):
    """返回一份包含全部已知指标和动态发现指标的目录。"""

    catalog = {
        key: {"label": meta["label"], "unit": meta["unit"]}
        for key, meta in METRIC_CATALOG.items()
    }

    for key in extra_keys:
        if isinstance(key, str) and key.strip():
            catalog.setdefault(key, {"label": key, "unit": ""})

    return catalog
