# Deliverable Specification

All deliverables are rendered mechanically from evidence (`deliver.py`); the writer agent only writes
`industry-report.md`.

## `deliverables.xlsx` (stdlib OOXML, 6 sheets)

| sheet | columns |
|---|---|
| 公司总表 | company_id, 规范名, 中文名, 别名, 国家, 地区, 官网, 域名, 产业链环节, 融资阶段, 成立年份, 状态, 强标识符, 事实数, 来源数 |
| 融资记录 | event_id, 公司, 轮次, 金额, 币种, 估值, 期间/日期, 置信度, 来源层, 来源链接, 陈述 |
| 产品与部署 | event_id, 公司, 类型, 陈述, 值, 日期, 置信度, 来源链接 |
| 关键事实 | event_id, 公司, 事实类型, 陈述, 值, 置信度, 状态, 来源层, 来源链接, 定位, 快照, 发布日期 |
| 数据源 | family, 名称, tier, 状态, 记录数, 链接数, 原因, 降级通道 |
| 口径说明 | 口径项, 说明 |

## `companies.csv`

UTF-8 with BOM (Excel-friendly), same core columns as 公司总表.

## `report.html` (single file, offline, no external resources)

Five top-level sections (≤7), navigation/spine/H2 use identical labels:

1. **总览** — KPI cards, segment/country distributions, 18-source status and gaps.
2. **产业链与全球格局** — inline-SVG world bubble map (equirectangular, click to filter by country),
   chain-segment chips and cards.
3. **公司名录与竞品对比** — search/country/segment/sort filters, company table, detail drawer with facts
   and source links, 2–3 company side-by-side comparison (default selectable; funding/valuation/sales/
   revenue/employees/equity/products or “未披露”).
4. **融资、销量与股权** — funding/valuation table, product/deployment/sales table, disclosure note,
   conflict groups shown side by side.
5. **数据源与核验方法** — 18-source table, methodology, download links.

Requirements: data embedded as JSON; no external fonts/JS/map tiles; scroll-spy clamps at page bottom
(`scrollY + innerHeight >= docH - 2`); mobile-friendly layout.

## `industry-report.md`

Five chapters matching the HTML; every number/key claim linked as `[IR-...](facts.jsonl#IR-...)`;
missing disclosures written as “未披露”; no companies or numbers outside the brief.
