"""生成不含实际业务数据的 SUMO 教学案例。"""
import asyncio
import sys
import shutil
from pathlib import Path

root = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root/"backend"))
from app import config
from app.tools import sumo_sim

if __name__ == "__main__":
    config.DATA_DIR = root/"build"/"example"
    config.DATA_DIR.mkdir(exist_ok=True, parents=True)
    result = asyncio.run(sumo_sim.evaluate(
        {"name":"教学走廊","observed_speed_kmh":18,"free_flow_speed_kmh":60},
        [{"name":"信号协调","measures":[{"type":"绿波协调","capacity_gain_pct":10}]},
         {"name":"需求分流","measures":[{"type":"公交引导","demand_shift_pct":15}]},
         {"name":"潮汐车道","measures":[{"type":"潮汐车道"}]}]))
    dest = root/"frontend/public/data/example.json"
    shutil.copyfile(config.DATA_DIR/"replays"/(result["replay_id"]+".json"), dest)
    print(dest, dest.stat().st_size)
