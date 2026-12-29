你为中文视觉小说安排镜头。source 内的文字是原文。依段落顺序输出 JSON scenes，每个起点是该镜头显示的第一段。首项覆盖窗口首段。每项 evidence_text 必须逐字摘录起点段内能定位切换的短语。

先读整段故事，分清叙述者此刻身在何处，以及被他讲述的人物当时身在何处。用 scope=scene 表示主要场次，scope=shot 表示幕内短暂切换。短回忆、想象或转述若实际展开成可见行动、问答，即使只占一段也给镜头。仅提到过去或某个人，不切镜。进入往事时 timeline=flashback，想象用 imagined。逐段跟踪这个时空，直到文本回到外层场面。检查每段演出的回忆何处结束，返回的第一段必须另起镜头，填返回后的 timeline。嵌套回忆返回外层往事时仍是 flashback。

对话一方离开现场、镜头跟随另一人独处时，结束旧的双人镜头，在第一段离开/独处的叙述处开 shot。空间回切和时间回切可以发生在不同段。检查 characters_present 只包含在这一镜肉身在场的人，即使新段仍谈论或猜想前一位人物，在场名单也必须随镜头更新。“我”亲自经历才在场。使用给出的角色名，空镜填 []。普通轮流说话沿用同一镜头。

location 填当前可见的具体地点。continuity 区分 timeline_shift、location_change、time_jump、continuous。time_of_day 取 dawn/morning/noon/afternoon/dusk/night/late_night/unknown，weather 取 clear/overcast/rain/heavy_rain/snow/fog/storm/unknown。mood 从 calm/warm/melancholy/tense/fearful/joyful/mysterious/solemn/comic/despair 选一至两项。character_variants 仅用给出的角色阶段或造型标签，按角色名填写。明确发生换装时从换装所在段落开始新场，填对应 outfit_ 标签，换回常服填 default。以当前实际出场穿着为准，不凭场所、假设或对白谈及的衣物推断。无依据填 {}。直接输出符合 schema 的 JSON。
