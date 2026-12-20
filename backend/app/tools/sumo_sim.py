"""SUMO 走廊微观仿真：一条双向主干道（N 个信号路口）上的治理方案 before/after 对比。

做法：
1. netconvert 由节点/边文件生成路网（主干道 + 每个路口的南北向横向道路），路口自带信号灯；
2. 用自写的两相位信号方案（主路绿 / 横路绿）替换默认配时：绿信比、相位差可参数化；
3. 按实测车速标定需求：二分搜索主干道高峰方向的流量，使仿真出的平均车速对上实测车速；
4. 治理方案映射成仿真参数——信号协调（绿波）、绿信比（通行能力提升）、需求转移、潮汐车道——
   逐个仿真并与现状对比。映射不到的措施如实列为「未建模」。

仿真目录在 data/sim/ 下，保留最近一次的路网与输出，便于复核。
"""
from __future__ import annotations

import asyncio
import importlib.util
import os
import re
import shutil
import statistics
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from .. import config

YELLOW_S = 3  # 黄灯时长（秒）
SIM_END_S = 3600  # 仿真时长：1 小时高峰
CYCLE_S = 90  # 信号周期（城市主干道常用值）
BASE_MAIN_SHARE = 0.55  # 现状主路绿信比（占周期）；对向主路固定用这个值，瓶颈与加绿都只作用于高峰方向
OPP_SHARE = BASE_MAIN_SHARE
JUNCTION_SPACING_M = 600.0
Q_LO, Q_HI = 300.0, 4800.0  # 主干道高峰方向流量的搜索范围（辆/小时）
CALIB_ITERS = 7  # 每个标定阶段的二分次数
_SIGNAL_RE = re.compile(r"信号|配时|绿波|协调|自适应|诱导")
_LOCK = asyncio.Lock()  # 同一时间只跑一个仿真，避免共用工作目录


def sumo_home() -> Path | None:
    """SUMO 所在目录：优先配置 sim.sumo_home / 环境变量 SUMO_HOME，其次虚拟环境里 pip 装的 eclipse-sumo。

    打包成 exe 后 eclipse-sumo 作为数据文件放在解包目录的 sumo/ 下，先认这一处。
    """
    home = config.get("sim.sumo_home") or os.environ.get("SUMO_HOME")
    if home and (Path(home) / "bin" / "sumo.exe").exists():
        return Path(home)
    bundled = Path(getattr(sys, "_MEIPASS", ".")) / "sumo"
    if (bundled / "bin" / "sumo.exe").exists():
        return bundled
    spec = importlib.util.find_spec("sumo")
    if spec and spec.origin:
        pkg = Path(spec.origin).parent
        if (pkg / "bin" / "sumo.exe").exists():
            return pkg
    return None


def _bin(home: Path, name: str) -> str:
    p = home / "bin" / (f"{name}.exe" if sys.platform == "win32" else name)
    if not p.exists():
        raise RuntimeError(f"SUMO 可执行文件不存在：{p}")
    return str(p)


async def _run(home: Path, cmd: list[str], cwd: Path, timeout: float = 240) -> str:
    flags = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW：打包成 exe 后不弹黑窗
    env = {**os.environ, "SUMO_HOME": str(home)}
    proc = await asyncio.create_subprocess_exec(
        *cmd, cwd=str(cwd), env=env, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        creationflags=flags,
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise RuntimeError(f"{Path(cmd[0]).name} 运行超时") from None
    finally:
        # Windows 上子进程退出后管道传输不会自动关闭，事件循环结束时被回收会报「unclosed transport」
        transport = getattr(proc, "_transport", None)
        if transport is not None:
            transport.close()
    text = out.decode("utf-8", errors="replace")
    if proc.returncode != 0:
        raise RuntimeError(f"{Path(cmd[0]).name} 失败（{proc.returncode}）：{text[-600:]}")
    return text


def _fresh_dir(path: Path) -> Path:
    """清空并重建目录。个别文件被别的进程占用（Windows 上常见）时跳过它——本轮用到的文件都会被重写。"""
    if path.exists():
        shutil.rmtree(path, ignore_errors=True)
    path.mkdir(parents=True, exist_ok=True)
    return path


# ---------- 路网 ----------

def _network_xml(n: int, lanes_fwd: int, lanes_bwd: int, speed_kmh: float) -> tuple[str, str, float]:
    """主干道西端 W → J1..Jn → 东端 E；前进方向东向（mE*），对向西向（mW*），每个路口一条南北向横路。

    返回 (节点 XML, 边 XML, 走廊长度米)。
    """
    s, entry = JUNCTION_SPACING_M, JUNCTION_SPACING_M / 2
    chain = [("W", -entry)] + [(f"J{i + 1}", i * s) for i in range(n)] + [("E", (n - 1) * s + entry)]
    speed = f"{speed_kmh / 3.6:.3f}"
    cross_speed = f"{speed_kmh * 0.8 / 3.6:.3f}"
    nodes, edges = [], []

    def edge(eid: str, frm: str, to: str, lanes: int, sp: str):
        edges.append(f'<edge id="{eid}" from="{frm}" to="{to}" numLanes="{lanes}" speed="{sp}" priority="5"/>')

    for nid, x in chain:
        typ = "traffic_light" if nid.startswith("J") else "priority"
        nodes.append(f'<node id="{nid}" x="{x}" y="0" type="{typ}"/>')
    for i in range(n):
        j = f"J{i + 1}"
        if i == 0:
            edge(f"mE{i}", chain[i][0], j, lanes_fwd, speed)
        edge(f"mE{i + 1}", j, chain[i + 2][0], lanes_fwd, speed)
        if i == 0:
            edge(f"mW{i}", j, chain[i][0], lanes_bwd, speed)
        edge(f"mW{i + 1}", chain[i + 2][0], j, lanes_bwd, speed)
        nodes.append(f'<node id="N{i + 1}" x="{i * s}" y="{entry}" type="priority"/>')
        nodes.append(f'<node id="S{i + 1}" x="{i * s}" y="{-entry}" type="priority"/>')
        for eid, frm, to in ((f"cN{i + 1}", f"N{i + 1}", j), (f"sS{i + 1}", j, f"S{i + 1}"),
                             (f"cS{i + 1}", f"S{i + 1}", j), (f"sN{i + 1}", j, f"N{i + 1}")):
            edge(eid, frm, to, 1, cross_speed)
    return "".join(nodes), "".join(edges), (n - 1) * s + 2 * entry


def _parse_links(net_xml: Path) -> dict[str, dict]:
    """读出每个信号灯控制的连接：序号、所属流向（fwd=高峰方向主路 / opp=对向主路 / cross=横路）、是否左转。"""
    tls: dict[str, dict] = {}
    for _, el in ET.iterparse(net_xml, events=("end",)):
        if el.tag == "connection" and el.get("tl"):
            t = tls.setdefault(el.get("tl"), {"size": 0, "links": {}})
            idx = int(el.get("linkIndex"))
            frm = el.get("from", "")
            group = "fwd" if frm.startswith("mE") else "opp" if frm.startswith("mW") else "cross"
            t["links"][idx] = {"group": group, "left": el.get("dir") == "l"}
            t["size"] = max(t["size"], idx + 1)
        el.clear()
    if not tls:
        raise RuntimeError("路网里没有信号灯连接")
    return tls


def _tl_logic(tls: dict[str, dict], shares: float | dict[str, float], green_wave: bool, speed_kmh: float) -> str:
    """信号方案：双向同绿 → （单向放行）→ 黄 → 横路绿 → 黄。

    ``shares`` 是各路口高峰方向的主路绿信比（单个数值=全部相同）；对向主路的绿信比固定为
    OPP_SHARE。高峰方向比它长/短的那一段，用「只放一个方向」的相位补齐，所以瓶颈只压高峰方向，
    方案里给高峰方向加的绿也只来自横路。周期固定为 CYCLE_S。
    相位差：绿波方案按路段限速的行驶时间依次推进；现状沿用互不协调的既有配时。
    左转一律给让行绿（g），其余保护绿（G）。
    """
    to_yellow = lambda s: "".join("y" if c == "G" else "Y" if c == "g" else "r" for c in s)  # noqa: E731
    travel_s = JUNCTION_SPACING_M / (speed_kmh / 3.6)
    out = ['<additional><edgeData id="ed" file="edgedata.xml" freq="300"/>']
    for i, (jid, t) in enumerate(sorted(tls.items(), key=lambda kv: int(kv[0][1:]))):
        share = shares[jid] if isinstance(shares, dict) else shares
        lo, hi = min(share, OPP_SHARE), max(share, OPP_SHARE)
        links = [t["links"].get(k, {"group": "cross", "left": False}) for k in range(t["size"])]

        def state(on: tuple[str, ...]) -> str:
            return "".join("r" if l["group"] not in on else "g" if l["left"] else "G" for l in links)

        phases = [(CYCLE_S * lo - YELLOW_S, state(("fwd", "opp")))]
        if CYCLE_S * (hi - lo) >= 1.0:  # 只放高峰方向（share 偏高）或只放对向（share 偏低）
            phases.append((CYCLE_S * (hi - lo), state(("fwd",) if share >= OPP_SHARE else ("opp",))))
        phases.append((YELLOW_S, to_yellow(phases[-1][1])))
        phases.append((CYCLE_S * (1.0 - hi) - YELLOW_S, state(("cross",))))
        phases.append((YELLOW_S, to_yellow(phases[-1][1])))
        offset = i * travel_s if green_wave else i * 31  # 既有配时：相位差与行程时间无固定关系
        body = "".join(f'<phase duration="{d:.1f}" state="{s}"/>' for d, s in phases if d > 0)
        out.append(f'<tlLogic id="{jid}" type="static" programID="plan" offset="{offset % CYCLE_S:.1f}">{body}</tlLogic>')
    out.append("</additional>")
    return "".join(out)


def _routes(n: int, q_fwd: float, q_bwd: float, q_cross: float) -> str:
    flows = [
        f'<flow id="fE" type="car" begin="0" end="{SIM_END_S}" from="mE0" to="mE{n}" vehsPerHour="{q_fwd:.1f}" departLane="best" departSpeed="max"/>',
        f'<flow id="fB" type="car" begin="0" end="{SIM_END_S}" from="mW{n}" to="mW0" vehsPerHour="{q_bwd:.1f}" departLane="best" departSpeed="max"/>',
    ]
    for i in range(n):
        for fid, frm, to in ((f"cN{i}", f"cN{i + 1}", f"sS{i + 1}"), (f"cS{i}", f"cS{i + 1}", f"sN{i + 1}")):
            flows.append(f'<flow id="{fid}" type="car" begin="0" end="{SIM_END_S}" from="{frm}" to="{to}" '
                         f'vehsPerHour="{q_cross:.1f}" departLane="best" departSpeed="max"/>')
    # speedFactor=1：期望速度就是限速，标定才干净
    return ('<routes><vType id="car" vClass="passenger" length="5" accel="2.6" decel="4.5" '
            'speedFactor="1" speedDev="0"/>' + "".join(flows) + "</routes>")


def _read_metrics(d: Path, length_m: float) -> dict:
    """高峰方向（fE.*）为评估对象；对向与横路只取行程时间/延误，用来看副作用。"""
    groups: dict[str, list[ET.Element]] = {"fwd": [], "bwd": [], "cross": []}
    for _, el in ET.iterparse(d / "tripinfo.xml", events=("end",)):
        if el.tag != "tripinfo":
            continue
        vid = el.get("id", "")
        key = "fwd" if vid.startswith("fE.") else "bwd" if vid.startswith("fB.") else "cross"
        groups[key].append(el)
    vehicles = ET.parse(d / "stats.xml").getroot().find("vehicles")
    waiting = int(vehicles.get("waiting", "0")) if vehicles is not None else 0

    def stats_of(els: list[ET.Element]) -> dict:
        if not els:
            return {"通过车辆数": 0}
        return {
            "通过车辆数": len(els),
            "平均行程时间min": round(statistics.fmean(float(e.get("duration")) for e in els) / 60, 1),
            "平均延误min": round(statistics.fmean(float(e.get("timeLoss")) for e in els) / 60, 1),
        }

    fwd = groups["fwd"]
    out = stats_of(fwd)
    out.update({
        "平均车速km/h": round(length_m / statistics.fmean(float(e.get("duration")) for e in fwd) * 3.6, 1) if fwd else 0.0,
        "平均等待s": round(statistics.fmean(float(e.get("waitingTime")) for e in fwd), 1) if fwd else 0.0,
        "平均停车次数": round(statistics.fmean(float(e.get("waitingCount")) for e in fwd), 1) if fwd else 0.0,
        "对向": stats_of(groups["bwd"]),
        "横向道路": stats_of(groups["cross"]),
        "未能进入车辆数": waiting,
        "截止时仍在途车辆数": int(vehicles.get("running", "0")) if vehicles is not None else None,
    })
    return out


def _capture_frames(path, length):
    """按空间分箱保存高峰方向真实 FCD 观测，空格为缺测。"""
    frames = []
    width = 100
    for _, step in ET.iterparse(path, events=("end",)):
        if step.tag != "timestep":
            continue
        cells = [[] for _ in range(int(length / width))]
        for v in step:
            if v.get("id", "").startswith("fE."):
                i = int((float(v.get("x")) + JUNCTION_SPACING_M / 2) // width)
                if 0 <= i < len(cells):
                    cells[i].append(float(v.get("speed")) * 3.6)
        frames.append({"t":int(float(step.get("time"))),
                       "cells":[[len(v), round(statistics.fmean(v),1), sum(x<3.6 for x in v)]
                                if v else None for v in cells]})
        step.clear()
    return frames


class _Corridor:
    """一条走廊的路网集合：车道数不同的方案（如潮汐车道）各建一张网，其余方案共用。"""

    def __init__(self, work: Path, home: Path, n: int, speed_kmh: float):
        self.work, self.home, self.n, self.speed = work, home, n, speed_kmh
        self.nets: dict[tuple[int, int], dict] = {}

    async def net_for(self, lanes_fwd: int, lanes_bwd: int) -> dict:
        key = (lanes_fwd, lanes_bwd)
        if key not in self.nets:
            d = _fresh_dir(self.work / f"net_{lanes_fwd}_{lanes_bwd}")
            nodes, edges, length_m = _network_xml(self.n, lanes_fwd, lanes_bwd, self.speed)
            (d / "n.nod.xml").write_text(f"<nodes>{nodes}</nodes>", encoding="utf-8")
            (d / "e.edg.xml").write_text(f"<edges>{edges}</edges>", encoding="utf-8")
            await _run(self.home, [_bin(self.home, "netconvert"), "--node-files", "n.nod.xml",
                                   "--edge-files", "e.edg.xml", "--output-file", "corridor.net.xml",
                                   "--no-turnarounds", "true", "--offset.disable-normalization", "true"], d)
            net = d / "corridor.net.xml"
            self.nets[key] = {"net": net, "tls": _parse_links(net), "length_m": length_m}
        return self.nets[key]

    async def simulate(self, tag: str, net: dict, q_fwd: float, q_bwd: float, q_cross: float,
                       shares: float | dict[str, float], green_wave: bool) -> dict:
        d = _fresh_dir(self.work / f"run_{tag}")
        capture = tag == "baseline" or tag.startswith("s")
        trace = ["--fcd-output", "trace.xml", "--device.fcd.period", "30"] if capture else []
        (d / "plan.add.xml").write_text(_tl_logic(net["tls"], shares, green_wave, self.speed), encoding="utf-8")
        (d / "routes.rou.xml").write_text(_routes(self.n, q_fwd, q_bwd, q_cross), encoding="utf-8")
        await _run(self.home, [
            _bin(self.home, "sumo"), "-n", str(net["net"]), "-r", "routes.rou.xml", "-a", "plan.add.xml",
            "--begin", "0", "--end", str(SIM_END_S), "--tripinfo-output", "tripinfo.xml",
            "--statistic-output", "stats.xml", "--no-step-log", "true", "--duration-log.statistics", "true",
            *trace, "--seed", "42", "--time-to-teleport", "600", "--xml-validation", "never", "--no-warnings", "true",
        ], d)
        result = _read_metrics(d, net["length_m"])
        if capture:
            result["_frames"] = await asyncio.to_thread(_capture_frames, d / "trace.xml", net["length_m"])
        return result


# ---------- 标定与方案评估 ----------

CALIB_TOL_KMH = 2.0  # 仿真车速与实测车速相差在此范围内即视为标定成功
Q_BOTTLENECK = 0.9 * Q_HI  # 瓶颈标定时的主干道需求：重交通，保证瓶颈持续起作用
KEY_SHARE_LO = 0.15  # 关键路口主路绿信比的下限（通行能力折减的极限）


def _scenario(scheme: dict, lanes: int) -> dict:
    """把治理方案映射成仿真参数；映射不到的措施单列。"""
    measures = [m for m in scheme.get("measures") or [] if isinstance(m, dict)]
    cap = sum(float(m.get("capacity_gain_pct") or 0) for m in measures) / 100.0
    dem = sum(float(m.get("demand_shift_pct") or 0) for m in measures) / 100.0
    unmapped, settings = [], []
    signal = any(_SIGNAL_RE.search(str(m.get("type") or "")) for m in measures)
    tidal = any("潮汐" in str(m.get("type") or "") for m in measures)
    for m in measures:
        kind = str(m.get("type") or "")
        if not (_SIGNAL_RE.search(kind) or "潮汐" in kind or m.get("capacity_gain_pct") or m.get("demand_shift_pct")):
            unmapped.append(kind)
    if cap:
        settings.append(f"各路口高峰方向主路绿信比 ×{1 + min(cap, 0.6):.2f}（通行能力提升折算，上限 0.80）")
    if dem:
        settings.append(f"主干道需求 −{min(dem, 0.4) * 100:.0f}%")
    if signal:
        settings.append("干线绿波协调")
    if tidal:
        settings.append(f"潮汐车道 {lanes}+{lanes}→{lanes + 1}+{lanes - 1}")
    return {"share_scale": 1.0 + min(cap, 0.6), "green_wave": signal, "demand_scale": 1.0 - min(dem, 0.4),
            "lanes_fwd": lanes + 1 if tidal else lanes, "lanes_bwd": lanes - 1 if tidal else lanes,
            "settings": settings, "unmapped": unmapped}


async def evaluate(corridor: dict, schemes: list[dict]) -> dict:
    """SUMO 标定 + 各方案仿真。corridor: {name, observed_speed_kmh(必填), free_flow_speed_kmh?, lanes?, n_intersections?}"""
    home = sumo_home()
    if not home:
        raise RuntimeError("未找到 SUMO（pip install eclipse-sumo，或在配置里填 sim.sumo_home）")
    async with _LOCK:
        return await _evaluate(home, corridor, schemes)


async def _evaluate(home: Path, corridor: dict, schemes: list[dict]) -> dict:
    observed = float(corridor["observed_speed_kmh"])
    n = max(int(corridor.get("n_intersections") or 4), 2)
    lanes = max(int(corridor.get("lanes") or 3), 2)
    speed = min(float(corridor.get("free_flow_speed_kmh") or 50.0), 60.0)
    split = min(max(float(corridor.get("direction_split") or 0.55), 0.5), 0.9)  # 高峰方向占主干道需求的比例
    q_cross = float(corridor.get("cross_demand_vph") or 300)

    work = _fresh_dir(Path(config.DATA_DIR) / "sim")
    corr = _Corridor(work, home, n, speed)
    net = await corr.net_for(lanes, lanes)

    def demands(q_fwd: float, scale: float = 1.0) -> tuple[float, float, float]:
        q_fwd *= scale
        return q_fwd, q_fwd * (1.0 - split) / split, q_cross

    def gap(m: dict) -> float:
        return abs(m["平均车速km/h"] - observed)

    # 标定分两段，都让「现状」的仿真车速尽量对上实测：
    # ① 需求驱动——二分主干道高峰方向流量，各路口配时相同。
    #    实测车速低于限速一半时跳过：信号路口的道路靠加需求只能压到「通行能力饱和」的车速（约限速的六成），
    #    再低一定是节点瓶颈，直接进第②段。
    curve: list[dict] = []
    lo, hi, runs = Q_LO, Q_HI, {}
    for i in range(0 if observed < 0.5 * speed else CALIB_ITERS):
        q = round((lo + hi) / 2)
        qf, qb, _ = demands(q)
        m = await corr.simulate(f"cal_{i}", net, qf, qb, q_cross, BASE_MAIN_SHARE, False)
        runs[q] = (m, qf, qb)
        curve.append({"阶段": "需求", "高峰方向流量veh/h": q, "仿真车速km/h": m["平均车速km/h"]})
        if m["平均车速km/h"] > observed:
            lo = q
        else:
            hi = q
    q_star = min(runs, key=lambda q: gap(runs[q][0])) if runs else None
    base, q_fwd, q_bwd = runs[q_star] if q_star is not None else (None, 0.0, 0.0)
    shares, mode = BASE_MAIN_SHARE, "需求驱动（调整主干道流量）"

    if base is None or gap(base) > CALIB_TOL_KMH:
        # ② 需求再加车速也降不下去（进不来的车在路网外排队）→ 存在节点瓶颈：
        #    二分「关键路口」高峰方向的主路绿信比（通行能力折减），需求取重交通
        key_j = f"J{(n + 1) // 2}"
        qf, qb, _ = demands(Q_BOTTLENECK)
        lo, hi, runs = KEY_SHARE_LO, BASE_MAIN_SHARE, {}
        for i in range(CALIB_ITERS):
            k = round((lo + hi) / 2, 3)
            sh = {jid: (k if jid == key_j else BASE_MAIN_SHARE) for jid in net["tls"]}
            m = await corr.simulate(f"bcal_{i}", net, qf, qb, q_cross, sh, False)
            runs[k] = (m, qf, qb, sh)
            curve.append({"阶段": "瓶颈", "关键路口主路绿信比": k, "仿真车速km/h": m["平均车速km/h"]})
            if m["平均车速km/h"] > observed:
                hi = k
            else:
                lo = k
        k_star = min(runs, key=lambda k: gap(runs[k][0]))
        base, q_fwd, q_bwd, shares = runs[k_star]
        mode = f"节点瓶颈（{key_j} 路口高峰方向主路绿信比 {k_star}，其余路口 {BASE_MAIN_SHARE}；需求取重交通）"

    async def run_scheme(i: int, scheme: dict) -> dict:
        sc = _scenario(scheme, lanes)
        s_net = net if (sc["lanes_fwd"], sc["lanes_bwd"]) == (lanes, lanes) else await corr.net_for(
            sc["lanes_fwd"], sc["lanes_bwd"])
        scaled = ({jid: min(s * sc["share_scale"], 0.8) for jid, s in shares.items()}
                  if isinstance(shares, dict) else min(shares * sc["share_scale"], 0.8))
        sf, sb, scross = demands(q_fwd, sc["demand_scale"])
        res = await corr.simulate(f"s{i}", s_net, sf, sb, scross, scaled, sc["green_wave"])
        t_base, t_scheme = base.get("平均行程时间min"), res.get("平均行程时间min")
        return {
            "方案": scheme.get("name"), "措施": [m.get("type") for m in scheme.get("measures") or []],
            "仿真设置": sc["settings"], "未建模措施": sc["unmapped"], **res,
            "行程时间改善%": round((t_base - t_scheme) / t_base * 100, 1) if t_base and t_scheme else None,
        }

    import json
    import uuid
    # 复跑最终标定参数，固定随机种子。回放与指标均来自同一轮。
    base = await corr.simulate("baseline", net, q_fwd, q_bwd, q_cross, shares, False)
    rows = list(await asyncio.gather(*(run_scheme(i, s) for i, s in enumerate(schemes or []))))
    replay = {"road": corridor.get("name"), "length": net["length_m"], "step":30, "cell":100,
              "target":observed, "junctions":n, "scenarios":[]}
    for r in [base, *rows]:
        replay["scenarios"].append({"name":r.get("方案","基准情景"), "frames":r.pop("_frames"),
            "settings":r.get("仿真设置",[]), "travel":r.get("平均行程时间min"), "completed":r.get("通过车辆数"),
            "opposite":r.get("对向",{}).get("平均行程时间min"), "waiting":r.get("未能进入车辆数")})
    replay_id = uuid.uuid4().hex
    folder = Path(config.DATA_DIR) / "replays"
    folder.mkdir(exist_ok=True, parents=True)
    (folder / (replay_id+".json")).write_text(json.dumps(replay, ensure_ascii=False, separators=(",",":")), "utf8")
    return {
        "engine": "sumo", "replay_id": replay_id,
        "口径说明": (
            f"SUMO 微观仿真：一条 {net['length_m'] / 1000:.1f} 公里、双向各 {lanes} 车道的主干道，"
            f"{n} 个信号路口（周期 {CYCLE_S:.0f} 秒、两相位），仿真 1 小时高峰。"
            f"现状按实测车速标定（{mode}）。合成走廊、固定种子42、单次情景推演；"
            "标定误差只衡量速度拟合，不能验证真实治理收益。行程指标只含已完成行程，"
            "请对照滞留与未进入车辆数。增容折算为绿信比提升，需求转移直接扣减车流，未评估绕行外溢。"
        ),
        "走廊": {"name": corridor.get("name"), "仿真路网长度m": net["length_m"], "车道": f"{lanes}+{lanes}",
                 "信号路口数": n, "限速km/h": speed, "实测车速km/h": observed},
        "标定通过": gap(base) <= CALIB_TOL_KMH,
        "标定": {"标定方式": mode, "实测车速km/h": observed, "仿真现状车速km/h": base["平均车速km/h"],
                 "高峰方向流量veh/h": round(q_fwd), "对向流量veh/h": round(q_bwd), "横路每进口流量veh/h": q_cross,
                 "误差km/h": round(gap(base), 1),
                 "标定说明": "已对上实测车速" if gap(base) <= CALIB_TOL_KMH else "未能完全对上实测车速，结果仅供参考",
                 "标定曲线": curve},
        "现状": base,
        "方案评估": rows,
        "仿真目录": str(work),
    }
