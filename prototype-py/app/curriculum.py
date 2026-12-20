"""Curriculum & prompt bank grounded in iTALK_MVP.md and iTALK_Training_Methods_DB.md.

Supports Chinese ('zh'), English ('en'), and Random ('random') practice language modes.
"""

from __future__ import annotations

import random
from datetime import date
from typing import Any

VALID_LANGUAGES = ("zh", "en")
VALID_LANGUAGE_PREFS = ("zh", "random", "en")

# --- Module 1: 30s Warm-ups (M01, M24, M02) ---

WARMUP_M01_CARDS: list[dict[str, Any]] = [
    {"id": "m01-1", "lang": "zh", "word": "咖啡杯", "emoji": "☕", "forbidden": ["咖啡", "杯子", "马克杯", "喝水"]},
    {"id": "m01-2", "lang": "zh", "word": "雨伞", "emoji": "☂️", "forbidden": ["雨伞", "伞", "下雨", "雨"]},
    {"id": "m01-3", "lang": "zh", "word": "键盘", "emoji": "⌨️", "forbidden": ["键盘", "打字", "电脑", "按键"]},
    {"id": "m01-4", "lang": "zh", "word": "运动鞋", "emoji": "👟", "forbidden": ["鞋", "运动鞋", "球鞋", "跑步"]},
    {"id": "m01-5", "lang": "zh", "word": "绿植", "emoji": "🪴", "forbidden": ["植物", "绿植", "盆栽", "花", "叶子"]},
    {"id": "m01-6", "lang": "zh", "word": "耳机", "emoji": "🎧", "forbidden": ["耳机", "听歌", "音乐", "耳朵"]},
    {"id": "m01-7", "lang": "zh", "word": "行李箱", "emoji": "🧳", "forbidden": ["行李", "箱子", "旅行", "拉杆箱"]},
    {"id": "m01-8", "lang": "zh", "word": "剪刀", "emoji": "✂️", "forbidden": ["剪刀", "剪", "工具", "裁纸"]},
    {"id": "m01-9", "lang": "zh", "word": "自行车", "emoji": "🚲", "forbidden": ["自行车", "单车", "骑车", "车"]},
    {"id": "m01-10", "lang": "zh", "word": "台灯", "emoji": "💡", "forbidden": ["灯", "台灯", "灯泡", "照明"]},
    {"id": "m01-11", "lang": "zh", "word": "书包", "emoji": "🎒", "forbidden": ["书包", "背包", "包", "上学"]},
    {"id": "m01-12", "lang": "zh", "word": "闹钟", "emoji": "⏰", "forbidden": ["闹钟", "时钟", "手表", "时间"]},
    # English everyday flashcard set
    {"id": "m01-en-1", "lang": "en", "word": "Coffee Mug", "emoji": "☕", "forbidden": ["coffee", "mug", "cup", "drink"]},
    {"id": "m01-en-2", "lang": "en", "word": "Umbrella", "emoji": "☂️", "forbidden": ["umbrella", "rain", "wet", "storm"]},
    {"id": "m01-en-3", "lang": "en", "word": "Keyboard", "emoji": "⌨️", "forbidden": ["keyboard", "type", "computer", "keys"]},
    {"id": "m01-en-4", "lang": "en", "word": "Sneakers", "emoji": "👟", "forbidden": ["sneaker", "shoe", "shoes", "run"]},
    {"id": "m01-en-5", "lang": "en", "word": "Potted Plant", "emoji": "🪴", "forbidden": ["plant", "pot", "flower", "leaf"]},
    {"id": "m01-en-6", "lang": "en", "word": "Headphones", "emoji": "🎧", "forbidden": ["headphone", "music", "listen", "ear"]},
    {"id": "m01-en-7", "lang": "en", "word": "Suitcase", "emoji": "🧳", "forbidden": ["suitcase", "luggage", "bag", "travel"]},
    {"id": "m01-en-8", "lang": "en", "word": "Scissors", "emoji": "✂️", "forbidden": ["scissor", "cut", "paper", "blade"]},
    {"id": "m01-en-9", "lang": "en", "word": "Bicycle", "emoji": "🚲", "forbidden": ["bicycle", "bike", "ride", "wheel"]},
    {"id": "m01-en-10", "lang": "en", "word": "Desk Lamp", "emoji": "💡", "forbidden": ["lamp", "light", "bulb", "desk"]},
    {"id": "m01-en-11", "lang": "en", "word": "Backpack", "emoji": "🎒", "forbidden": ["backpack", "bag", "pack", "school"]},
    {"id": "m01-en-12", "lang": "en", "word": "Alarm Clock", "emoji": "⏰", "forbidden": ["alarm", "clock", "watch", "time"]},
]

WARMUP_M24_SETS: list[dict[str, Any]] = [
    {
        "id": "m24-1",
        "lang": "zh",
        "title": "今日日程 · 落地收尾朗读",
        "sentences": [
            "上午十点，和研发团队对齐本周核心交付清单。",
            "中午十二点半，下楼散步十五分钟放松双眼。",
            "下午三点，用三句话向老板同步项目进度与卡点。",
            "晚上八点，完成三分钟即兴表达打卡并记录一条反思。",
        ],
    },
    {
        "id": "m24-2",
        "lang": "zh",
        "title": "职场状态 · 落地收尾朗读",
        "sentences": [
            "今天的首要任务，是把用户访谈提炼成三条明确结论。",
            "开会发言前，先深吸一口气再说出第一句话。",
            "每讲完一个观点，把气吐尽停顿一秒再继续。",
            "慢一点反而更有力量，停顿就是最好的表达留白。",
        ],
    },
    {
        "id": "m24-en-1",
        "lang": "en",
        "title": "Daily Schedule · Land the Phrase",
        "sentences": [
            "At ten o'clock, I will align the weekly delivery list with the team.",
            "At noon, I will take a short walk outside to clear my mind.",
            "At three o'clock, I will share a crisp three-point project update.",
            "Tonight, I will finish my three-minute speaking workout with steady breath.",
        ],
    },
    {
        "id": "m24-en-2",
        "lang": "en",
        "title": "Calm Presence · Land the Phrase",
        "sentences": [
            "My top priority today is turning messy notes into three clear takeaways.",
            "Before I speak in a meeting, I take one calm breath and land my first point.",
            "At the end of every sentence, I exhale fully and pause for one beat.",
            "A clean pause always sounds more confident than any filler word.",
        ],
    },
]

# 10 iconic challenging Chinese tongue twisters + 10 classic English tongue twisters
WARMUP_M02_TWISTERS: list[dict[str, Any]] = [
    # --- 10 Chinese Tongue Twisters ---
    {
        "id": "m02-1",
        "lang": "zh",
        "title": "经典四声咬字",
        "text": "四是四，十是十，十四是十四，四十是四十。",
        "target_reps": 3,
    },
    {
        "id": "m02-2",
        "lang": "zh",
        "title": "双唇吐字聚焦",
        "text": "吃葡萄不吐葡萄皮，不吃葡萄倒吐葡萄皮。",
        "target_reps": 3,
    },
    {
        "id": "m02-3",
        "lang": "zh",
        "title": "唇齿爆破开嗓",
        "text": "八百标兵奔北坡，炮兵并排北边跑。",
        "target_reps": 3,
    },
    {
        "id": "m02-4",
        "lang": "zh",
        "title": "化肥挥发挑战",
        "text": "黑化肥发灰，灰化肥发黑。黑化肥发灰会挥发，灰化肥会挥发发黑。",
        "target_reps": 2,
    },
    {
        "id": "m02-5",
        "lang": "zh",
        "title": "红粉凤凰交替",
        "text": "粉红墙上画凤凰，凤凰画在粉红墙。红凤凰，粉凤凰，红粉凤凰花凤凰。",
        "target_reps": 2,
    },
    {
        "id": "m02-6",
        "lang": "zh",
        "title": "扁担板凳鼻韵",
        "text": "扁担长，板凳宽，扁担没有板凳宽，板凳没有扁担长，扁担绑在板凳上，板凳偏不让扁担绑在板凳上。",
        "target_reps": 2,
    },
    {
        "id": "m02-7",
        "lang": "zh",
        "title": "鼻边音极速切换",
        "text": "刘奶奶找牛奶奶买牛奶，牛奶奶给刘奶奶拿牛奶，刘奶奶说牛奶奶的牛奶不如柳奶奶的牛奶。",
        "target_reps": 2,
    },
    {
        "id": "m02-8",
        "lang": "zh",
        "title": "石狮涩柿平翘舌",
        "text": "石狮寺前有四十四个石狮子，寺前树上结了四十四个涩柿子，四十四个石狮子不吃四十四个涩柿子。",
        "target_reps": 2,
    },
    {
        "id": "m02-9",
        "lang": "zh",
        "title": "隔窗撕纸平翘舌",
        "text": "刚往窗上糊字纸，你就隔着窗户撕字纸，一次撕下横字纸，一次撕下竖字纸，横竖两次撕了四十四张湿字纸。",
        "target_reps": 2,
    },
    {
        "id": "m02-10",
        "lang": "zh",
        "title": "舌尖弹动打特盗",
        "text": "调到敌岛打特盗，特盗太刁投短刀，挡推顶打短刀掉，踏盗得刀盗打倒。",
        "target_reps": 2,
    },
    # --- 10 English Tongue Twisters ---
    {
        "id": "m02-en-1",
        "lang": "en",
        "title": "Peter Piper (P Plosives)",
        "text": "Peter Piper picked a peck of pickled peppers.",
        "target_reps": 3,
    },
    {
        "id": "m02-en-2",
        "lang": "en",
        "title": "Seashells (S & SH)",
        "text": "She sells seashells by the seashore. The shells she sells are seashells, I'm sure.",
        "target_reps": 2,
    },
    {
        "id": "m02-en-3",
        "lang": "en",
        "title": "Woodchuck (W & CH)",
        "text": "How much wood would a woodchuck chuck if a woodchuck could chuck wood?",
        "target_reps": 3,
    },
    {
        "id": "m02-en-4",
        "lang": "en",
        "title": "Betty Botter (B & T)",
        "text": "Betty Botter bought some butter, but she said the butter's bitter; a bit of better butter will make her batter better.",
        "target_reps": 2,
    },
    {
        "id": "m02-en-5",
        "lang": "en",
        "title": "Red Lorry Yellow Lorry (R & L)",
        "text": "Red lorry, yellow lorry, red lorry, yellow lorry.",
        "target_reps": 3,
    },
    {
        "id": "m02-en-6",
        "lang": "en",
        "title": "Irish Wristwatch (SH & CH)",
        "text": "I wish to wash my Irish wristwatch.",
        "target_reps": 3,
    },
    {
        "id": "m02-en-7",
        "lang": "en",
        "title": "Unique New York (N & Y)",
        "text": "Unique New York, you know you need unique New York.",
        "target_reps": 3,
    },
    {
        "id": "m02-en-8",
        "lang": "en",
        "title": "Fuzzy Wuzzy (F & Z)",
        "text": "Fuzzy Wuzzy was a bear. Fuzzy Wuzzy had no hair. Fuzzy Wuzzy wasn't fuzzy, was he?",
        "target_reps": 2,
    },
    {
        "id": "m02-en-9",
        "lang": "en",
        "title": "Susie's Shoeshine Shop",
        "text": "I saw Susie sitting in a shoeshine shop. Where she shines she sits, and where she sits she shines.",
        "target_reps": 2,
    },
    {
        "id": "m02-en-10",
        "lang": "en",
        "title": "Sixth Sick Sheikh (Guinness Hard)",
        "text": "The sixth sick sheikh's sixth sheep's sick.",
        "target_reps": 3,
    },
]

# --- Module 2: 90s Core Practices (M06, M07, M09, M10, M19) ---

PRACTICE_BANK: dict[str, list[dict[str, Any]]] = {
    "M06": [
        {
            "id": "m06-1",
            "lang": "zh",
            "title": "盲盒词：【一把旧雨伞】",
            "prompt": "用 90 秒围绕「一把旧雨伞」即兴展开：可以直接讲一个片段故事，或提炼一个生活观点。前 10 秒请直接切入（降落伞切入）。",
            "keyword": "旧雨伞",
            "roadsigns": [
                {"label": "0-15s 降落伞切入", "hint": "直接抛出画面或观点，别铺垫"},
                {"label": "15-70s 展开细节", "hint": "讲一个具体场景或转折"},
                {"label": "70-90s 落地收束", "hint": "用一句话带走启发"},
            ],
        },
        {
            "id": "m06-2",
            "lang": "zh",
            "title": "盲盒词：【深夜便利店】",
            "prompt": "抽取到「深夜便利店」，请立刻开口讲 90 秒：描述一个画面、一次经历或它对你意味着什么。",
            "keyword": "深夜便利店",
            "roadsigns": [
                {"label": "0-15s 直接切题", "hint": "跳过“我来想想”直接开讲"},
                {"label": "15-70s 故事/观点", "hint": "加入感官或具体人物细节"},
                {"label": "70-90s 干脆收尾", "hint": "吐气停顿，不拖泥带水"},
            ],
        },
        {
            "id": "m06-3",
            "lang": "zh",
            "title": "盲盒词：【电梯里的30秒】",
            "prompt": "围绕「电梯里的 30 秒」展开 90 秒即兴表达：聊聊尴尬、机会或你最近一次电梯里的观察。",
            "keyword": "电梯里的30秒",
            "roadsigns": [
                {"label": "0-15s 钩子开场", "hint": "一句话抓人注意力"},
                {"label": "15-70s 核心论述", "hint": "围绕 1 个主线展开"},
                {"label": "70-90s 金句收尾", "hint": "稳住语速落地"},
            ],
        },
        {
            "id": "m06-en-1",
            "lang": "en",
            "title": "Random Word: [An Old Umbrella]",
            "prompt": "Speak spontaneously in English for 90 seconds about 'An Old Umbrella': tell a short vivid story or share one takeaway. Parachute right in within the first 10 seconds.",
            "keyword": "An Old Umbrella",
            "roadsigns": [
                {"label": "0-15s Parachute In", "hint": "Start with an image or claim, no warmup"},
                {"label": "15-70s Build Details", "hint": "Share one concrete moment or twist"},
                {"label": "70-90s Clean Landing", "hint": "Close with one memorable takeaway"},
            ],
        },
        {
            "id": "m06-en-2",
            "lang": "en",
            "title": "Random Word: [A Midnight Convenience Store]",
            "prompt": "Speak in English for 90 seconds on 'A Midnight Convenience Store': paint a scene, tell a quick memory, or reflect on what it symbolizes to you.",
            "keyword": "Midnight Convenience Store",
            "roadsigns": [
                {"label": "0-15s Direct Hook", "hint": "Skip disclaimers and jump in"},
                {"label": "15-70s Story / Angle", "hint": "Add sensory or human details"},
                {"label": "70-90s Crisp Close", "hint": "Land the last line and pause"},
            ],
        },
        {
            "id": "m06-en-3",
            "lang": "en",
            "title": "Random Word: [30 Seconds in an Elevator]",
            "prompt": "Speak in English for 90 seconds about '30 Seconds in an Elevator': talk about awkward silence, unexpected opportunities, or a recent observation.",
            "keyword": "30 Seconds in an Elevator",
            "roadsigns": [
                {"label": "0-15s Grab Attention", "hint": "Open with a sharp one-liner"},
                {"label": "15-70s Core Thread", "hint": "Stay anchored on one main idea"},
                {"label": "70-90s Punchline", "hint": "Slow down slightly to finish strong"},
            ],
        },
    ],
    "M07": [
        {
            "id": "m07-wsn",
            "lang": "zh",
            "title": "电梯偶遇老板 · 临时汇报项目进度",
            "framework": "What – So what – Now what",
            "prompt": "临时被老板在电梯里问：「你负责的这个新项目目前进展怎么样？」请按 WSN 三段式框架在 90 秒内给出清晰答复（结论先行）。",
            "roadsigns": [
                {"label": "1. What", "hint": "当前整体状态与核心结论"},
                {"label": "2. So what", "hint": "为什么重要 / 核心卡点与影响"},
                {"label": "3. Now what", "hint": "下一步计划与需要的资源支持"},
            ],
        },
        {
            "id": "m07-psb",
            "lang": "zh",
            "title": "团队周会 · 提议引入一个新工作习惯",
            "framework": "Problem – Solution – Benefit",
            "prompt": "团队最近会议效率低、经常超时。请在 90 秒内用「痛点 – 方案 – 收益」框架向大家提议一个具体改进办法。",
            "roadsigns": [
                {"label": "1. Problem", "hint": "一句话点出当前最痛的问题"},
                {"label": "2. Solution", "hint": "你的具体可行方案"},
                {"label": "3. Benefit", "hint": "落地后团队能省下多少时间/收益"},
            ],
        },
        {
            "id": "m07-ppf",
            "lang": "zh",
            "title": "跨部门分享 · 推荐一款让你效率翻倍的工具或书",
            "framework": "Past – Present – Future",
            "prompt": "请用「过去 – 现在 – 未来」结构，向新同事推荐一本你最近读过的好书或高效工具。",
            "roadsigns": [
                {"label": "1. Past", "hint": "以前遇到的困扰是什么"},
                {"label": "2. Present", "hint": "现在用它之后的具体改变"},
                {"label": "3. Future", "hint": "推荐听众明天就能试的第一步"},
            ],
        },
        {
            "id": "m07-en-wsn",
            "lang": "en",
            "title": "Elevator Update · Project Status to Your VP",
            "framework": "What – So what – Now what",
            "prompt": "Your VP asks in the elevator: 'How is your new project going?' Answer in English in 90 seconds using What – So what – Now what (bottom line up front).",
            "roadsigns": [
                {"label": "1. What", "hint": "Headline status & core milestone"},
                {"label": "2. So what", "hint": "Why it matters or the key blocker"},
                {"label": "3. Now what", "hint": "Next action & specific support needed"},
            ],
        },
        {
            "id": "m07-en-psb",
            "lang": "en",
            "title": "Team Sync · Propose a New Working Habit",
            "framework": "Problem – Solution – Benefit",
            "prompt": "Team meetings have been running long and losing focus. Pitch one concrete habit in English in 90 seconds using Problem – Solution – Benefit.",
            "roadsigns": [
                {"label": "1. Problem", "hint": "Name the pain point in one line"},
                {"label": "2. Solution", "hint": "Propose one simple, testable rule"},
                {"label": "3. Benefit", "hint": "Quantify time or energy saved"},
            ],
        },
        {
            "id": "m07-en-ppf",
            "lang": "en",
            "title": "Lightning Share · Recommend a Book or Tool",
            "framework": "Past – Present – Future",
            "prompt": "Recommend a favorite book or productivity tool to a new teammate in English using Past – Present – Future in 90 seconds.",
            "roadsigns": [
                {"label": "1. Past", "hint": "What friction did you face before?"},
                {"label": "2. Present", "hint": "How does it help you today?"},
                {"label": "3. Future", "hint": "One tiny step they can try tomorrow"},
            ],
        },
    ],
    "M09": [
        {
            "id": "m09-1",
            "lang": "zh",
            "title": "破冰社交局 · 先热爱后姓名自我介绍",
            "prompt": "想象你正在一场行业沙龙做 90 秒自我介绍。规则：绝对不要一上来报名字和头衔！先分享一件你真正热爱的事或对今天现场的一个观察，讲完钩子后再自然报出姓名与身份。",
            "roadsigns": [
                {"label": "0-25s 热爱/观察钩子", "hint": "带出真实的兴奋感与语调起伏"},
                {"label": "25-45s 自然引出姓名", "hint": "把热爱与你的名字/角色连接起来"},
                {"label": "45-90s 发出连接邀请", "hint": "告诉大家什么话题可以找你聊"},
            ],
        },
        {
            "id": "m09-2",
            "lang": "zh",
            "title": "新项目启动会 · 先观点后头衔介绍",
            "prompt": "跨部门新项目首次碰头，请先讲你对这个产品最兴奋的一个点，再报出你的名字和负责模块，让同事立刻记住你。",
            "roadsigns": [
                {"label": "0-25s 兴奋点前置", "hint": "用真实细节替代客套话"},
                {"label": "25-50s 姓名与角色", "hint": "清晰报出姓名与职责"},
                {"label": "50-90s 协作承诺", "hint": "说明你如何帮到团队"},
            ],
        },
        {
            "id": "m09-en-1",
            "lang": "en",
            "title": "Networking Mixer · Passion Before Name",
            "prompt": "Introduce yourself in English for 90 seconds at an industry mixer. Rule: do NOT open with your name or job title! Lead with a genuine passion or observation first, then connect it to your name.",
            "roadsigns": [
                {"label": "0-25s Passion Hook", "hint": "Let real energy lift your tone"},
                {"label": "25-45s Reveal Name", "hint": "Bridge the passion to who you are"},
                {"label": "45-90s Invite Connection", "hint": "Tell listeners what to chat with you about"},
            ],
        },
        {
            "id": "m09-en-2",
            "lang": "en",
            "title": "Project Kickoff · Point of View Before Title",
            "prompt": "At a cross-functional kickoff, introduce yourself in English: share what excites you most about the mission first, then state your name and role.",
            "roadsigns": [
                {"label": "0-25s What Excites You", "hint": "Lead with one concrete detail"},
                {"label": "25-50s Name & Role", "hint": "State your name clearly with a pause"},
                {"label": "50-90s How You Help", "hint": "Share how teammates can count on you"},
            ],
        },
    ],
    "M10": [
        {
            "id": "m10-1",
            "lang": "zh",
            "title": "突发词衔接挑战 · 聊聊「高效远程办公」",
            "prompt": "请就「如何保持高效远程办公」展开 90 秒即兴分享。注意：讲到中途屏幕会突然弹出 1 个完全无关的词，你必须在 10 秒内通过类比或举例自然融入你的演讲！",
            "inject_word": "咖啡杯",
            "inject_at_sec": 35,
            "roadsigns": [
                {"label": "0-35s 稳健立论", "hint": "结论先行展开你的观点"},
                {"label": "⚡ 35s 突发词注入", "hint": "10 秒内顺滑接住弹窗词"},
                {"label": "50-90s 回归主线", "hint": "借题发挥收束观点"},
            ],
        },
        {
            "id": "m10-2",
            "lang": "zh",
            "title": "突发词衔接挑战 · 聊聊「AI 时代的个人核心竞争力」",
            "prompt": "请就「AI 时代普通人最该培养的能力」发表 90 秒观点。中途会随机弹出 1 个突发词，请无缝接招并自然串联回主题！",
            "inject_word": "登山杖",
            "inject_at_sec": 35,
            "roadsigns": [
                {"label": "0-35s 观点破题", "hint": "直接给出核心主张"},
                {"label": "⚡ 35s 突发词注入", "hint": "用比喻把突发词编进故事"},
                {"label": "50-90s 强化结尾", "hint": "用清晰行动建议收尾"},
            ],
        },
        {
            "id": "m10-en-1",
            "lang": "en",
            "title": "Cold-Call Weaving · Staying Focused Remotely",
            "prompt": "Speak in English for 90 seconds on 'How to stay effective while working remotely.' Halfway through, an unexpected word will flash on screen—weave it naturally into your talk within 10 seconds!",
            "inject_word": "Coffee Mug",
            "inject_at_sec": 35,
            "roadsigns": [
                {"label": "0-35s Clear Thesis", "hint": "Open with your main takeaway"},
                {"label": "⚡ 35s Surprise Word", "hint": "Weave it in via analogy within 10s"},
                {"label": "50-90s Pivot Back", "hint": "Tie the metaphor back to your close"},
            ],
        },
        {
            "id": "m10-en-2",
            "lang": "en",
            "title": "Cold-Call Weaving · Core Skills in the AI Era",
            "prompt": "Share a 90-second English perspective on 'The most valuable human skill in the AI era.' A random word will appear mid-talk—embrace it smoothly and keep flowing!",
            "inject_word": "Compass",
            "inject_at_sec": 35,
            "roadsigns": [
                {"label": "0-35s Bold Claim", "hint": "State your view upfront"},
                {"label": "⚡ 35s Surprise Word", "hint": "Turn the curveball into an example"},
                {"label": "50-90s Crisp Action", "hint": "End with one actionable idea"},
            ],
        },
    ],
    "M19": [
        {
            "id": "m19-1",
            "lang": "zh",
            "title": "AI 挑剔打断控场 · 汇报新功能上线方案",
            "prompt": "你正在向跨部门评审会介绍「新版首页改版方案」。讲到一半 AI 评审会突然插话打断你！请务必使用「肯定对方 + 提炼复述（Paraphrase）+ 礼貌拉回主线」三步稳稳夺回话语权。",
            "interrupt_at_sec": 32,
            "interrupt_speaker": "挑剔评审官 AI",
            "interrupt_text": "等一下，我打断一下！你说的这个改版方案研发排期和预算怎么解决？我们现在人手根本不够！",
            "roadsigns": [
                {"label": "0-32s 方案阐述", "hint": "先讲核心收益与目标"},
                {"label": "⚡ 32s AI 突发插话", "hint": "暂停收音听完插话，冷静接招"},
                {"label": "38-90s 复述控场", "hint": "肯定 → 提炼复述 → 拉回主线"},
            ],
        },
        {
            "id": "m19-2",
            "lang": "zh",
            "title": "AI 挑剔打断控场 · 推进团队推行文档优先文化",
            "prompt": "你在周会上倡议「重要决策必须先写一页纸文档再开会」。讲到中途有同事打断质疑，请用提炼复述控场法接住并推进共识。",
            "interrupt_at_sec": 32,
            "interrupt_speaker": "忙碌同事 AI",
            "interrupt_text": "打断一下啊，写文档太耗时间了吧？我们本来业务就赶，直接拉个会聊十分钟不更快吗？",
            "roadsigns": [
                {"label": "0-32s 提出倡议", "hint": "直说为什么需要文档"},
                {"label": "⚡ 32s AI 突发质疑", "hint": "不急于反驳，先接住情绪"},
                {"label": "38-90s 复述并拉回", "hint": "提炼对方担忧 + 给出轻量试行法"},
            ],
        },
        {
            "id": "m19-en-1",
            "lang": "en",
            "title": "AI Interruption · Pitching a Homepage Redesign",
            "prompt": "You are presenting a homepage redesign in English. Mid-talk, a skeptical reviewer will interrupt! Use Validate + Paraphrase + Bridge back to reclaim the floor calmly.",
            "interrupt_at_sec": 32,
            "interrupt_speaker": "Skeptical Reviewer AI",
            "interrupt_text": "Hold on, let me jump in here! How are we paying for engineering bandwidth on this redesign when the team is already overloaded?",
            "roadsigns": [
                {"label": "0-32s Pitch Value", "hint": "Lead with impact and goal"},
                {"label": "⚡ 32s Interruption", "hint": "Listen calmly while mic pauses"},
                {"label": "38-90s Paraphrase", "hint": "Validate → Paraphrase → Bridge back"},
            ],
        },
        {
            "id": "m19-en-2",
            "lang": "en",
            "title": "AI Interruption · Advocating a Docs-First Habit",
            "prompt": "Pitch a 'one-page brief before major meetings' rule in English. When a busy colleague pushes back mid-talk, paraphrase their concern and steer back to a light pilot.",
            "interrupt_at_sec": 32,
            "interrupt_speaker": "Busy Colleague AI",
            "interrupt_text": "Wait a second—writing docs takes too long! Wouldn't a quick ten-minute call be way faster when we are on a deadline?",
            "roadsigns": [
                {"label": "0-32s State Proposal", "hint": "Explain why a brief saves time"},
                {"label": "⚡ 32s Pushback", "hint": "Stay composed, do not argue"},
                {"label": "38-90s Reclaim Floor", "hint": "Paraphrase concern + propose pilot"},
            ],
        },
    ],
}

DAILY_TIPS = [
    "句尾把气吐尽停顿 1 秒，生理上吸气时是不可能发出 um / uh 的。（Matt Abrahams · M24）",
    "绝不在开场前 15 秒说“我没准备好/有点紧张”，这只会提醒听众盯着你的失误。（M28）",
    "忘词或卡壳时，重复自己刚讲完的最后半句话，往往能瞬间找回下一句的线索。（M21）",
    "“报时不造钟”：听众只想知道现在几点，不需要听你从造齿轮讲起。（M08）",
    "用 What → So what → Now what 三步组织回答，听众记忆留存率能翻倍。（M07）",
    "自我介绍别一开口就报名字，先说一件让你眼睛发亮的事，声音自然就会有感染力。（M09）",
]

WARMUP_META = {
    "M01": {
        "code": "M01",
        "name": "指物乱叫",
        "en": "Call It Something Else",
        "duration_sec": 30,
        "goal": "关闭大脑自我审查，打破思维定式",
        "tag": "临场敏捷",
    },
    "M24": {
        "code": "M24",
        "name": "“落地收尾”朗读",
        "en": "Land the Phrase",
        "duration_sec": 30,
        "goal": "用句尾吐气停顿 1s 取代 um / 那个 填充词",
        "tag": "节奏气息",
    },
    "M02": {
        "code": "M02",
        "name": "绕口令开嗓聚焦",
        "en": "Tongue Twister Focus",
        "duration_sec": 30,
        "goal": "活动口腔肌肉，把思绪拉回当下",
        "tag": "清晰聚焦",
    },
}

PRACTICE_META = {
    "M06": {
        "code": "M06",
        "name": "随机词盲盒演讲",
        "en": "Random Word Sprint",
        "duration_sec": 90,
        "goal": "锻炼临场联想与“降落伞直接切入”",
        "tag": "临场敏捷",
    },
    "M07": {
        "code": "M07",
        "name": "结构框架卡快答",
        "en": "Framework Challenge",
        "duration_sec": 90,
        "goal": "告别流水账，养成结论先行（BLUF）与结构化表达",
        "tag": "逻辑结构",
    },
    "M09": {
        "code": "M09",
        "name": "先热爱后姓名",
        "en": "Passion Before Name",
        "duration_sec": 90,
        "goal": "钩子前置自我介绍，激活真实语气感染力",
        "tag": "声音魅力",
    },
    "M10": {
        "code": "M10",
        "name": "突发词无缝接入",
        "en": "Cold-Call Weaving",
        "duration_sec": 90,
        "goal": "应对第 35 秒突发随机词，练就思维跳转力",
        "tag": "抗干扰",
    },
    "M19": {
        "code": "M19",
        "name": "AI 打断控场对练",
        "en": "Paraphrase & Reclaim",
        "duration_sec": 90,
        "goal": "面对 AI 突然插话，用“肯定+复述+拉回”稳住气场",
        "tag": "高压控场",
    },
}


def resolve_practice_language(lang_pref: str | None = "zh", seed: int | None = None) -> str:
    """Resolve 'zh' | 'en' | 'random' preference into a concrete session language ('zh' or 'en')."""
    pref = (lang_pref or "zh").strip().lower()
    if pref == "en":
        return "en"
    if pref == "random":
        rng = random.Random(seed)
        return rng.choice(VALID_LANGUAGES)
    return "zh"


def _filter_by_lang(items: list[dict[str, Any]], lang: str) -> list[dict[str, Any]]:
    matched = [item for item in items if item.get("lang", "zh") == lang]
    return matched or items


def get_warmup_payload(code: str, seed: int | None = None, lang: str = "zh") -> dict[str, Any]:
    rng = random.Random(seed)
    resolved_lang = "en" if (lang or "").lower() == "en" else "zh"
    meta = WARMUP_META.get(code, WARMUP_META["M01"])
    if code == "M01":
        cards = [dict(c) for c in _filter_by_lang(WARMUP_M01_CARDS, resolved_lang)]
        rng.shuffle(cards)
        return {**meta, "lang": resolved_lang, "cards": cards[:10], "interval_ms": 2500}
    if code == "M24":
        item = rng.choice(_filter_by_lang(WARMUP_M24_SETS, resolved_lang))
        return {**meta, **dict(item)}
    if code == "M02":
        item = rng.choice(_filter_by_lang(WARMUP_M02_TWISTERS, resolved_lang))
        return {**meta, **dict(item)}
    return get_warmup_payload("M01", seed=seed, lang=resolved_lang)


def get_practice_payload(code: str, seed: int | None = None, lang: str = "zh") -> dict[str, Any]:
    rng = random.Random(seed)
    resolved_lang = "en" if (lang or "").lower() == "en" else "zh"
    meta = PRACTICE_META.get(code, PRACTICE_META["M07"])
    choices = _filter_by_lang(PRACTICE_BANK.get(code, PRACTICE_BANK["M07"]), resolved_lang)
    chosen = rng.choice(choices)
    return {**meta, **dict(chosen)}


def get_daily_combo(day: date | None = None, lang_pref: str = "zh") -> dict[str, Any]:
    d = day or date.today()
    ordinal = d.toordinal()
    warmup_order = ["M01", "M24", "M02"]
    practice_order = ["M07", "M06", "M10", "M09", "M19"]
    w_code = warmup_order[ordinal % len(warmup_order)]
    p_code = practice_order[ordinal % len(practice_order)]
    session_lang = resolve_practice_language(lang_pref, seed=ordinal * 31 + 7)
    return {
        "date": d.isoformat(),
        "lang": session_lang,
        "theme_title": f"{WARMUP_META[w_code]['name']} × {PRACTICE_META[p_code]['name']}",
        "warmup": get_warmup_payload(w_code, seed=ordinal, lang=session_lang),
        "practice": get_practice_payload(p_code, seed=ordinal, lang=session_lang),
        "tip": DAILY_TIPS[ordinal % len(DAILY_TIPS)],
    }


def reroll_daily_combo(
    current_warmup_code: str,
    current_practice_code: str,
    day: date | None = None,
    lang_pref: str = "zh",
) -> dict[str, Any]:
    """Randomly pick a new 30s warm-up and 90s practice different from the current ones."""
    d = day or date.today()
    ordinal = d.toordinal()
    rng = random.Random()
    warmup_candidates = [c for c in ("M01", "M24", "M02") if c != current_warmup_code]
    practice_candidates = [c for c in ("M07", "M06", "M10", "M09", "M19") if c != current_practice_code]
    w_code = rng.choice(warmup_candidates or ["M01", "M24", "M02"])
    p_code = rng.choice(practice_candidates or ["M07", "M06", "M10", "M09", "M19"])
    session_lang = resolve_practice_language(lang_pref)
    return {
        "date": d.isoformat(),
        "lang": session_lang,
        "theme_title": f"{WARMUP_META[w_code]['name']} × {PRACTICE_META[p_code]['name']}",
        "warmup": get_warmup_payload(w_code, lang=session_lang),
        "practice": get_practice_payload(p_code, lang=session_lang),
        "tip": DAILY_TIPS[ordinal % len(DAILY_TIPS)],
    }


def get_studio_catalog(lang: str = "zh") -> dict[str, Any]:
    resolved_lang = resolve_practice_language(lang)
    return {
        "warmups": [get_warmup_payload(code, lang=resolved_lang) for code in ("M01", "M24", "M02")],
        "practices": [get_practice_payload(code, lang=resolved_lang) for code in ("M07", "M06", "M09", "M10", "M19")],
    }


def get_full_test_catalog() -> dict[str, Any]:
    """Return the complete, unsampled curriculum bank (zh + en) for Test Mode inspection & selection."""
    return {
        "warmup_order": ["M01", "M24", "M02"],
        "practice_order": ["M06", "M07", "M09", "M10", "M19"],
        "warmups": {
            "M01": {
                **WARMUP_META["M01"],
                "default_interval_ms": 2500,
                "default_card_count": 10,
                "items": [dict(c) for c in WARMUP_M01_CARDS],
            },
            "M24": {
                **WARMUP_META["M24"],
                "items": [dict(s) for s in WARMUP_M24_SETS],
            },
            "M02": {
                **WARMUP_META["M02"],
                "items": [dict(t) for t in WARMUP_M02_TWISTERS],
            },
        },
        "practices": {
            code: {
                **PRACTICE_META[code],
                "items": [dict(item) for item in PRACTICE_BANK[code]],
            }
            for code in ("M06", "M07", "M09", "M10", "M19")
        },
        "daily_tips": list(DAILY_TIPS),
        "inject_word_suggestions": [
            "咖啡杯",
            "登山杖",
            "指南针",
            "热气球",
            "旧唱片",
            "Coffee Mug",
            "Compass",
            *[c["word"] for c in WARMUP_M01_CARDS if c["lang"] == "zh" and c["word"] != "咖啡杯"],
        ],
    }


def build_warmup_payload(
    code: str,
    *,
    item_id: str | None = None,
    card_ids: list[str] | None = None,
    interval_ms: int | None = None,
    custom_text: str | None = None,
    custom_title: str | None = None,
    target_reps: int | None = None,
) -> dict[str, Any]:
    """Construct an exact user-format warm-up payload from specific Test Mode selections."""
    norm = (code or "M01").upper()
    meta = WARMUP_META.get(norm)
    if not meta:
        norm = "M01"
        meta = WARMUP_META["M01"]

    if norm == "M01":
        by_id = {c["id"]: dict(c) for c in WARMUP_M01_CARDS}
        if card_ids:
            chosen_cards = [by_id[cid] for cid in card_ids if cid in by_id]
        else:
            chosen_cards = [dict(c) for c in WARMUP_M01_CARDS if c["lang"] == "zh"][:10]
        if not chosen_cards:
            chosen_cards = [dict(c) for c in WARMUP_M01_CARDS if c["lang"] == "zh"][:10]
        safe_interval = max(800, min(6000, int(interval_ms))) if interval_ms else 2500
        lang = chosen_cards[0].get("lang", "zh")
        return {**meta, "lang": lang, "cards": chosen_cards, "interval_ms": safe_interval}

    if norm == "M24":
        chosen = next((s for s in WARMUP_M24_SETS if s["id"] == item_id), WARMUP_M24_SETS[0])
        return {**meta, **dict(chosen)}

    # M02 Tongue Twister
    chosen = next((t for t in WARMUP_M02_TWISTERS if t["id"] == item_id), WARMUP_M02_TWISTERS[0])
    result = {**meta, **dict(chosen)}
    if custom_text and custom_text.strip():
        result["id"] = "m02-custom"
        result["title"] = (custom_title or "自定义绕口令").strip()
        result["text"] = custom_text.strip()
        result["lang"] = "en" if all(ord(ch) < 128 for ch in result["text"]) else "zh"
    if target_reps is not None:
        result["target_reps"] = max(1, min(6, int(target_reps)))
    return result


def build_practice_payload(
    code: str,
    *,
    item_id: str | None = None,
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Construct an exact user-format practice payload from specific Test Mode selections."""
    norm = (code or "M07").upper()
    meta = PRACTICE_META.get(norm)
    if not meta:
        norm = "M07"
        meta = PRACTICE_META["M07"]

    bank = PRACTICE_BANK[norm]
    chosen = next((item for item in bank if item["id"] == item_id), bank[0])
    result = {**meta, **dict(chosen)}
    ov = overrides or {}

    if norm == "M06" and ov.get("keyword"):
        kw = str(ov["keyword"]).strip()
        if kw:
            result["keyword"] = kw
            if result.get("lang") == "en":
                result["title"] = f"Random Word: [{kw}]"
                result["prompt"] = f"Speak spontaneously in English for 90 seconds about '{kw}': tell a short vivid story or share one takeaway. Parachute right in within the first 10 seconds."
            else:
                result["title"] = f"盲盒词：【{kw}】"
                result["prompt"] = f"用 90 秒围绕「{kw}」即兴展开：可以直接讲一个片段故事，或提炼一个生活观点。前 10 秒请直接切入（降落伞切入）。"
    if norm == "M10":
        if ov.get("inject_word"):
            result["inject_word"] = str(ov["inject_word"]).strip()
        if ov.get("inject_at_sec") is not None:
            result["inject_at_sec"] = max(3, min(80, int(ov["inject_at_sec"])))
    if norm == "M19":
        if ov.get("interrupt_at_sec") is not None:
            result["interrupt_at_sec"] = max(3, min(80, int(ov["interrupt_at_sec"])))
        if ov.get("interrupt_speaker"):
            result["interrupt_speaker"] = str(ov["interrupt_speaker"]).strip()
        if ov.get("interrupt_text"):
            result["interrupt_text"] = str(ov["interrupt_text"]).strip()

    return result
