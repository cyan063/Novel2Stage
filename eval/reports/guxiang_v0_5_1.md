# 评测报告：guxiang / v0.5.1-pipeline:xiaomi/deepseek-v3.1

生成时间：2026-11-29T10:31:43+00:00

## 对齐

- 金标片段 106，预测片段 106
- 原文哈希一致：是
- 金标有、预测缺：0
- 预测有、金标无：0

## 说话人准确率

| 分组 | 正确 | 总数 | 准确率 |
|---|---|---|---|
| 全部 | 40 | 40 | 100.0% |
| 显式 | 21 | 21 | 100.0% |
| 隐式 | 19 | 19 | 100.0% |

## 类型准确率

- 准确率：100.0%（106/106）
- 预测缺失：0

| 金标->预测 | 数量 |
|---|---|
| dialogue->dialogue | 40 |
| narration->narration | 66 |

## 场景边界

| 容差 | P | R | F1 |
|---|---|---|---|
| k=0 | 100.0% | 100.0% | 100.0% |
| k=1 | 100.0% | 100.0% | 100.0% |

## 角色匹配

| 预测 | 金标 | 名称 |
|---|---|---|
| char_narrator_self | char_narrator | 我 |
| char_muqin | char_mother | 母亲、老太太 |
| char_honger | char_honger | 宏儿、大伯 |
| char_runtu | char_runtu | 闰土、闰土哥、老爷 |
| char_yangersao | char_yang | 杨二嫂、豆腐西施、圆规 |
| char_shuisheng | 未匹配 | 水生 |
| char_crowd | 未匹配 | 众人、大家、旁人、他们、有的、一个 |
| char_unknown | 未匹配 | ？？？ |
