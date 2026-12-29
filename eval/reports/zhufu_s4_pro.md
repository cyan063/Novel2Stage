# 评测报告：zhufu / s4:deepseek-v4-pro

生成时间：2026-11-26T08:35:50+00:00

## 对齐

- 金标片段 187，预测片段 187
- 原文哈希一致：是
- 金标有、预测缺：0
- 预测有、金标无：0

## 说话人准确率

| 分组 | 正确 | 总数 | 准确率 |
|---|---|---|---|
| 全部 | 69 | 70 | 98.6% |
| 显式 | 47 | 48 | 97.9% |
| 隐式 | 22 | 22 | 100.0% |

## 类型准确率

- 准确率：98.9%（185/187）
- 预测缺失：0

| 金标->预测 | 数量 |
|---|---|
| dialogue->dialogue | 68 |
| dialogue->thought | 1 |
| narration->narration | 116 |
| narration->thought | 1 |
| thought->thought | 1 |

## 场景边界

| 容差 | P | R | F1 |
|---|---|---|---|
| k=0 | — | — | — |
| k=1 | — | — | — |

## 角色匹配

| 预测 | 金标 | 名称 |
|---|---|---|
| char_xianglinsao | char_xianglin | 祥林嫂 |
| char_wo | char_narrator | 我 |
| char_sishu | char_liuye | 四叔 |
| char_duangong | char_shortworker | 短工 |
| char_sishen | char_aishen | 四婶 |
| char_weilaopozi | char_wei | 卫老婆子 |
| char_quanzhenderenmen | 未匹配 | 全镇的人们 |
| char_dajia | char_crowd | 大家 |
| char_liuma | char_liuma | 柳妈 |
| char_yige | char_crowd | 一个 |
