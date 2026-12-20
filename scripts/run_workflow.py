"""命令行发起一次治理工作流并等待结束，打印各节点结果。

用法：python scripts/run_workflow.py "分析西城区当前拥堵并给出治理方案对比" [--disable 工具1,工具2]
测评实验也用它批量跑任务；--disable 用于消融实验（本次任务禁用指定工具）。
"""
from __future__ import annotations

import json
import sys
import time

import httpx


def main() -> int:
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("goal", help="任务目标")
    ap.add_argument("--base", default="http://127.0.0.1:8300", help="服务地址")
    ap.add_argument("--disable", default="", help="本次任务禁用的工具，逗号分隔（消融实验）")
    args = ap.parse_args()
    goal, base = args.goal, args.base
    disabled = [t.strip() for t in args.disable.split(",") if t.strip()]
    t0 = time.time()
    task_id = httpx.post(f"{base}/api/workflow/start", json={"goal": goal, "disabled_tools": disabled},
                         timeout=30).json()["task_id"]
    print(f"任务 {task_id} 已启动：{goal}" + (f"（禁用工具：{', '.join(disabled)}）" if disabled else ""), flush=True)

    last = {}
    while True:
        time.sleep(5)
        snap = httpx.get(f"{base}/api/workflow/{task_id}", timeout=30).json()
        for n in snap["nodes"]:
            if last.get(n["node_key"]) != n["status"]:
                last[n["node_key"]] = n["status"]
                print(f"  [{time.time() - t0:6.1f}s] {n['title']} -> {n['status']}", flush=True)
        if snap["task"]["status"] != "running":
            break

    elapsed = time.time() - t0
    print(f"\n任务状态: {snap['task']['status']}，总耗时 {elapsed:.0f} 秒")
    result = snap["task"].get("result") or {}
    if isinstance(result, str):
        result = json.loads(result)
    print("推荐方案:", result.get("recommended"))
    for f in result.get("reports", []):
        print("报告文件:", f.get("name"))
    if result.get("error"):
        print("错误:", result["error"])
    for n in snap["nodes"]:
        if n["status"] != "done":
            print("异常节点:", n["title"], n["status"], str(n.get("output"))[:200])
    print("\n--- 报告节点回复 ---")
    report = next((n for n in snap["nodes"] if n["node_key"] == "report"), None)
    if report and isinstance(report.get("output"), dict):
        print((report["output"].get("content") or "")[:1500])
    return 0 if snap["task"]["status"] == "done" else 1


if __name__ == "__main__":
    sys.exit(main())
