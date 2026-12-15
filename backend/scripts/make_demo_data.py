"""生成高质量的 B 站 UP 主粉丝群模拟聊天记录（演示数据）。

产物（backend/samples/）：demo_qq_group.txt、demo_group_small.txt、sample_messages.csv、
sample_messages_en.csv、sample_messages.xlsx、demo_archive.zip、demo_unsupported.txt
"""
from __future__ import annotations

import csv
import io
import random
import sys
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
SAMPLES = BASE / "samples"
SAMPLES.mkdir(parents=True, exist_ok=True)

MAIN_MEMBERS = [
    "橘猫不加班", "雨声与猫", "深夜赶due", "海盐汽水瓶", "菜菜子呀", "小满同学",
    "一颗小行星", "键盘侠阿伟", "深夜档观众", "耳机收藏家", "林间有风", "阿茶不加糖",
    "量子波动猫", "糖分超标", "打工人小明", "江边的风", "凌晨三点半", "泡面加蛋",
    "热成像仪", "算法课代表", "清醒的梦", "秋刀鱼罐头", "有只橘猫", "苏打气泡水",
    "晚班的阿凯", "一只猹", "周末不早起", "云层之上", "十点半就睡", "芋泥啵啵",
    "代码写完了吗", "半糖去冰", "手冲咖啡党", "东京下雨了", "自习室常客", "安静的河",
    "土豆炖土豆", "老铁不扎心", "听风的人", "一页纸", "小城青年", "木头人不会动",
]

SMALL_MEMBERS = [
    "二群的阿光", "月亮邮差", "板凳宽", "慢半拍", "泡芙不加糖", "早班车",
    "咸鱼翻身失败", "秋天第一杯", "小鱼干爱好者", "路人甲乙丙",
]

SCENARIOS: dict[str, tuple[int, list[str]]] = {
    "headphone_video": (26, [
        "昨晚那期通勤降噪耳机横评我看了三遍，实测数据太顶了",
        "耳机横评里那个地铁底噪测试做得真细致，第一次看到有人这么测",
        "降噪耳机这期确实好，比上次那个开箱强太多了",
        "想问下耳机横评里那个蓝色的是不是某为的？",
        "通勤降噪耳机真的是刚需，我每天地铁两小时",
        "横评里第三款我觉得性价比最高，可惜没抽到",
        "耳机那期剪辑节奏比之前舒服很多，不像以前那么赶",
        "看了耳机横评直接下单了，钱包在流泪",
        "降噪耳机预算300左右有推荐吗，横评里没这个价位",
        "耳机横评的音质部分能不能再展开讲一下，讲得有点快",
        "通勤降噪耳机横评这期，我建议后面加个续航实测表格",
        "耳机横评里那个绿色的我朋友买了，说降噪一般",
        "降噪耳机开箱那段笑死，你也太会演了",
        "能不能做一整个降噪耳机系列，从百元到千元都测一遍",
        "耳机横评的封面做得很好看，点了三次才进来",
        "这期耳机横评我给9分，扣1分因为没有实测通话",
    ]),
    "urge_update": (14, [
        "第三期什么时候更新啊，等好久了",
        "催更催更，耳机系列第三期呢",
        "老大是不是又鸽了，说好的周三更新",
        "什么时候更下一期，我都把前两期看包浆了",
        "催更！断更三天了，群都快冷了",
        "求更，深夜档没有新视频睡不着",
        "更新呢更新呢，我等到花儿都谢了",
        "能不能给个更新计划表，这样我们心里有数",
        "断更就断更吧，提前说一声我们就不刷了",
        "这周还更不更了？周三没看到有点慌",
        "鸽王实锤，但是视频质量确实值得等",
        "催更的同学别催了，做视频很累的，不过我也想问什么时候更",
        "更了没更了没，我刷新了五次主页",
        "希望固定一个更新时间，比如每周六晚八点",
        "更新频率能不能稳定一点，现在完全靠运气",
    ]),
    "live": (12, [
        "这周六有直播吗，想听你现场拆耳机",
        "直播几点开啊，我调好闹钟了",
        "能不能开个深夜电台直播，就聊天那种",
        "上次直播连麦太好玩了，什么时候再来一次",
        "直播预告能不能提前一天发，我怕错过",
        "开播时间太晚了，能不能提到八点",
        "直播回放在哪看，上次没赶上",
        "建议每次直播固定周日晚上，这样好记",
        "直播的时候能不能讲讲选题是怎么定的",
        "想看你直播剪辑，实时操作那种",
        "连麦环节能不能长一点，上次才十分钟",
        "直播如果开在周三我就来不了，要加班",
        "几点播啊，能不能在群里发个提醒",
        "直播能不能抽个耳机，我肯定到",
        "上次直播说的那个幕后视频什么时候出",
    ]),
    "suggestion": (16, [
        "建议字幕再大一点，手机上看着有点小",
        "音量有点小，我开到最大还是感觉不够",
        "片头能不能短一点，现在快20秒了",
        "建议把参数表格放在视频最后，方便截图",
        "希望多讲一点原理，别只讲结论",
        "剪辑节奏最近有点快，信息量太大跟不上",
        "建议每期加个时间轴，方便跳着看",
        "能不能在简介里放测试设备清单",
        "希望封面别用太大的字，有点土",
        "建议视频结尾加一个下一期预告，看着有期待感",
        "收音最近好像有点闷，可以考虑换个麦",
        "把背景音乐调小一点点吧，人声会更清楚",
        "建议做一个固定栏目，比如每月一次的问答",
        "希望深度内容多一点，别都是开箱",
        "视频太长了，能不能切成上下两集",
        "建议做个系列播放列表，找起来方便",
        "字幕建议加上英文，我室友想看",
    ]),
    "merch": (10, [
        "周边什么时候上啊，立牌我想要",
        "上次说的徽章做了吗，我蹲了好久",
        "能不能做个钥匙扣，价格别太贵",
        "立牌如果是全身的我就买两个",
        "周边能不能先投票再打样，不想买到不喜欢的",
        "在哪买啊，淘宝店还是小程序",
        "卫衣能不能出加绒的，冬天穿",
        "海报我想要签名版，可以做预售吗",
        "周边预售什么时候开，我工资快发了",
        "手办太贵了，先做便宜的徽章和立牌吧",
        "能不能出点实用周边，比如鼠标垫",
        "谷子我先预定三个，立牌必须有",
        "周边如果限量记得在群里通知，我怕抢不到",
    ]),
    "activity": (9, [
        "能不能搞个二创征集，我画了张你的同人图",
        "抽奖活动什么时候有，我准备好了",
        "建议搞个选题投票，大家投票选下一期",
        "能不能组个线上观影会，一起看老视频",
        "线下见面会有计划吗，我这边离得近",
        "要不要搞个打卡活动，每天听一期",
        "投票的话我选耳机系列继续做",
        "二创征集可以设个奖励，比如周边",
        "能不能联动一下隔壁区的UP主，我两个都看",
        "搞个群内接龙吧，写下你最想看的内容",
    ]),
    "controversy": (11, [
        "这期广告也太多了吧，中间插了两分钟",
        "恰饭可以，但是别影响内容节奏",
        "说实话这期有点失望，感觉在念稿子",
        "价格那么高还说是性价比之王，不太认同",
        "我觉得可以理解，UP主也要吃饭，广告跳过就行",
        "不同意楼上，广告太多确实影响体验",
        "这不是黑，我是真心希望内容能回到以前那样",
        "有人觉得这期很水吗，我觉得信息量少了",
        "别吵了，人家做内容也不容易",
        "广告多我不介意，但是至少标注一下时间点",
        "上次那个品牌合作我就不太喜欢，感觉不太匹配",
        "理性讨论，我觉得商业化和质量可以兼顾",
        "有点阴阳怪气的话就别说了，好好提意见",
        "翻车了？我倒觉得没那么严重",
        "如果一直这样我可能会取关，说真的",
    ]),
    "daily": (14, [
        "早，今天也要好好上班",
        "加班到现在才回群，今天有什么新消息",
        "今天地铁上把耳机那期又听了一遍",
        "刚下班，泡面加蛋，人生赢家",
        "周末终于到了，可以躺一天",
        "我考试考完了，回来补视频",
        "今天天气好冷，注意保暖啊各位",
        "晚安，明天还要早起",
        "刚下班路上看到有人在地铁上看你的视频，笑死",
        "有没有人和我一样，看视频必须戴耳机",
        "今天开会被老板念了，来群里找找安慰",
        "家里猫又把我耳机咬坏了，第二次了",
        "在自习室偷偷看视频，被同学抓到了",
        "今天点了杯咖啡，突然想起你视频里说的那个",
    ]),
    "faq": (8, [
        "请问二群怎么进啊，一群满了",
        "群公告里的表情包在哪下载，我找不到",
        "测试用的那个软件叫什么名字",
        "背景音乐是哪首，找了好久没找到",
        "这个群有没有规定不能发广告",
        "想问一下UP主的设备清单在哪里看",
        "粉丝群有几个啊，我在三群还是二群",
        "视频里用的那个灯是什么型号",
        "怎么投稿二创作品，有邮箱吗",
        "群文件里的表格是做什么用的",
    ]),
    "praise": (12, [
        "你的视频真的是我每周的期待",
        "说实话你这种认真做数据的UP主不多了",
        "耳机那期的图表做得比某些评测机构还专业",
        "从第一期追到现在，越来越好了",
        "谢谢你的内容，我买耳机全靠你",
        "每次看完都有收获，学到了",
        "这个系列的选题真的绝，非常有眼光",
        "你的剪辑越来越有个人风格了",
        "看完视频专门来群里说一句，做得好",
        "已经安利给三个朋友了，都说好看",
        "内容质量稳定，这就是我留在这个群的原因",
        "之前那个幕后视频我哭了，太真诚了",
    ]),
}

SMALL_SCENARIOS: dict[str, tuple[int, list[str]]] = {
    "small_video": (30, [
        "新视频看了，这次的选题挺有意思",
        "二群报道，视频已三连",
        "这期节奏比上期好很多",
        "什么时候更下一期啊",
        "希望多做点这种实测内容",
    ]),
    "small_live": (18, [
        "今晚直播看不看得到",
        "直播能不能早点开",
        "上次直播没赶上，有回放吗",
    ]),
    "small_daily": (30, [
        "打卡，今天也来群里看看",
        "群里好安静啊最近",
        "有人吗，来聊两句",
        "上班摸鱼中",
        "晚安各位",
        "这个群是不是快凉了哈哈",
    ]),
    "small_suggestion": (14, [
        "建议视频加个字幕",
        "希望多点幕后内容",
        "封面可以做得更好看点",
    ]),
}


def _weighted_scenario(scenarios: dict[str, tuple[int, list[str]]]) -> list[str]:
    pool: list[str] = []
    for _, (weight, lines) in scenarios.items():
        pool.extend(lines * weight)
    return pool


def _hour_distribution(rng: random.Random) -> int:
    weights = {
        8: 2, 9: 3, 10: 3, 11: 4, 12: 7, 13: 6, 14: 3, 15: 3, 16: 4,
        17: 5, 18: 6, 19: 8, 20: 12, 21: 14, 22: 12, 23: 9, 0: 4, 1: 2,
    }
    hours = list(weights.keys())
    return rng.choices(hours, weights=[weights[h] for h in hours], k=1)[0]


def generate_messages(
    members: list[str],
    scenarios: dict[str, tuple[int, list[str]]],
    *,
    days: int = 14,
    per_day: tuple[int, int] = (35, 85),
    seed: int = 20240601,
    end_date: datetime | None = None,
) -> list[tuple[datetime, str, str]]:
    rng = random.Random(seed)
    pool = _weighted_scenario(scenarios)
    rng.shuffle(pool)
    end = (end_date or datetime.now()).replace(hour=23, minute=50, second=0, microsecond=0)
    start_day = (end - timedelta(days=days - 1)).replace(hour=0, minute=0, second=0, microsecond=0)

    core = members[: max(3, len(members) // 6)]
    sender_pool = core * 6 + members * 3
    hot_pool = [line for _, (weight, lines) in scenarios.items() if weight >= 12 for line in lines]

    out: list[tuple[datetime, str, str]] = []
    for d in range(days):
        day = start_day + timedelta(days=d)
        weekday = day.weekday()
        base = rng.randint(*per_day)
        if weekday >= 5:
            base = int(base * 1.35)
        if d % 9 == 5:
            base = int(base * 0.45)
        count = max(12, base)
        times = []
        for _ in range(count):
            h = _hour_distribution(rng)
            m = rng.randint(0, 59)
            s = rng.randint(0, 59)
            times.append(day.replace(hour=h, minute=m, second=s))
        times.sort()
        active_pair: list[str] = []
        for t in times:
            if not active_pair or rng.random() < 0.18:
                active_pair = rng.sample(members[:14], k=min(3, len(members)))
            if rng.random() < 0.55:
                sender = rng.choice(active_pair)
            else:
                sender = rng.choice(sender_pool)
            content = rng.choice(hot_pool) if rng.random() < 0.7 else rng.choice(pool)
            if rng.random() < 0.012 and out:
                content = out[-1][2]
            out.append((t, sender, content))
    return out


def to_qq_txt(messages: list[tuple[datetime, str, str]], group_name: str) -> str:
    lines = [
        "消息记录（知言演示数据 · 模拟数据，非真实聊天）",
        "消息分组:我的粉丝群",
        f"消息对象:{group_name}",
        f"导出时间:{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        "=" * 40,
        "",
    ]
    for ts, sender, content in messages:
        lines.append(f"{ts.strftime('%Y-%m-%d %H:%M:%S')} {sender}(1000{abs(hash(sender)) % 900000 + 100000})")
        lines.append(content)
        lines.append("")
    return "\n".join(lines)


def write_samples() -> dict:
    SAMPLES.mkdir(parents=True, exist_ok=True)
    main_msgs = generate_messages(MAIN_MEMBERS, SCENARIOS, days=14, seed=20240601)
    small_msgs = generate_messages(SMALL_MEMBERS, SMALL_SCENARIOS, days=7, per_day=(12, 30), seed=777)

    main_txt = SAMPLES / "demo_qq_group.txt"
    main_txt.write_text(to_qq_txt(main_msgs, "星野的深夜小酒馆·粉丝3群"), encoding="utf-8")

    small_txt = SAMPLES / "demo_group_small.txt"
    small_txt.write_text(to_qq_txt(small_msgs, "星野的深夜小酒馆·二群（资料群）"), encoding="utf-8")

    csv_path = SAMPLES / "sample_messages.csv"
    with csv_path.open("w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.writer(fh)
        writer.writerow(["发送时间", "发送人", "消息内容", "消息类型"])
        for ts, sender, content in main_msgs[:60]:
            writer.writerow([ts.strftime("%Y-%m-%d %H:%M:%S"), sender, content, "文本"])

    csv_en = SAMPLES / "sample_messages_en.csv"
    with csv_en.open("w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.writer(fh)
        writer.writerow(["tm", "who", "what"])
        for ts, sender, content in main_msgs[60:120]:
            writer.writerow([ts.strftime("%Y/%m/%d %H:%M"), sender, content])

    try:
        import pandas as pd

        df = pd.DataFrame(
            [{"时间": ts.strftime("%Y-%m-%d %H:%M:%S"), "昵称": sender, "内容": content}
             for ts, sender, content in main_msgs[120:220]]
        )
        df.to_excel(SAMPLES / "sample_messages.xlsx", index=False)
    except Exception as exc:
        print(f"Excel 示例生成失败（可忽略）：{exc}")

    zip_path = SAMPLES / "demo_archive.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("群聊记录_第一周.txt", to_qq_txt(main_msgs[: len(main_msgs) // 2], "星野的深夜小酒馆·粉丝3群"))
        zf.writestr("群聊记录_第二周.txt", to_qq_txt(main_msgs[len(main_msgs) // 2 :], "星野的深夜小酒馆·粉丝3群"))
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["发送时间", "发送人", "消息内容"])
        for ts, sender, content in main_msgs[:30]:
            w.writerow([ts.strftime("%Y-%m-%d %H:%M:%S"), sender, content])
        zf.writestr("补充记录.csv", "\ufeff" + buf.getvalue())

    (SAMPLES / "demo_unsupported.txt").write_text(
        "这是一个格式说明文件，不是聊天记录。\n如果看到这条提示，说明知言正确识别了无法解析的内容。",
        encoding="utf-8",
    )

    return {
        "main": len(main_msgs),
        "small": len(small_msgs),
        "files": sorted(p.name for p in SAMPLES.iterdir() if p.is_file()),
    }


if __name__ == "__main__":
    info = write_samples()
    print(f"已生成演示数据：主群 {info['main']} 条，二群 {info['small']} 条")
    for f in info["files"]:
        print(" -", f)
    sys.exit(0)