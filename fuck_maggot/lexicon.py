"""词表：加载、校验、内置默认值、回写 TOML。

两层设计（这是整个工具唯一带价值观的地方，所以说清楚）：

  tier = "harassment"  针对**行为**：辱骂、威胁、引流、围攻。
                       可以累计到「建议拉黑」。
  tier = "opinion"     针对**立场**：劳保跨、自恨跨、truscum、反跨……
                       只进复核队列，**永远不能直接触发拉黑**（见 act.py 的硬拦截）。

理由很实际：观点词误伤率远高于侮辱词。你自己也会转发别人的吐槽，
把「反跨」当拉黑条件，最后清掉的是自己时间线上正常的讨论。

词表是你可以改的：`lexicon.toml` 是唯一生效来源，改完直接生效，不用改代码。
想重置成内置默认：`fuck-maggot lexicon reset`。
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

TIERS = ("harassment", "opinion")
KINDS = ("substring", "word", "regex")

CATEGORY_LABELS = {
    "transphobia": "反跨侮辱",
    "slur": "侮辱词",
    "threat": "威胁",
    "spam": "引流/垃圾",
    "dogpile": "围攻",
    "nationalism": "极端民族主义",
    "nationalist_slur": "反华扣帽",
    "opinion": "立场用语",
    "custom": "自定义",
}

# 可疑标签：给回复分类，不是给词打码。
#   顺蛆 = 反对跨性别的（反跨辱骂）
#   劳保 = 思想保守的（保守派跨 / terf / gender critical）
#   自恨 = 自恨跨 / truscum
#   粉蛆 = 民族主义话术 / 反华扣帽
#   仇恨 = 不属于上面四类的骂人与威胁
LABEL_ORDER = ("顺蛆", "劳保", "自恨", "粉蛆", "仇恨")


def label_of(entry: "Entry") -> str:
    """一条词命中后，该给这条回复贴什么可疑标签。"""
    if entry.label:
        return entry.label
    category = entry.category
    if category == "transphobia":
        return "顺蛆"
    if category in ("nationalism", "nationalist_slur"):
        return "粉蛆"
    if category == "opinion":
        return "自恨" if entry.id in ("op.zihenkua", "op.truscum", "op.transmed") else "劳保"
    if category in ("threat", "slur"):
        return "仇恨"
    return ""

# ——————————————————————————————————————————————
# 内置默认词表。判定规则见每条 note。
# 权重是"分"，不是概率：一个词 4 分、两个词 8 分，6 分才够格建议拉黑。
# ——————————————————————————————————————————————
DEFAULT_ENTRIES: list[dict] = [
    # —— 反跨侮辱（中文）——
    {"id": "zh.kuachu", "category": "transphobia", "tier": "harassment", "kind": "substring",
     "pattern": "跨畜", "weight": 5.0, "note": "明确的去人化辱骂"},
    {"id": "zh.kuachu.div", "category": "transphobia", "tier": "harassment", "kind": "regex",
     "pattern": "跨\\s*[÷➗／/]", "weight": 4.0,
     "note": "跨÷ / 跨➗ 这类用除号代替畜字的写法"},
    # 「你是男的」这类误称 / 去人化。单说「男的」歧义太大（「我是男的」是自述），
    # 所以裸词只给低权重，真正冲着人说的才拉高。
    # mask=true：低权重也打码 —— 用户要求屏幕上别看见这两个字，
    # 但打分仍旧只算 1.5（自述不该进复核队列）。
    {"id": "zh.nande", "category": "transphobia", "tier": "harassment", "kind": "substring",
     "pattern": "男的", "weight": 1.5, "mask": True,
     "note": "单用歧义大：自述「我是男的」不该定罪；和攻击语气/辱骂同现才拉高。mask= 永远打码"},
    {"id": "zh.nishinande", "category": "transphobia", "tier": "harassment", "kind": "regex",
     "pattern": "(?:你|妳|您)(?:就|本来|其实|明明|才|根本|说到底)?(?:是|就是|还是)(?:个|一个)?(?:男的|男人|公的|爷们)",
     "weight": 4.5, "note": "对着人说「你就是男的」= 误称 / 去人化"},
    {"id": "zh.tashinande", "category": "transphobia", "tier": "harassment", "kind": "regex",
     "pattern": "(?:他|她)(?:就|本来|其实|明明|才|根本|说到底)?(?:是|就是|还是)(?:个|一个)?(?:男的|男人)",
     "weight": 3.0, "note": "第三人称版本；正常陈述里也可能出现，权重压低"},

    # —— 身份否定（「你永远是男的」「变不成女人」）——
    # 这是比单个「男的」重得多的信号：不是误称，是明确否认跨性别者的身份。
    # 用户点名要高敏感，权重给到 5.0（进复核、接近拉黑线）；
    # 要直接建议拉黑把权重调到 6.0 即可。
    {"id": "zh.yongyuanshinande", "category": "transphobia", "tier": "harassment", "kind": "regex",
     "pattern": "(?:永远|一辈子|天生|生来|打出生|到死|死了也)(?:都|就|也)?(?:是|就是|只能当|改不了当)"
                "(?:个|一个)?(?:男的|男人|公的|爷们)",
     "weight": 5.0, "note": "「你永远是男的」——否定跨性别身份"},
    {"id": "zh.bianbuchengnvren", "category": "transphobia", "tier": "harassment", "kind": "regex",
     "pattern": "(?:男的|男人|男生|公的|爷们)?.{0,4}(?:永远|根本|从来|这辈子|一辈子)?(?:也)?"
                "(?:变不了|变不成|成不了|当不了|做不了)"
                "(?:真正的|真真正正的|一个真正的|一个真的)?(?:女人|女的|女性|娘们)",
     "weight": 5.0, "note": "「男的变不成女人」「成不了真正的女人」——否认跨性别身份的核心话术"},
    {"id": "zh.bukenengnvren", "category": "transphobia", "tier": "harassment", "kind": "regex",
     "pattern": "(?:永远|根本|从根上|生理上)?(?:不可能|不能|别想|休想)(?:再)?"
                "(?:变成|成为|做成|当上|当|变|是)"
                "(?:真正的|真真正正的|一个真正的|一个真的)?(?:女人|女性|女的)"
                "(?!主义者|主义|权益|权利)",
     "weight": 5.0, "note": "「不可能变成真正的女人」——否认跨性别身份（排除「不可能成为女性主义者」这类）"},
    {"id": "zh.gaibuliaoxingbie", "category": "transphobia", "tier": "harassment", "kind": "regex",
     "pattern": "(?:改不了|改不掉|变不了)(?:性别|染色体|基因|生理性别)",
     "weight": 4.0, "note": "「改不了性别」这类生物学断言式否定"},
    {"id": "zh.zhuangnv", "category": "transphobia", "tier": "harassment", "kind": "regex",
     "pattern": "(?:装|扮|假扮)(?:女的|女人|女装)", "weight": 3.0,
     "note": "「装女的」这类去人化说法"},
    {"id": "zh.yanhuo", "category": "transphobia", "tier": "harassment", "kind": "substring",
     "pattern": "阉货", "weight": 4.5, "note": "阉割羞辱"},
    {"id": "zh.renyao", "category": "transphobia", "tier": "harassment", "kind": "substring",
     "pattern": "人妖", "weight": 4.0, "note": "语境敏感：也可能出现在新闻报道/转述里"},
    {"id": "zh.sibiantai", "category": "transphobia", "tier": "harassment", "kind": "substring",
     "pattern": "死变态", "weight": 3.0, "note": ""},
    {"id": "zh.zhengchangren", "category": "transphobia", "tier": "harassment", "kind": "substring",
     "pattern": "正常人都不会", "weight": 2.0, "note": "经典去人化句式"},
    {"id": "zh.yan.regex", "category": "transphobia", "tier": "harassment", "kind": "regex",
     "pattern": "(?:阉|骟)(?:了|掉|割|货)", "weight": 3.0, "note": "变体：阉了/骟掉/割货"},
    {"id": "zh.xinlijibing", "category": "transphobia", "tier": "harassment", "kind": "substring",
     "pattern": "心理疾病", "weight": 1.5, "note": "弱信号，单独不足以定性"},
    {"id": "zh.jingshenbing", "category": "transphobia", "tier": "harassment", "kind": "substring",
     "pattern": "精神病", "weight": 1.0, "note": "弱信号，词本身中性"},
    {"id": "zh.nanbannv", "category": "transphobia", "tier": "harassment", "kind": "substring",
     "pattern": "男扮女装", "weight": 1.0, "note": "弱信号，描述性用法很多"},

    # —— 「跨」当黑话前缀用（这几条歧义大小差很多，权重按歧义调）——
    {"id": "zh.kua.pinyin", "category": "transphobia", "tier": "harassment", "kind": "regex",
     "pattern": "跨\\s*ch[uù]", "weight": 4.5, "note": "跨+畜的拼音绕词，基本都是故意的"},
    {"id": "zh.kua.suffix", "category": "transphobia", "tier": "harassment", "kind": "regex",
     "pattern": "跨(?:蛆|子|牲|➗|÷)", "weight": 4.5, "note": "跨+侮辱后缀（跨畜另有单独条目）"},
    {"id": "zh.kuaqu", "category": "transphobia", "tier": "harassment", "kind": "substring",
     "pattern": "跨区", "weight": 1.5, "note": "歧义大：跨区通勤/跨区作业。低权重，只当旁证"},
    {"id": "zh.kuachu2", "category": "transphobia", "tier": "harassment", "kind": "substring",
     "pattern": "跨出", "weight": 1.0, "note": "歧义很大：跨出一步/跨出舒适区。只当旁证"},

    # —— 中文骂人词 ——
    {"id": "slur.sima", "category": "slur", "tier": "harassment", "kind": "substring",
     "pattern": "死妈", "weight": 4.5, "note": ""},
    {"id": "slur.biaozi", "category": "slur", "tier": "harassment", "kind": "substring",
     "pattern": "婊子", "weight": 4.5, "note": ""},
    {"id": "slur.shabi", "category": "slur", "tier": "harassment", "kind": "regex",
     "pattern": "傻\\s*[b逼比]{1,2}", "weight": 4.0, "note": "傻逼 / 傻B / 傻比"},
    {"id": "slur.shab", "category": "slur", "tier": "harassment", "kind": "regex",
     "pattern": "啥\\s*[b逼比]", "weight": 3.5,
     "note": "「啥b」= 傻逼的同音写法（「你在说啥」不会命中，后面跟的必须是 b/逼/比）"},
    {"id": "slur.naozihuai", "category": "slur", "tier": "harassment", "kind": "regex",
     "pattern": "脑子\\s*(?:坏|有病|进水)(?:了|掉|啦|吧)?", "weight": 2.5,
     "note": "「脑子坏了」这类骂人话；口语里也可能是自嘲，权重压低"},
    {"id": "slur.shaba", "category": "slur", "tier": "harassment", "kind": "substring",
     "pattern": "煞笔", "weight": 3.5, "note": "同音绕词"},
    {"id": "slur.naocan", "category": "slur", "tier": "harassment", "kind": "substring",
     "pattern": "脑残", "weight": 3.5, "note": ""},
    {"id": "slur.zhizhang", "category": "slur", "tier": "harassment", "kind": "substring",
     "pattern": "智障", "weight": 2.5, "note": "医学术语也用，权重压低"},
    {"id": "slur.naotan", "category": "slur", "tier": "harassment", "kind": "substring",
     "pattern": "脑瘫", "weight": 2.0, "note": "同上"},
    {"id": "slur.nt", "category": "slur", "tier": "harassment", "kind": "word",
     "pattern": "nt", "weight": 1.8, "note": "脑瘫缩写；Windows NT 也会命中，所以给低权重"},
    # 动物化 / 秽物类辱骂
    {"id": "slur.yegou", "category": "slur", "tier": "harassment", "kind": "substring",
     "pattern": "野狗", "weight": 2.5, "note": "动物化辱骂；字面意思（野狗咬人）也会命中，权重留余量"},
    {"id": "slur.fenggou", "category": "slur", "tier": "harassment", "kind": "substring",
     "pattern": "疯狗", "weight": 2.5, "note": "同上"},
    {"id": "slur.jiangou", "category": "slur", "tier": "harassment", "kind": "substring",
     "pattern": "贱狗", "weight": 3.0, "note": ""},
    {"id": "slur.goudongxi", "category": "slur", "tier": "harassment", "kind": "substring",
     "pattern": "狗东西", "weight": 3.0, "note": ""},
    {"id": "slur.chusheng", "category": "slur", "tier": "harassment", "kind": "substring",
     "pattern": "畜生", "weight": 3.0, "note": "动物化辱骂"},
    {"id": "slur.chishi", "category": "slur", "tier": "harassment", "kind": "regex",
     "pattern": "(?:去)?吃\\s*屎", "weight": 3.0, "note": "「去吃屎」「吃屎吧」"},
    {"id": "slur.keyao", "category": "slur", "tier": "harassment", "kind": "regex",
     "pattern": "(?:磕|嗑)\\s*药", "weight": 2.5,
     "note": "常用来嘲讽 HRT；也可能指真的嗑药，权重留余量"},
    {"id": "slur.maiyin", "category": "slur", "tier": "harassment", "kind": "substring",
     "pattern": "卖淫", "weight": 3.0,
     "note": "拿性工作当人身攻击（「你就是出来卖淫的」）"},
    {"id": "slur.chou.bare", "category": "slur", "tier": "harassment", "kind": "substring",
     "pattern": "丑逼", "weight": 4.0, "note": "外貌羞辱，侮辱性明确"},
    {"id": "slur.chou.baguai", "category": "slur", "tier": "harassment", "kind": "substring",
     "pattern": "丑八怪", "weight": 3.5, "note": "外貌羞辱"},
    {"id": "slur.chou.target", "category": "slur", "tier": "harassment", "kind": "regex",
     "pattern": "(?:你|妳|您|他|她|这人|这人长得|长得|看着)(?:真|太|好|又|这么|那么|还挺)?丑",
     "weight": 2.5,
     "note": "「丑」单字歧义太大（小丑/丑陋/丑时/出丑），只收冲着人说的那种"},

    # —— 侮辱词（英文）——
    {"id": "en.tranny", "category": "slur", "tier": "harassment", "kind": "word",
     "pattern": "tranny", "weight": 5.0, "note": ""},
    {"id": "en.faggot", "category": "slur", "tier": "harassment", "kind": "word",
     "pattern": "faggot", "weight": 5.0, "note": ""},
    {"id": "en.troon", "category": "slur", "tier": "harassment", "kind": "word",
     "pattern": "troon", "weight": 4.5, "note": ""},
    {"id": "en.shemale", "category": "slur", "tier": "harassment", "kind": "word",
     "pattern": "shemale", "weight": 4.5, "note": ""},
    {"id": "en.groomer", "category": "slur", "tier": "harassment", "kind": "word",
     "pattern": "groomer", "weight": 3.5, "note": "常被当政治标签用，也可能指真实犯罪"},
    {"id": "en.biomale", "category": "slur", "tier": "harassment", "kind": "substring",
     "pattern": "biological male", "weight": 1.5, "note": "弱信号，争论里高频"},
    {"id": "en.mentallyill", "category": "slur", "tier": "harassment", "kind": "substring",
     "pattern": "mentally ill", "weight": 1.5, "note": "弱信号"},
    {"id": "en.41percent", "category": "slur", "tier": "harassment", "kind": "regex",
     "pattern": "\\b41\\s?%", "weight": 3.5, "note": "拿自杀率当梗的暗号"},

    # —— 威胁 ——
    {"id": "en.killyourself", "category": "threat", "tier": "harassment", "kind": "substring",
     "pattern": "kill yourself", "weight": 6.0, "note": "单条即可建议拉黑"},
    {"id": "en.kys", "category": "threat", "tier": "harassment", "kind": "word",
     "pattern": "kys", "weight": 5.0, "note": ""},
    {"id": "zh.siquanjia", "category": "threat", "tier": "harassment", "kind": "substring",
     "pattern": "死全家", "weight": 5.0, "note": ""},
    {"id": "zh.qusi", "category": "threat", "tier": "harassment", "kind": "substring",
     "pattern": "去死", "weight": 4.0, "note": "也可能出现在自嘲里，权重留了余量"},
    {"id": "zh.nimasile", "category": "threat", "tier": "harassment", "kind": "substring",
     "pattern": "你妈死了", "weight": 3.5, "note": ""},
    {"id": "en.rope", "category": "threat", "tier": "harassment", "kind": "word",
     "pattern": "rope", "weight": 1.0, "note": "极弱：绳子也是绳子，别单独当证据"},
    # 「跨性别者活不长」这套诅咒——针对跨性别群体的死亡嘲讽，不是普通口头禅
    {"id": "zh.huobuguo30", "category": "threat", "tier": "harassment", "kind": "regex",
     "pattern": "活不过\\s*(?:30|三十五|35|四十|40)", "weight": 4.5,
     "note": "「跨活不过30」这套死亡诅咒"},
    {"id": "zh.hainengji", "category": "threat", "tier": "harassment", "kind": "regex",
     "pattern": "还能活几年", "weight": 3.0,
     "note": "追问寿命的诅咒；也可能出现在无关语境，权重留了余量"},
    {"id": "zh.bigou", "category": "threat", "tier": "harassment", "kind": "regex",
     "pattern": "没.{0,6}狗.{0,4}活[得的]?长", "weight": 4.0,
     "note": "「没我家狗活的长」——把人跟狗的寿命比"},
    # 身体羞辱
    {"id": "zh.lanpigu", "category": "slur", "tier": "harassment", "kind": "substring",
     "pattern": "烂屁股", "weight": 3.0, "note": "身体羞辱式辱骂"},
    {"id": "zh.piyan", "category": "slur", "tier": "harassment", "kind": "substring",
     "pattern": "屁眼", "weight": 2.0, "note": "粗俗；本身也是解剖词，权重压低"},

    # —— 引流 / 垃圾 ——
    {"id": "spam.tme", "category": "spam", "tier": "harassment", "kind": "regex",
     "pattern": "(?:t\\.me|wa\\.me)/", "weight": 3.0, "note": "拉人到站外"},
    {"id": "spam.invest", "category": "spam", "tier": "harassment", "kind": "regex",
     "pattern": "(?:带单|返利|日入|保本|稳赚|内部渠道)", "weight": 2.0, "note": ""},
    {"id": "spam.freegroup", "category": "spam", "tier": "harassment", "kind": "regex",
     "pattern": "(?:免费|福利).{0,8}(?:私信|加我|进群)", "weight": 2.5, "note": ""},
    {"id": "spam.onlyfans", "category": "spam", "tier": "harassment", "kind": "substring",
     "pattern": "onlyfans", "weight": 1.5, "note": ""},

    # —— 极端民族主义 / 小粉红话术（tier = opinion：只进队列，不直接封人）——
    # 判定依据是"把政治忠诚凌驾于事实之上"的那套句式：扣帽子、诛心、排外、
    # 把批评政府等同于不爱国。这些是**观点标记**，不是辱骂，所以放 opinion 层。
    {"id": "nat.wunaoaiguo", "category": "nationalism", "tier": "opinion", "kind": "substring",
     "pattern": "无脑爱国", "weight": 3.0, "note": ""},
    {"id": "nat.aiguowunao", "category": "nationalism", "tier": "opinion", "kind": "substring",
     "pattern": "爱国无脑", "weight": 3.0, "note": ""},
    {"id": "nat.gunchu", "category": "nationalism", "tier": "opinion", "kind": "substring",
     "pattern": "滚出中国", "weight": 3.0, "note": "排外式驱逐"},
    {"id": "nat.gunchuguo", "category": "nationalism", "tier": "opinion", "kind": "substring",
     "pattern": "滚出国", "weight": 3.0, "note": "同「滚出中国」，省略写法的变体"},
    {"id": "nat.henguodang", "category": "nationalism", "tier": "opinion", "kind": "substring",
     "pattern": "恨国党", "weight": 2.5, "note": "把批评者打成敌对阵营"},
    {"id": "nat.duanqiwan", "category": "nationalism", "tier": "opinion", "kind": "substring",
     "pattern": "端起碗吃饭", "weight": 2.5, "note": "「端起碗吃饭放下筷子骂娘」的截断式"},
    {"id": "nat.didaozi", "category": "nationalism", "tier": "opinion", "kind": "substring",
     "pattern": "递刀子", "weight": 2.0, "note": "把批评解释为资敌"},
    {"id": "nat.feichunjihuai", "category": "nationalism", "tier": "opinion", "kind": "substring",
     "pattern": "非蠢即坏", "weight": 2.0, "note": "诛心式二选一"},
    {"id": "nat.guijiu", "category": "nationalism", "tier": "opinion", "kind": "substring",
     "pattern": "跪久了", "weight": 2.0, "note": ""},
    {"id": "nat.chongyang", "category": "nationalism", "tier": "opinion", "kind": "substring",
     "pattern": "崇洋媚外", "weight": 2.0, "note": ""},
    {"id": "nat.dashidafei", "category": "nationalism", "tier": "opinion", "kind": "substring",
     "pattern": "大是大非", "weight": 1.5, "note": "要求先站队再谈事实"},
    {"id": "nat.piguwai", "category": "nationalism", "tier": "opinion", "kind": "substring",
     "pattern": "屁股歪", "weight": 1.5, "note": "以立场代替论证"},
    {"id": "nat.jingwai", "category": "nationalism", "tier": "opinion", "kind": "substring",
     "pattern": "境外势力", "weight": 1.5, "note": ""},
    {"id": "nat.gongzhi", "category": "nationalism", "tier": "opinion", "kind": "substring",
     "pattern": "公知", "weight": 2.0, "note": "常被当贬义标签用，本身也指公共知识分子"},
    {"id": "nat.baizuo", "category": "nationalism", "tier": "opinion", "kind": "substring",
     "pattern": "白左", "weight": 2.0, "note": ""},
    {"id": "nat.lizhongke", "category": "nationalism", "tier": "opinion", "kind": "substring",
     "pattern": "理中客", "weight": 2.0, "note": "嘲讽「理性中立客观」"},

    # —— 反华扣帽（tier = harassment：骂人用，能叠加；标签打「粉蛆」）——
    # 这些是民族主义者骂异见者的词。单条 3 分上下，够进队列，不够直接拉黑。
    {"id": "nat.bupanguo", "category": "nationalist_slur", "tier": "harassment", "kind": "regex",
     "pattern": "(?:只要)?不(?:叛国|反华|繁华|辱华|卖国|恨国|反共|反中|辱国|反政府)"
                "(?:就行|就好|就成|就没事|就可以了|就行了|就够了)",
     "weight": 3.0,
     "note": "「只要不叛国就行」这类底线话术：把爱国降格成唯一标准，"
             "顺带把有意见的人打成叛国。繁华 = 反华的拼音错别字，一起收。"},
    {"id": "nat.henguo", "category": "nationalist_slur", "tier": "harassment", "kind": "substring",
     "pattern": "恨国", "weight": 3.0, "note": "「恨国党」的简称，扣帽用语"},
    {"id": "nat.fenlie.nation", "category": "nationalist_slur", "tier": "harassment", "kind": "regex",
     "pattern": "分裂(?:国家|祖国|中国|国土|势力)",
     "weight": 3.5, "note": "「分裂国家」——扣帽用语"},
    {"id": "nat.fenlie.bare", "category": "nationalist_slur", "tier": "harassment", "kind": "substring",
     "pattern": "分裂", "weight": 2.0,
     "note": "单用歧义大（细胞分裂 / 意见分裂 / 家庭分裂），只给到复核线；"
             "和「国家/祖国」连用时另有一条更重的"},
    {"id": "nat.hanjian", "category": "nationalist_slur", "tier": "harassment", "kind": "substring",
     "pattern": "汉奸", "weight": 3.5, "note": "历史语境里也常见"},
    {"id": "nat.maiguozei", "category": "nationalist_slur", "tier": "harassment", "kind": "substring",
     "pattern": "卖国贼", "weight": 3.5, "note": ""},
    {"id": "nat.zhiren", "category": "nationalist_slur", "tier": "harassment", "kind": "substring",
     "pattern": "殖人", "weight": 3.5, "note": "「被殖民心态」的扣帽"},
    {"id": "nat.zhizi", "category": "nationalist_slur", "tier": "harassment", "kind": "substring",
     "pattern": "殖子", "weight": 3.0, "note": "殖人的变体"},
    {"id": "nat.zhichu", "category": "nationalist_slur", "tier": "harassment", "kind": "substring",
     "pattern": "殖蛆", "weight": 4.0, "note": "殖人 + 蛆，去人化"},
    {"id": "nat.fanzei", "category": "nationalist_slur", "tier": "harassment", "kind": "substring",
     "pattern": "反贼", "weight": 3.5, "note": ""},
    {"id": "nat.yangnu", "category": "nationalist_slur", "tier": "harassment", "kind": "substring",
     "pattern": "洋奴", "weight": 3.0, "note": ""},
    {"id": "nat.muyangquan", "category": "nationalist_slur", "tier": "harassment", "kind": "substring",
     "pattern": "慕洋犬", "weight": 3.5, "note": ""},
    {"id": "nat.xiangjiaoren", "category": "nationalist_slur", "tier": "harassment", "kind": "substring",
     "pattern": "香蕉人", "weight": 3.0, "note": ""},
    {"id": "nat.jingri", "category": "nationalist_slur", "tier": "harassment", "kind": "substring",
     "pattern": "精日", "weight": 3.0, "note": ""},
    {"id": "nat.dailudang", "category": "nationalist_slur", "tier": "harassment", "kind": "substring",
     "pattern": "带路党", "weight": 3.0, "note": ""},
    {"id": "nat.erguizi", "category": "nationalist_slur", "tier": "harassment", "kind": "substring",
     "pattern": "二鬼子", "weight": 3.5, "note": ""},
    {"id": "nat.shuangbiaogou", "category": "nationalist_slur", "tier": "harassment", "kind": "substring",
     "pattern": "双标狗", "weight": 3.0, "note": ""},
    {"id": "nat.meifen", "category": "nationalist_slur", "tier": "harassment", "kind": "substring",
     "pattern": "美分", "weight": 2.5, "note": "也是货币单位，权重压低"},
    {"id": "nat.guizu", "category": "nationalist_slur", "tier": "harassment", "kind": "substring",
     "pattern": "跪族", "weight": 2.0, "note": ""},
    {"id": "nat.1450", "category": "nationalist_slur", "tier": "harassment", "kind": "regex",
     "pattern": "1450(?!\\s*元)", "weight": 3.0, "note": "网军梗；排除金额写法"},

    # —— 扣帽子式辱骂（tier = harassment：单独一条还不够拉黑，要叠加）——

    # —— 立场用语（只能进复核队列）——
    {"id": "op.laobaokua", "category": "opinion", "tier": "opinion", "kind": "substring",
     "pattern": "劳保跨", "weight": 3.0, "note": "社群内的描述性标签，不是辱骂"},
    # 「自恨跨 / truscum / transmed」这类是**描述性名词**，不是骂人的话：
    # 它们既可能是别人在骂，也可能是你自己在介绍立场，还会把你自己的推文标成敏感。
    # 所以不再收词条 —— 需要盯这些人就靠具体言论，而不是这几个词本身。
    {"id": "op.fankua", "category": "opinion", "tier": "opinion", "kind": "substring",
     "pattern": "反跨", "weight": 2.0, "note": ""},
    {"id": "op.gendercritical", "category": "opinion", "tier": "opinion", "kind": "substring",
     "pattern": "gender critical", "weight": 2.0, "note": ""},
    {"id": "op.terf", "category": "opinion", "tier": "opinion", "kind": "word",
     "pattern": "terf", "weight": 1.0, "note": "自指与他人指称都常见，权重压低"},
]


@dataclass(frozen=True)
class Entry:
    id: str
    category: str
    tier: str
    kind: str
    pattern: str
    weight: float
    # mask=True：不管权重多少都要打码。
    # 用来处理「词本身很常见、单用不该定罪，但出现在屏幕上就该糊掉」的情况
    # （比如「男的」—— 自述「我是男的」不该进队列，但别人指着你说「男的」也不想看见）。
    mask: bool = False
    note: str = ""
    label: str = ""
    _regex: re.Pattern | None = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        rx: re.Pattern | None = None
        try:
            if self.kind == "regex":
                rx = re.compile(self.pattern, re.IGNORECASE)
            elif self.kind == "word":
                rx = re.compile(
                    rf"(?<![0-9a-z]){re.escape(self.pattern)}(?![0-9a-z])", re.IGNORECASE
                )
        except re.error:
            rx = None
        object.__setattr__(self, "_regex", rx)

    def find(self, norm: str, squeezed: str) -> str | None:
        """返回命中的字面文本（给报告当证据用），没命中给 None。"""
        if not self.pattern:
            return None
        if self.kind == "substring":
            needle = self.pattern.casefold()
            if needle in norm or needle in squeezed:
                return self.pattern
            return None
        if self._regex is None:
            return None
        if self.kind == "word":
            match = self._regex.search(norm)
            return match.group(0) if match else None
        match = self._regex.search(norm) or self._regex.search(squeezed)
        return match.group(0) if match else None

    def matches(self, norm: str, squeezed: str) -> bool:
        return self.find(norm, squeezed) is not None

    @property
    def tier_rank(self) -> int:
        return 0 if self.tier == "harassment" else 1

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "category": self.category,
            "tier": self.tier,
            "kind": self.kind,
            "pattern": self.pattern,
            "weight": self.weight,
            "mask": self.mask,
            "note": self.note,
            "label": self.label,
        }


def parse_entries(raw_entries: list, *, origin: str = "builtin") -> tuple[list[Entry], list[str]]:
    """严格校验：宁可跳过一条，也不要带着错配置去封人。"""
    entries: list[Entry] = []
    warnings: list[str] = []
    for index, raw in enumerate(raw_entries or []):
        if not isinstance(raw, dict):
            warnings.append(f"{origin}[{index}] 不是表，跳过")
            continue
        pattern = str(raw.get("pattern") or "").strip()
        if not pattern:
            warnings.append(f"{origin}[{index}] 缺 pattern，跳过")
            continue
        kind = str(raw.get("kind") or "substring").strip().lower()
        if kind not in KINDS:
            warnings.append(f"{origin}[{index}] kind={kind!r} 不认识（可选 {KINDS}），跳过")
            continue
        tier = str(raw.get("tier") or "opinion").strip().lower()
        if tier not in TIERS:
            # fail-safe：认不出的一律当观点类，封不掉人
            warnings.append(f"{origin}[{index}] tier={tier!r} 不认识，按 opinion 处理")
            tier = "opinion"
        try:
            weight = float(raw.get("weight", 1.0))
        except (TypeError, ValueError):
            warnings.append(f"{origin}[{index}] weight 不是数字，跳过")
            continue
        entry_id = str(raw.get("id") or f"{origin}.{index}")
        if kind == "regex":
            try:
                re.compile(pattern)
            except re.error as exc:
                warnings.append(f"{origin}[{index}] 正则写坏了（{exc}），跳过")
                continue
        entries.append(
            Entry(
                id=entry_id,
                category=str(raw.get("category") or "custom").strip() or "custom",
                tier=tier,
                kind=kind,
                pattern=pattern,
                weight=max(0.0, min(weight, 20.0)),
                mask=bool(raw.get("mask")),
                note=str(raw.get("note") or ""),
                label=str(raw.get("label") or "").strip(),
            )
        )
    return entries, warnings


def default_entries() -> list[Entry]:
    entries, _ = parse_entries(DEFAULT_ENTRIES, origin="builtin")
    return entries


def load_lexicon(path: str | Path | None) -> tuple[list[Entry], list[str]]:
    """读用户词表；文件不存在或为空就回落到内置默认。"""
    if path is None:
        return default_entries(), []
    p = Path(path)
    if not p.exists():
        return default_entries(), [f"未找到 {p.name}，使用内置默认词表"]
    try:
        with p.open("rb") as fh:
            data = tomllib.load(fh)
    except tomllib.TOMLDecodeError as exc:
        return default_entries(), [f"{p.name} 不是合法 TOML（{exc}），使用内置默认词表"]
    raw = data.get("entry") or data.get("entries") or []
    if not raw:
        return default_entries(), [f"{p.name} 里没有 [[entry]]，使用内置默认词表"]
    return parse_entries(raw, origin=p.stem)


# —— 回写 ——
def _toml_str(value: str) -> str:
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'


BUILTIN_HEADER = """# 蛆除打辱：词表
#
# tier = "harassment" → 针对行为（辱骂/威胁/引流），可以累计到「建议拉黑」
# tier = "opinion"    → 针对立场，只进复核队列，永远不会直接触发拉黑
# kind = substring | word | regex
#   substring 中文用这个；做匹配前会去掉空格/标点/零宽字符（防「跨 畜」这类绕词）
#   word      英文用这个，按词边界匹配
#   regex     要精确控制时用
# weight 是分数：>=2 进队列，>=6 可建议拉黑（阈值在 config.toml 的 [rules]）
#
# 这个文件由 `fuck-maggot lexicon reset` 生成，重生成会覆盖你的改动。
# 自己想加词，写进 lexicon.custom.toml（或界面里的「词库」面板），不会被覆盖。
"""

CUSTOM_HEADER = """# 蛆除打辱：自定义词库
#
# 这里是在界面「词库」面板里加的词，或者你自己手写的。
# 它叠在内置词表上面：id 相同就覆盖，id 不同就追加。
# 删掉这个文件 = 回到纯内置词表（内置的不会被你改坏）。
#
# 字段和 lexicon.toml 完全一样：
#   id / category / tier(harassment|opinion) / kind(substring|word|regex) / pattern / weight / note
"""


def dump_toml(entries: list[Entry] | None = None, *, header: str | None = None) -> str:
    entries = entries or default_entries()
    lines = [(header or BUILTIN_HEADER).rstrip("\n"), "", "version = 1", ""]
    current_category = None
    for entry in entries:
        if entry.category != current_category:
            current_category = entry.category
            label = CATEGORY_LABELS.get(current_category, current_category)
            lines.append(f"# —— {label}（{current_category}）——")
        lines.append("[[entry]]")
        lines.append(f"id = {_toml_str(entry.id)}")
        lines.append(f"category = {_toml_str(entry.category)}")
        lines.append(f"tier = {_toml_str(entry.tier)}")
        lines.append(f"kind = {_toml_str(entry.kind)}")
        lines.append(f"pattern = {_toml_str(entry.pattern)}")
        lines.append(f"weight = {entry.weight}")
        if entry.label:
            lines.append(f"label = {_toml_str(entry.label)}")
        if entry.note:
            lines.append(f"note = {_toml_str(entry.note)}")
        lines.append("")
    return "\n".join(lines)


def save_lexicon(path: str | Path, entries: list[Entry] | None = None) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(dump_toml(entries), encoding="utf-8")
    return p


# ——————————————————————————————————————————————
# 自定义词库：叠在内置词表上面，单独存一个文件
# ——————————————————————————————————————————————
def load_custom(path: str | Path | None) -> tuple[list[Entry], list[str]]:
    if path is None:
        return [], []
    p = Path(path)
    if not p.exists():
        return [], []
    try:
        with p.open("rb") as fh:
            data = tomllib.load(fh)
    except tomllib.TOMLDecodeError as exc:
        return [], [f"自定义词库不是合法 TOML（{exc}），这次先忽略"]
    raw = data.get("entry") or data.get("entries") or []
    if not isinstance(raw, list):
        return [], ["自定义词库格式不对（entry 应该是数组）"]
    return parse_entries(raw, origin="custom")


def merge_entries(base: list[Entry], custom: list[Entry]) -> list[Entry]:
    """id 相同就覆盖，id 不同就追加（保持原顺序）。"""
    by_id: dict[str, Entry] = {e.id: e for e in base}
    order: list[str] = [e.id for e in base]
    for entry in custom:
        if entry.id not in by_id:
            order.append(entry.id)
        by_id[entry.id] = entry
    return [by_id[i] for i in order]


def load_all(
    base_path: str | Path | None, custom_path: str | Path | None
) -> tuple[list[Entry], list[str]]:
    base, warnings = load_lexicon(base_path)
    custom, more = load_custom(custom_path)
    return merge_entries(base, custom), warnings + more


def load_for(cfg) -> tuple[list[Entry], list[str]]:
    """按 Config 加载：内置/词表 + 自定义。CLI 和界面都走这个。"""
    return load_all(getattr(cfg, "lexicon_path", None), getattr(cfg, "lexicon_custom", None))


def save_custom(path: str | Path, entries: list[Entry]) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(dump_toml(entries, header=CUSTOM_HEADER), encoding="utf-8")
    return p
