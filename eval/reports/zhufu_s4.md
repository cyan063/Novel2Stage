# 评测报告：zhufu / s4:deepseek-flash

生成时间：2026-11-26T08:21:50+00:00

## 对齐

- 金标片段 187，预测片段 187
- 原文哈希一致：是
- 金标有、预测缺：0
- 预测有、金标无：0

## 说话人准确率

| 分组 | 正确 | 总数 | 准确率 |
|---|---|---|---|
| 全部 | 68 | 70 | 97.1% |
| 显式 | 46 | 48 | 95.8% |
| 隐式 | 22 | 22 | 100.0% |

## 类型准确率

- 准确率：99.5%（186/187）
- 预测缺失：0

| 金标->预测 | 数量 |
|---|---|
| dialogue->dialogue | 69 |
| narration->narration | 117 |
| thought->dialogue | 1 |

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
| char_sisao | char_aishen | 四嫂 |
| char_sibi | char_aishen | 四婢 |
| char_dajia | char_crowd | 大家 |
| char_liuma | char_liuma | 柳妈 |
| char_yige | char_crowd | 一个 |
