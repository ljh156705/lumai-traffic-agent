"""助手与治理任务共享的采集边界。"""
import re

# 明确的回顾任务限制为本地工具。含当前对照的请求仍允许模型选择实况。
LOCAL_TOOLS={"query_local_history","history_summary","query_events","search_knowledge","run_corridor_simulation","export_report"}
def historical(q, context):
    if re.search("不(?:要|用|需|必|想|得).{0,8}(?:实时|刷新|采集|最新)|仅用本地|只看历史",q):
        return True
    past=re.search(r"历史|趋势|过去|此前|之前|今早|今天早上|早上[0-9一二三四五六七八九十]|前一日|前一周|上一周|上星期|上礼拜|刚才|老数据|存档|已有快照|最近.{0,4}轮|[0-9]{1,2}[:：][0-9]{2}|昨天|昨[日晚上天早]|前天|前几天|上个?周|上个?月|去年|上季度|往年|以往|曾经|早些时候|上次|当天|当时|[0-9一二三四五六七八九十两]+\s*(?:小时前|天前|周前|分钟前)|复盘|回放|回看|同期|最堵的时|时段|近.{0,5}(?:天|小时|周)|[0-9]{1,2}月[0-9]{1,2}日|[0-9]{1,2}[-/][0-9]{1,2}",q)
    live=re.search("实时|现在|此刻|即时|当前路况|最新路况|刷新路况|当前与|当前和|与当前|和当前|刚刚",q)
    if past:
        return not (live and re.search("对比|相比|比较|比起|相较|差别|分别|再查|再看|并查|和当前|与当前|当前和|当前与|以及|同时|和现在|跟现在|与现在|和实时|与实时|跟实时|比现在|比昨天|比上周",q))
    return bool((context.get("ts") or context.get("page")=="查变化" or re.search("早高峰|晚高峰",q)) and not live)

LIVE_TOOLS=frozenset({"get_city_traffic","get_road_traffic","get_circle_traffic","get_rectangle_traffic","get_district_traffic","collect_traffic_events","get_weather","search_poi","web_search","batch_search","read_page","scan_congestion"})
