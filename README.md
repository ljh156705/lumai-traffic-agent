# 路脉 · 城市交通拥堵分析与治理智能体

路脉面向交通运行监测、值班研判和交通组织方案比选。使用者用自然语言指定道路、时段和任务目标，智能体根据问题选择需要的资料和工具。查询历史路况时可以直接读取本地记录，查看当前路况时可主动获取高德数据。地图、历史趋势和治理任务与助手联动。

## 核心功能

| 功能 | 智能体执行的工作 |
| --- | --- |
| 交通态势智能感知 | 获取目标区域的交通信息，定位道路，在地图上显示各方向通行状态 |
| 拥堵成因智能诊断 | 关联历史路况、天气、施工及交通事件，标明可用证据和缺失信息 |
| 多智能体协同决策 | 分工执行取证、拥堵分析、归因、方案生成、评审、报告生成和记忆审核 |
| 治理方案智能推演 | 根据实测条件比较不同措施，支持 SUMO 微观仿真与回放。缺少必要数据时保留定性分析 |
| 治理成果自动生成与经验积累 | 输出 Word 及 Markdown 报告，提取候选经验，审核后供后续任务检索 |

## 本地运行

推荐在 Windows 64 位系统使用 Python 3.13 和 Node.js 22。在项目根目录打开 PowerShell。

~~~powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
npm --prefix frontend ci
npm --prefix frontend run build
.\.venv\Scripts\python.exe backend\run.py
~~~

启动后浏览器会自动打开。默认地址为 http://127.0.0.1:8300 ，端口被占用时以启动窗口显示的地址为准。关闭服务窗口可停止程序。

首次运行在「更多应用 → 系统设置」填写自己的服务配置。DeepSeek 兼容接口用于任务推理和工具调用，高德 Web 服务用于路况查询，AnySearch 用于联网检索。模型名和接口地址需与实际开通的服务一致。默认关闭周期采集，实时查询会消耗相应接口的配额。

仓库提供源代码、测试、公开路网基础资料和 35 份预置知识资料，含 24 项标准的索引及应用提示。预置资料可以在本地检索，标准原文以来源链接为准。首次启动的数据库为空，不含项目组的历史快照、对话、API 密钥或报告。可先浏览知识库，配置好高德后再主动采集路况。

## 项目结构

| 目录 | 内容 |
| --- | --- |
| [backend/app/agents](backend/app/agents) | 智能体分工、任务编排、暂停与恢复 |
| [backend/app/api](backend/app/api) | FastAPI 接口和流式对话 |
| [backend/app/tools](backend/app/tools) | 路况、事件、资料检索、仿真及报告导出工具 |
| [backend/app/memory](backend/app/memory) | 对话上下文、经验提取和审核 |
| [frontend/src](frontend/src) | Vue 3、TypeScript、Leaflet 和 ECharts 界面 |
| [knowledge_seed](knowledge_seed) | 交通专业知识库资料 |
| [backend/tests](backend/tests) | 回归测试 |
| [scripts](scripts) | 启动、评估、路网处理及 Windows 打包脚本 |

## 测试

在独立的源码副本中运行以下命令，默认排除耗时较长的真实仿真测试。

~~~powershell
.\.venv\Scripts\python.exe -m pip install pytest
Set-Location backend
..\.venv\Scripts\python.exe -m pytest -q
~~~

道路几何数据来自 OpenStreetMap contributors，遵循 [ODbL](https://www.openstreetmap.org/copyright)。区界来源见 [获取脚本](scripts/fetch_districts.py)。交通与政策资料见[知识库来源清单](路脉知识库来源清单.csv)。
