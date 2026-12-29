# 评测报告：zhufu / v0.5.1-pipeline:xiaomi/deepseek-v3.1

生成时间：2026-11-29T10:31:43+00:00

## 对齐

- 金标片段 187，预测片段 187
- 原文哈希一致：是
- 金标有、预测缺：0
- 预测有、金标无：0

## 说话人准确率

| 分组 | 正确 | 总数 | 准确率 |
|---|---|---|---|
| 全部 | 70 | 70 | 100.0% |
| 显式 | 48 | 48 | 100.0% |
| 隐式 | 22 | 22 | 100.0% |

## 类型准确率

- 准确率：99.5%（186/187）
- 预测缺失：0

| 金标->预测 | 数量 |
|---|---|
| dialogue->dialogue | 68 |
| dialogue->thought | 1 |
| narration->narration | 117 |
| thought->thought | 1 |

## 场景边界

| 容差 | P | R | F1 |
|---|---|---|---|
| k=0 | 100.0% | 100.0% | 100.0% |
| k=1 | 100.0% | 100.0% | 100.0% |

## 角色匹配

| 预测 | 金标 | 名称 |
|---|---|---|
| char_narrator_self | char_narrator | 我 |
| char_sishu | char_liuye | 四叔、鲁四老爷、四老爷 |
| char_xianglinsao | char_xianglin | 祥林嫂 |
| char_weilaopozi | char_wei | 卫老婆子、卫婆子 |
| char_duangong | char_shortworker | 短工 |
| char_sishen | char_aishen | 四婶、四太太、四嫂 |
| char_xianglinsaodepopo | 未匹配 | 祥林嫂的婆婆 |
| char_aniu | 未匹配 | 阿牛 |
| char_helaoliu | 未匹配 | 贺老六 |
| char_amao | 未匹配 | 阿毛 |
| char_liuma | char_liuma | 柳妈 |
| char_crowd | char_crowd | 众人、大家、人们、他们、有的、一个 |
| char_unknown | 未匹配 | ？？？ |
