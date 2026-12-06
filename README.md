# 古籍数字化修复管理平台

图书馆登记古籍、管理修复工序与扫描批次，追踪每册从入库到数字化的全流程。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 古籍登记 | `book` | 古籍 | 书名、著者、版本年代 |
| 修复工序 | `restore` | 修复单 | 古籍编号、损坏描述、修复方案 |
| 纸页检测 | `paper_test` | 检测记录 | 古籍编号、页号、纤维成分 |
| 扫描批次 | `scan_batch` | 扫描批 | 古籍编号、扫描页数、分辨率 |
| 版本比对 | `version_diff` | 比对记录 | 古籍编号、对照版本、异文条数 |
| 库房管理 | `storage` | 库房位置 | 库房编号、架号、层号 |
| 调阅记录 | `lend` | 调阅单 | 古籍编号、调阅人、调阅目的 |
| 专家鉴定 | `expert` | 鉴定单 | 古籍编号、鉴定领域、指派专家 |
| 损坏报告 | `damage` | 损坏记录 | 古籍编号、损坏类型、发现日期 |
| 数字发布 | `publish` | 数字版本 | 古籍编号、文件大小、开放范围 |
| 编目扩展 | `catalog` | 编目条目 | 古籍编号、分类号、主题词 |
| 读者反馈 | `feedback` | 反馈记录 | 古籍编号、反馈内容、反馈人 |
| 经费项目 | `grant` | 项目档案 | 项目名称、经费来源、金额 |
| 展览策划 | `exhibit` | 展览活动 | 展览主题、展品数量、开展日期 |
| 保险登记 | `insurance` | 保险单 | 古籍编号、保险公司、保额 |
| 释读记录 | `transcript` | 释读稿 | 古籍编号、原文段落、释读结果 |
| 温湿度监控 | `temp_monitor` | 环境数据 | 库房编号、记录时间、温度、读取状态 |
| 环境复测交接单 | `temp_retest` | 环境复测任务 | 任务号、库房编号、缺测类型、经办范围、复测读数ID |
| 移库环境核验 | `storage_move` | 移库申请 | 申请单号、目标库房、环境核验状态、关联复测任务 |
| 缩微拍摄 | `microfilm` | 缩微胶卷 | 古籍编号、胶卷编号、拍摄帧数 |
| 装帧修复 | `bind_repair` | 装帧记录 | 古籍编号、装帧类型、修复材料 |
| 应急方案 | `emergency` | 应急记录 | 方案名称、适用场景、演练日期 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 库房环境核对与缺测复测

温湿度监控把读取状态区分为 `有效`、`读取失败`（传感器临时故障）、`读数无效`
（越界/不可信）。库房环境判定只承认“本库房、已确认、读取状态有效”的测量；
没有任何确认测量的库房在「库房环境核对」窗口（前端 `/environment`）显示
**未知环境**，并在办理页区分 `没有数据 / 读数无效 / 临时读取失败` 后进入复测。

- 复测交接单（`temp_retest`）：待领取 → 已领取 → 已实测 → 已完成（或已作废）。
  同一库房同一次缺测办理只对应一张有效任务；断线重试
  `POST /api/environment/retests` 或 `GET /api/environment/retests/active/{库房编号}`
  返回原任务号与原经办范围，不会重复开单。
- 复测读数按原记录时间与设备登记并在确认后锁定，之后补录其他读数不会改变
  已完成任务使用的依据；`GET /api/environment/retests/mine/{领取人}` 供复测人员
  核对自己仍承担的现场办理责任。
- 移库申请（`storage_move`）依据上述结论核验，状态明确给出能否继续：
  `可继续核验 / 暂停核验-复测冲突 / 待复测 / 不予核验-环境未知 / 已移入`。
  补录确认与现场复测领取冲突时挂起，待冲突解决（完成现场复测或作废任务）后才可移入。
- 专项接口前缀 `/api/environment`；新模块同样可通过通用资源接口
  `/api/temp_retest`、`/api/storage_move` 查询、登记、导出与动作。

### 后端测试

```bash
cd backend
.venv/bin/python -I tests/test_environment_retest.py   # 无 pytest 时可独立运行
```
