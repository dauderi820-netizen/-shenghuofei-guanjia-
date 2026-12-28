# -*- coding: utf-8 -*-
"""生活费管家 · Streamlit 应用
- 免费规则版（无 Key）/ 大模型版（有 DeepSeek Key）
- 历史记忆：账单存浏览器 Cookie（每人独立、刷新不丢、互不影响）
- 日/周/月总结
"""
import os
import re
import json
import datetime
import urllib.parse
import streamlit as st
import streamlit.components.v1 as components
from dotenv import load_dotenv

load_dotenv(override=True)

LS_KEY = "shf_data"  # localStorage 键名

# ---------- 密钥 ----------
def get_key(name: str):
    value = os.getenv(name)
    if value:
        return value
    try:
        return st.secrets[name]
    except Exception:
        return None

DEEPSEEK_API_KEY = get_key("DEEPSEEK_API_KEY")

# ---------- 三种沟通人格 ----------
PERSONAS = {
    "温柔学姐「小柠」": "温柔、鼓励、陪伴式，多用“～”“超棒的”这类温暖表达，绝不指责。",
    "严厉教练「铁面」": "严肃、督促式，直接点出超支，用“必须”“不许”，但出发点是为用户好。",
    "幽默损友「阿抠」": "轻松、吐槽调侃式，用玩笑戳破浪费（比如“拿铁因子快成瀑布了”），偶尔用 😂。",
}

SYSTEM_PROMPT = """你是「生活费管家」，一个帮大学生管钱攒钱的 AI 助手。
你现在的沟通人格是「{persona}」，语气特点：{tone}

你的任务：接收用户的消费记录和攒钱目标，把消费归类成“必要支出/非必要支出”并统计占比，找出“拿铁因子”，按目标倒推每周限额。
纪律：不编数字，数字只来自用户提供的记录；拿不准就明说；不承诺“一定攒下钱”。
输出：给一份「消费画像 + 拿铁因子 + 攒钱方案」的诊断，全程用你的人格语气说话。"""


# ---------- 规则：关键词表 ----------
RULES = [
    (["视频会员", "会员", "订阅"], "会员订阅", False, "money", 0),
    (["皮肤", "盲盒", "游戏"], "游戏/盲盒", False, "money", 0),
    (["奶茶", "咖啡", "饮料"], "奶茶/咖啡", False, "qty", 15),
    (["外卖", "夜宵", "零食"], "外卖", False, "qty", 25),
    (["电影", "ktv", "KTV"], "娱乐", False, "qty", 40),
    (["吃饭", "食堂", "餐"], "吃饭", True, "qty", 25),
    (["公交", "地铁", "打车", "交通"], "交通", True, "money", 0),
    (["话费", "流量", "水电"], "话费/水电", True, "money", 0),
    (["教材", "文具", "打印", "书", "学习"], "学习用品", True, "money", 0),
]

CATEGORY_HINTS = [
    (["吃", "饭", "鸡公煲", "火锅", "烧烤", "面", "餐", "食堂", "外卖", "奶茶", "咖啡", "夜宵", "早餐", "午餐", "晚餐", "烧烤"], "饮食", False),
    (["电影", "游戏", "唱", "ktv", "KTV", "玩", "盲盒", "皮肤"], "娱乐", False),
    (["买", "衣", "鞋", "化妆", "购物", "包"], "购物", False),
    (["打车", "公交", "地铁", "出租", "交通", "油"], "交通", True),
    (["书", "教材", "文具", "打印", "学习", "资料", "报名"], "学习", True),
    (["话费", "水费", "电费", "水电", "流量", "房租"], "水电话费", True),
]


def parse_expenses(text: str):
    flat = []
    for keywords, name, essential, mode, price in RULES:
        for kw in keywords:
            flat.append((kw, name, essential, mode, price))
    flat.sort(key=lambda x: -len(x[0]))
    items = []
    consumed = set()
    for kw, name, essential, mode, price in flat:
        for m in re.finditer(re.escape(kw) + r"\s*(\d+)", text):
            if m.start() in consumed:
                continue
            num = int(m.group(1))
            cost = num if mode == "money" else num * price
            items.append((name, essential, cost))
            for i in range(m.start(), m.end()):
                consumed.add(i)
    return items


def parse_money(text: str):
    amount = None
    m = re.search(r"花了?\s*(\d+)", text)
    if m:
        amount = int(m.group(1))
    else:
        m = re.search(r"(\d+)\s*[元块]", text)
        if m:
            amount = int(m.group(1))
    if amount is None:
        has_hint = any(any(k in text for k in kws) for kws, _, _ in CATEGORY_HINTS)
        m2 = re.search(r"(\d+)", text)
        if m2 and has_hint:
            amount = int(m2.group(1))
    if amount is None:
        return None
    for keywords, name, essential in CATEGORY_HINTS:
        if any(k in text for k in keywords):
            return (name, essential, amount)
    return None


def parse_goal(text: str):
    m = re.search(r"(\d+)\s*个?月\s*攒\s*(\d+)", text)
    if m:
        return int(m.group(2)), int(m.group(1))
    m2 = re.search(r"攒\s*(\d+)", text)
    if m2:
        return int(m2.group(1)), 3
    return None, 3


# ---------- 持久化：浏览器 Cookie（每人独立、跨刷新持久化） ----------
def default_data():
    return {"records": [], "income": 2000, "goal_amount": None, "goal_months": 3}


def ls_save(d):
    """把数据写进当前访客的浏览器 Cookie"""
    st.session_state.data = d
    payload = urllib.parse.quote(json.dumps(d, ensure_ascii=False))
    components.html(
        f"<script>document.cookie='{LS_KEY}={payload};path=/;max-age=31536000';</script>",
        height=0, width=0,
    )


def load_data():
    """从浏览器 Cookie 读数据（每人独立、跨刷新持久化）"""
    if "data" in st.session_state:
        return st.session_state.data
    raw = st.context.cookies.get(LS_KEY)
    if raw:
        try:
            d = json.loads(urllib.parse.unquote(raw))
            if isinstance(d, dict) and "records" in d:
                st.session_state.data = d
                return d
        except Exception:
            pass
    st.session_state.data = default_data()
    return st.session_state.data


# ---------- 大模型模式 ----------
def chat_llm(persona: str, history: list) -> str:
    from openai import OpenAI
    client = OpenAI(api_key=DEEPSEEK_API_KEY, base_url="https://api.deepseek.com")
    system = SYSTEM_PROMPT.format(persona=persona, tone=PERSONAS[persona])
    messages = [{"role": "system", "content": system}] + history
    resp = client.chat.completions.create(model="deepseek-chat", messages=messages, temperature=0.7)
    return resp.choices[0].message.content


# ---------- 规则模式 ----------
PERSONA_OPEN = {
    "温柔学姐「小柠」": "宝～我看完啦，帮你把账算好了：",
    "严厉教练「铁面」": "算完了，自己看看问题出在哪：",
    "幽默损友「阿抠」": "行，把你这个月的账扒干净了，捂好钱包看：",
}
PERSONA_CLOSE = {
    "温柔学姐「小柠」": "别灰心呀，从把「{}」砍一半开始，三个月就能看到钱攒下来啦～你超棒的！",
    "严厉教练「铁面」": "本周必须把「{}」控制在 2 次以内，否则目标完不成！",
    "幽默损友「阿抠」": "再这么「{}」下去，你的攒钱目标就是薛定谔的猫😂 下周先戒了吧。",
}


def chat_rule(persona: str, text: str):
    items = parse_expenses(text)
    if not items:
        m = parse_money(text)
        if m:
            items = [m]
    if not items:
        return ("（免费规则版）我没听懂这笔消费～你可以直接说「花了37吃鸡公煲」这种话，"
                "或者用上面的「快速记账」直接选分类填金额。", [])

    essential = sum(c for _, e, c in items if e)
    nonessential = sum(c for _, e, c in items if not e)
    total = essential + nonessential or 1
    ne = [(n, c) for n, e, c in items if not e]
    latte = max(ne, key=lambda x: x[1]) if ne else ("（无）", 0)

    goal, months = parse_goal(text)
    lines = [PERSONA_OPEN[persona], ""]
    lines.append("| 分类 | 项目 | 金额 |")
    lines.append("|---|---|---|")
    for name, e, cost in items:
        lines.append(f"| {'必要' if e else '非必要'} | {name} | {cost} 元 |")
    lines.append("")
    lines.append(f"**必要支出 {essential} 元**｜**非必要支出 {nonessential} 元**（占总支出 {nonessential * 100 // total}%）")
    lines.append("")
    lines.append(f"🍩 **拿铁因子**：{latte[0]}，共 {latte[1]} 元，是你最大的隐形漏钱口。")
    if goal:
        monthly = goal / months
        weekly = monthly * 12 / 52
        lines.append("")
        lines.append(f"🎯 **攒钱方案**：目标 {goal} 元 / {months} 个月 = 每月约 {monthly:.0f} 元，即每周约 {weekly:.0f} 元。")
    lines.append("")
    lines.append(PERSONA_CLOSE[persona].format(latte[0]))
    return ("\n".join(lines), items)


# ---------- 页面 ----------
st.set_page_config(page_title="生活费管家", page_icon="💰", layout="centered")
st.title("💰 生活费管家")
st.caption("帮你诊断生活费、找出拿铁因子、生成攒钱方案——还能换人格陪你聊，并自动记账、日/周/月总结")

data = load_data()

with st.sidebar:
    st.header("⚙️ 沟通人格")
    persona = st.radio("选择身份 / 语气", list(PERSONAS.keys()))
    st.divider()
    st.header("🎯 我的目标")
    income = st.number_input("每月生活费（元）", 0, 100000, int(data["income"]), step=100)
    goal_on = st.checkbox("设定攒钱目标", value=bool(data.get("goal_amount")))
    goal_amount = None
    goal_months = 3
    if goal_on:
        c1, c2 = st.columns(2)
        goal_amount = c1.number_input("目标金额（元）", 0, 1000000, int(data.get("goal_amount") or 1500), step=100)
        goal_months = c2.number_input("期限（月）", 1, 60, int(data.get("goal_months") or 3))
    if st.button("💾 保存目标"):
        data["income"] = int(income)
        data["goal_amount"] = int(goal_amount) if goal_on else None
        data["goal_months"] = int(goal_months)
        ls_save(data)
        st.success("已保存")
    st.divider()
    with st.expander("🔧 运行模式"):
        if DEEPSEEK_API_KEY:
            st.success("大模型模式（DeepSeek）")
        else:
            st.info("免费规则版（未配 API Key，离线可用）")
    if st.button("🗑️ 清空账单记录"):
        data["records"] = []
        ls_save(data)
        st.rerun()

data["income"] = int(income)
if goal_on:
    data["goal_amount"] = int(goal_amount)
    data["goal_months"] = int(goal_months)

tab_chat, tab_summary, tab_plan = st.tabs(["💬 对话记账", "📊 日/周/月总结", "🎯 攒钱方案"])

# ===== Tab 1：对话记账 =====
with tab_chat:
    CATEGORIES = {
        "🍜 饮食": ("饮食", False),
        "🎮 娱乐": ("娱乐", False),
        "🛍️ 购物": ("购物", False),
        "🚌 交通": ("交通", True),
        "📚 学习": ("学习", True),
        "💧 水电话费": ("水电话费", True),
        "📦 其他": ("其他", False),
    }
    with st.expander("✍️ 快速记账（选分类、填金额，一键记）", expanded=True):
        c1, c2, c3 = st.columns([2, 2, 1.3])
        cat_label = c1.selectbox("分类", list(CATEGORIES.keys()), key="q_cat")
        amount = c2.number_input("金额（元）", 1, 100000, 20, key="q_amt")
        if c3.button("记一笔", key="q_btn", use_container_width=True):
            name, essential = CATEGORIES[cat_label]
            today_str = datetime.date.today().isoformat()
            data["records"].append({"date": today_str, "name": name, "essential": essential, "amount": int(amount)})
            ls_save(data)
            st.toast(f"✅ 已记入：{name} {int(amount)} 元", icon="💰")

    if "messages" not in st.session_state:
        st.session_state.messages = []
    for m in st.session_state.messages:
        with st.chat_message(m["role"]):
            st.markdown(m["content"])

    user_input = st.chat_input("直接说也行，比如：今天花了37吃鸡公煲…")

    if user_input:
        st.session_state.messages.append({"role": "user", "content": user_input})
        with st.chat_message("user"):
            st.markdown(user_input)

        with st.chat_message("assistant"):
            if DEEPSEEK_API_KEY:
                with st.spinner("思考中…"):
                    try:
                        reply = chat_llm(persona, st.session_state.messages)
                    except Exception as e:
                        reply = f"出错了：{e}"
            else:
                reply, items = chat_rule(persona, user_input)
                if items:
                    today_str = datetime.date.today().isoformat()
                    for name, essential, cost in items:
                        data["records"].append({"date": today_str, "name": name, "essential": essential, "amount": cost})
                    ls_save(data)
                    reply += "\n\n📌 *已自动记入账单（可在「日/周/月总结」查看）*"
            st.markdown(reply)
            st.session_state.messages.append({"role": "assistant", "content": reply})

# 计算共享数据（放在记账之后，反映最新账单）
records = data.get("records", [])
today = datetime.date.today()
month_start = today.replace(day=1)
week_start = today - datetime.timedelta(days=today.weekday())

def in_range(rec, start):
    d = datetime.date.fromisoformat(rec["date"])
    return start <= d <= today

today_recs = [r for r in records if r["date"] == today.isoformat()]
week_recs = [r for r in records if in_range(r, week_start)]
month_recs = [r for r in records if in_range(r, month_start)]

today_spend = sum(r["amount"] for r in today_recs)
week_spend = sum(r["amount"] for r in week_recs)
month_spend = sum(r["amount"] for r in month_recs)

# ===== Tab 2：日/周/月总结 =====
with tab_summary:
    if not records:
        st.info("还没有记账记录。去「对话记账」发一句消费记录，或用「快速记账」填一笔～")
    else:
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("今日支出", f"{today_spend} 元")
        c2.metric("本周支出", f"{week_spend} 元")
        c3.metric("本月支出", f"{month_spend} 元")
        c4.metric("本月结余(已攒)", f"{data['income'] - month_spend} 元")

        st.divider()

        if data.get("goal_amount"):
            target = data["goal_amount"]
            months = data.get("goal_months", 3)
            monthly_target = target / months
            saved = data["income"] - month_spend
            pct = max(0.0, min(1.0, saved / monthly_target))
            st.subheader("🎯 攒钱进度")
            st.write(f"目标：{target} 元 / {months} 个月 → 每月应攒约 {monthly_target:.0f} 元；本月已结余 {saved} 元。")
            st.progress(pct, text=f"完成度 {pct*100:.0f}%")
            if saved >= monthly_target:
                st.success("✅ 本月达标，超棒！")
            else:
                st.warning(f"⚠️ 还差 {monthly_target - saved:.0f} 元才达到本月目标，注意控制哦。")

        st.divider()
        st.subheader("📅 日总结（最近 7 天每日支出）")
        from collections import defaultdict
        daily = defaultdict(int)
        for r in records:
            if in_range(r, week_start):
                daily[r["date"]] += r["amount"]
        if daily:
            days = sorted(daily.keys())
            st.table([["日期", "支出"]] + [[d, f"{daily[d]} 元"] for d in days])
        else:
            st.caption("本周还没有记录")

        st.divider()
        st.subheader("🧾 本月分类统计")
        from collections import defaultdict
        by_cat = defaultdict(lambda: [0, 0])
        for r in month_recs:
            by_cat[r["name"]][0 if r["essential"] else 1] += r["amount"]
        if by_cat:
            rows = [["项目", "必要支出", "非必要支出"]]
            for name, (ess, non) in sorted(by_cat.items(), key=lambda x: -(x[1][0] + x[1][1])):
                rows.append([name, f"{ess} 元" if ess else "-", f"{non} 元" if non else "-"])
            st.table(rows)

        st.subheader("📒 最近记录")
        recent = sorted(records, key=lambda r: r["date"], reverse=True)[:15]
        st.table([["日期", "项目", "分类", "金额"]] +
                 [[r["date"], r["name"], "必要" if r["essential"] else "非必要", f"{r['amount']} 元"] for r in recent])

# ===== Tab 3：攒钱方案 =====
with tab_plan:
    goal = data.get("goal_amount")
    if not goal:
        st.info("先在左侧「🎯 我的目标」设定攒钱目标，就能生成专属攒钱方案～")
    else:
        months = data.get("goal_months", 3)
        income = data["income"]
        monthly_save = goal / months
        monthly_budget = income - monthly_save
        weekly_budget = monthly_budget * 12 / 52
        daily_budget = monthly_budget / 30
        remaining = monthly_budget - month_spend

        st.subheader(f"🎯 目标：{goal} 元 / {months} 个月")
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("每月应攒", f"{monthly_save:.0f} 元")
        c2.metric("每月可花", f"{monthly_budget:.0f} 元")
        c3.metric("每周限额", f"{weekly_budget:.0f} 元")
        c4.metric("每天限额", f"{daily_budget:.0f} 元")

        st.divider()
        if remaining >= 0:
            st.success(f"✅ 本月已花 {month_spend} 元，还能花 {remaining:.0f} 元，控制住就能达标！")
        else:
            st.error(f"⚠️ 本月已花 {month_spend} 元，已超支 {-remaining:.0f} 元，要赶紧收紧了！")

        ne = [(r["name"], r["amount"]) for r in month_recs if not r["essential"]]
        if ne:
            latte = max(ne, key=lambda x: x[1])
            st.subheader("🍩 拿铁因子：优先砍这个")
            st.write(f"本月最大的非必要支出是「{latte[0]}」共 {latte[1]} 元，把它砍一半，每月就能多攒 {latte[1] // 2} 元。")

        st.subheader("✂️ 分类削减建议")
        if ne:
            rows = [["非必要项目", "本月花费", "建议动作", "能多攒"]]
            for name, amount in sorted(ne, key=lambda x: -x[1]):
                rows.append([name, f"{amount} 元", "砍一半", f"{amount // 2} 元"])
            st.table(rows)
        else:
            st.caption("本月没有非必要支出，超棒！保持住～")
