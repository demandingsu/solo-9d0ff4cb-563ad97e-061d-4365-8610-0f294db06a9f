"""演示用种子数据：一棵三杆两层的纸吊饰。

- 左叶杆 L：纸饰对称，天然平衡，无需配重，整串重 15 g。
- 右叶杆 R：纸饰净力矩 +500 g·mm，需在 -50 mm 孔位挂一枚 10 g 砝码，整串重 30 g。
- 顶杆 T：L 串 15 g 挂 -80 mm（-1200），R 串 30 g 挂 +40 mm（+1200），天然平衡。
"""
from __future__ import annotations


def seed_design() -> dict:
    return {
        "weights": [
            {"mass": 10, "count": 4},
            {"mass": 25, "count": 2},
        ],
        "rods": [
            {
                "id": "T",
                "weight": 8,
                "ornaments": [],
                "holes": [{"pos": -120}, {"pos": -60}, {"pos": 60}, {"pos": 120}],
                "hangers": [
                    {"pos": -80, "child_id": "L"},
                    {"pos": 40, "child_id": "R"},
                ],
            },
            {
                "id": "L",
                "weight": 5,
                "ornaments": [
                    {"pos": -60, "weight": 5},
                    {"pos": 60, "weight": 5},
                ],
                "holes": [{"pos": -70}, {"pos": 70}],
                "hangers": [],
            },
            {
                "id": "R",
                "weight": 5,
                "ornaments": [
                    {"pos": -30, "weight": 5},
                    {"pos": 65, "weight": 10},
                ],
                "holes": [{"pos": -50}, {"pos": 50}],
                "hangers": [],
            },
        ],
    }
