# TW Longcare RAG

[![CI](https://github.com/kuotunyu/tw-longcare-rag/actions/workflows/ci.yml/badge.svg)](https://github.com/kuotunyu/tw-longcare-rag/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
[![Release](https://img.shields.io/badge/Release-v1.0.0-blue.svg)](https://github.com/kuotunyu/tw-longcare-rag/releases/tag/production-rag-v1)
![Status](https://img.shields.io/badge/Status-Frozen%20%2F%20Portfolio%20Complete-6c757d)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

> **Frozen / Portfolio Complete**：`v1.0.0` 是本作品的最終發佈版本；不再新增
> RAG 功能，也不以此 repository 持續更新法規。知識庫固定為
> `2026-07-17-e941dcc3e345` 的 versioned historical snapshot。

本專案是以台灣長照法規歷史快照為範圍的 RAG 作品展示。它實作 BM25 + Dense +
RRF 混合檢索、Cross-Encoder Reranker、Typed Router、有界修正檢索與逐句
Grounding，並保留可重現的評估與 trace 證據。系統能提供法條出處並在部分證據
不足情境拒答，但實測仍有漏拒、誤拒與引用覆蓋限制。

> **使用邊界**：這是非官方、已凍結的 portfolio prototype，不是現行法規來源，
> 也不是法律、長照資格、給付或申請決策工具。請勿以輸出直接作成權益決定；
> 正式資訊請查衛生福利部公告、全國法規資料庫或洽 1966 長照服務專線。

[線上 Demo](https://huggingface.co/spaces/steven0226/tw-longcare-rag) · [Deployment lineage](docs/deployment-lineage.md) · [Portfolio closure audit](docs/portfolio-closure.md) · [Production RAG 歷史設計文檔](docs/production-rag.md) · [完整評估報告](docs/eval.md)

---

## 系統核心機制

1. **多階段混合檢索 (Hybrid Retrieval & Reranking)**：
   整合 BM25 關鍵字檢索、Dense 向量檢索與 Reciprocal Rank Fusion (RRF)，並透過 Cross-Encoder Reranker 與 Contextual Retrieval 進行最終重排序。
2. **條文關聯拓樸與跨章節擴展 (Citation Graph & RAPTOR-lite)**：
   採用 RAPTOR-lite 進行章節結構化摘要，並透過 Citation Graph 一階擴展捕捉跨法條關聯性。
3. **有界修正與誠實拒答門控 (Pre-Generation Gate)**：
   預設路徑只用單一拒答門檻：無檢索結果或 reranker top-1 低於 0.636 時，轉介 1966 專線誠實拒答。選用的 adaptive 流程在證據不足時最多發起一次 Query Refinement，補查後仍不足才拒答。
4. **生成後逐句校驗 (Post-Generation Grounding)**：
   以另一次模型呼叫（預設與生成使用同一個模型），將生成內容與原始檢索法條逐句比對評級 (Grading)，自動剔除缺乏證據支持的句子。短句和附帶轉介的敘述也會送查，只有純樣板或不含中文內容的片段會略過。逐句執行時，查核次數可能增加。

   判定必須能唯一對應到該句，且支持標記須為布林值 `true`，引用編號須為從 1 起算、落在本次參考條文範圍內的整數。若沒有任何句子通過，或查核失敗，系統會拒答並在紀錄標示 `refused`。

   章節摘要另按段落核對出處。每段須有正文及至少一個引用，所有引用都須對應本次提供的法規與章節，只有提供全文摘要的法規可引用「全文」。無引用的標題和引言也會省略。這項檢查只核對出處，無法確認每句話的含意是否符合原文。若沒有可保留的段落，系統會拒答。

---

## 系統架構與檢索時序

### 1. Production RAG 雙軌混合檢索與門控架構

```mermaid
%%{init: {'themeVariables': {'fontSize': '18px'}}}%%
flowchart TD
    subgraph Stage1 ["階段一：意圖分流與雙軌混合檢索"]
        direction LR
        Q[("1. 使用者提問<br/>(法條諮詢/補助詢問)")] --> R["2. Typed Router<br/>(意圖分流)"] --> H["3. 雙軌混合檢索<br/>(BM25 + Dense)"] --> RRF["4. Reciprocal Rank Fusion<br/>(RRF 融合)"] --> CE["5. Cross-Encoder Reranker<br/>(精確重排序)"]
    end

    subgraph Stage2 ["階段二：信心度門控與生成校驗"]
        direction LR
        CE --> Gate{"6. 信心度門控<br/>(Pre-Gen Gate)"}
        Gate -->|"證據足夠<br/>(top-1 >= 0.69，補查後 >= 0.60，<br/>且其他訊號一致)"| Gen["7. 發送條文至 LLM<br/>(上下文生成)"] --> Post["9. 逐句 Grounding 校驗<br/>(過濾無證據句子)"] --> Out[("10. 精確回答與法條引用<br/>(輸出結果)")]
        Gate -->|"不足或不確定"| Ref["8. Query Refinement<br/>(最多重檢索 1 次)"] --> H
        Gate -->|"補查後仍不足<br/>(如 top-1 < 0.60)"| Rej(["8. 誠實拒答<br/>(轉介 1966 專線)"])
    end

    Stage1 --> Stage2

    classDef normStyle fill:#e7f5ff,stroke:#1971c2,stroke-width:2px,color:#212529
    classDef condStyle fill:#fff9db,stroke:#f59f00,stroke-width:2px,color:#212529
    classDef outStyle fill:#e6fcf5,stroke:#0ca678,stroke-width:2px,color:#212529

    class Q,R,H,RRF,CE,Ref,Gen,Post normStyle
    class Gate condStyle
    class Out,Rej outStyle

    style Stage1 fill:#f8f9fa,stroke:#1971c2,stroke-width:2px,stroke-dasharray: 4 4
    style Stage2 fill:#fffcf0,stroke:#f59f00,stroke-width:2px,stroke-dasharray: 4 4
```

圖中的門控與補查是選用的 adaptive 流程，top-1 為 reranker 分數；預設路徑不做 Query Refinement，只用單一拒答門檻 0.636。

### 2. 有界修正檢索與 Grounding 檢索時序 (Sequence Diagram)

```mermaid
%%{init: {'themeVariables': {'fontSize': '18px'}}}%%
sequenceDiagram
    autonumber
    actor User as 使用者 / App
    participant Gate as Router Gate
    participant Engine as Hybrid Engine
    participant LLM as LLM Grounding

    User->>Gate: 1. 提問 (如: 看護補助)
    Gate->>Engine: 2. 混合檢索 (BM25 + Dense + Reranker)
    Engine-->>Gate: 3. 候選法條與信心度
    Note over Gate,Engine: 選用的 adaptive 流程在證據不足時 ➔ 觸發 Query Refinement 重檢索
    Gate->>Engine: 4. 關鍵字二次重檢索
    Engine-->>Gate: 5. 精確補強法條 (Hit@5 100%)
    Gate->>LLM: 6. 發送完整法理上下文
    LLM-->>LLM: 7. 逐句 Grounding 校驗 (過濾無證據句子)
    LLM-->>User: 8. 回傳精確回答與法條引用
```

---

## 檢索與生成評測結果

鎖定評測集包含 31 題可回答題與 13 題不可回答題，在獨立 Calibration Set 上完成門檻設定：

| 評測模式 / 部署策略 | Recall@5 / MRR | 拒答 Precision / Recall | p50 / p95 生成前延遲 | 系統特性說明 |
|---|---:|---:|---:|---|
| **Current Baseline (預設)** | **93.5% / 0.785** | **84.6% / 84.6%** | **219 ms / 236 ms** | Portfolio Demo 保留的預設路徑 |
| **Refinement Enabled (實驗)** | **100% / 0.871** | 80.0% / 92.3% | 1.28 s / 5.71 s | 精確度提升，但延遲呈倍數增加，設為 Opt-in 實驗組 |

- **路由準確率 (Route Accuracy)**：30/30 (100%)。
- **DeepEval 雲端獨立評測**：Faithfulness 1.000、Answer Relevancy 0.957。
- 完整詳細數據與陰性結果剖析見 [docs/production-rag.md](docs/production-rag.md)。

---

## 版本化知識庫機制（目前凍結）

repository 保留一套**手動觸發**的版本化流程：以 SHA-256 辨識條文差異，建立
immutable snapshot，並要求 locked retrieval regression 通過後才原子切換索引。
這是已測試的維護機制，不代表目前存在排程、監控或自動法律更新服務。

Portfolio 最終快照包含 5 部法規、205 條；官方 package metadata 日期為
`2026-07-17`，corpus hash 為
`e941dcc3e3454cc262e66667f5d227b32291fbde9ed689c0374347d41d456c35`。
該次 refresh 與 `2026-07-10` 快照的 205 條內容相同，屬 metadata-only rebind；
closure 沒有重抓或更新任何法律內容。

---

## 快速開始

需求：Python 3.11+、`uv`、地端 Ollama (TAIDE / Llama3)。

### 1. 環境初始化與檢索索引建置

目前的向量檢索以 NumPy 計算精確餘弦相似度，適用於本專案的小型凍結語料。
文件與問題分別使用 GTAIDE 的文件與查詢編碼。既有評測報告保留原值，
版本化索引的回歸檢查會記錄問題所用的編碼，首次遇到舊紀錄時重新檢查。

新索引寫入 `data/exact_vectors/`，不會直接讀取舊的 `data/chroma/`。
升級時請在獨立的空白資料目錄驗證，保留舊版資料與程式供回復。若使用
`RAG_DATA_DIR`，請掛載可寫入的目錄，啟動期間只使用一個寫入程序。
儲存空間若不支援硬連結，向量快照會改用排他建立，已存在的檔案不會被同名寫入覆蓋。
BM25 和向量索引必須有相同的段落 ID。第一次載入模型需要取得 GTAIDE 的讀取權限。


```powershell
# 安裝依賴與設定環境變數
uv sync
copy .env.example .env

# 使用 repository 內封存的法律快照建置混合檢索索引
uv run python scripts/build_index.py --versioned --force-regression
```

### 2. 啟動 Web UI Demo 與執行單元測試

```powershell
# 啟動 Gradio Web 介面
uv run python app.py

# 執行單元與整合測試
uv run pytest -q tests
```

---

## 授權與聲明

本專案採 [MIT License](LICENSE)。數據集與長照法規文字請依衛生福利部與全國法規資料庫條款使用。
