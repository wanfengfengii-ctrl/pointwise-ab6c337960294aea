# 社区科学馆触觉演示台

讲解员把具名提示的拍点登记到演示轮次。校样员确认毫秒控制段，冻结后由值班员发令。触觉端提交模拟实振，值班员领取首执，交班人员签存并复读实际发生的记录。

## 运行

需要 Python 3.11 标准库。在项目根目录运行完整回归和示例。

```sh
python3 -B check_project.py
python3 -B -m dispatch.runtime demo
```

`check_project.py` 由运行平台提供。单独导出工程时可以运行 `python3 -B -m unittest discover` 发现同一套 `tests` 测试。demo 使用临时目录和两个真实环回 HTTP 服务，核对两轮实振和同库重开后的闭场明细。

启动值班与触觉服务时指定数据目录。应用分别保存 `operator.sqlite3` 和 `pad.sqlite3`。使用同一个目录重开即可查单和复读闭场。

```sh
python3 -B -m dispatch.runtime serve --data-dir ./shift-data --operator-port 8100 --pad-port 8101
```

省略端口时自动分配本机端口。进程启动后输出两个地址。`POST /initialize` 显式装载样例稿，重入保留用户已修改的稿、校样、原单、实振和闭场。启动和初始化均不自动发令。服务以模拟实振记录代表设备动作。

## 值班接口

POST 请求携带 JSON 对象，GET 参数放在 URL 查询中。标识为非空字符串，整数不接受布尔值。成功业务状态以 JSON 返回，输入错误为 400，找不到指定记录为 404，改写冻结版或原号异参为 409。

| 方法和路径 | 输入 | 结果 |
| --- | --- | --- |
| POST `/initialize` | `{}` | 样例是否已装载及当前稿 `draft` |
| POST `/edit` | `version`, `round_id`, `cue`, `beats` | 当前稿。按轮次和名称替换对应提示，实际修改更新 `revision` |
| GET `/draft` | `version` | 当前稿与冻结标识 |
| POST `/preview` | `version`, `round_id`, `cue`, `beat_ms`, `profile_id`, `proof_id` | 通过校样的出处、拍长与 `pattern` |
| POST `/freeze` | `version`, `revision`, `proof_ids` | 冻结后的 `round_ids` 与 `cues` |
| GET `/release` | `version` | 固定版本和已通过校样的控制段 |
| POST `/issue` | `order_id`, `version`, `round_id`, `cue` | 正式原单、占用交接及待核或已核状态 |
| GET `/lookup` | `order_id` | 已有首执、经原号核实的首执或 `pending` |
| POST `/limited_issue` | `order_id`, `version`, `round_id`, `cue` | 双格留证发令：`order_id`、`status`、`receipt` |
| GET `/limited_lookup` | `order_id` | 留证单状态，可核收和交回格位，但不实振 |
| POST `/close` | `close_id`, `version`, `round_ids` | `signed` 固定快照，或含 `pending_orders` 和 `issues` 的 `pending` |
| GET `/read_close` | `close_id` | 按原行序复读签存的快照 |

`beats` 的每行是 `[起拍,拍数,强度]`。从零开始，以整数毫秒拍长换算出 `[偏移毫秒,持续毫秒,强度]`。区间左闭右开，按起点排序，先检查重叠，再合并端点相接的同强度段。空提示和超限段不能通过校样。零强度显式保留为空段内的静默，间隙保持未安排。`mat-v1` 允许强度 0 至 8，合并后每个控制段为 50 至 500 毫秒。

冻结要求为当前稿的每个提示选一张通过校样。轮次与提示名共同标识稿中提示，段表相同的两条提示仍可独立发令。原单返回的 `source` 包含版、修订、轮次、提示、规格、校样号及段表。`delivery` 等待登记时为 `null`，登记后含 `slot` 和不透明的 `frame`。待核单的 `receipt` 为 `null`。核实后的首执含原单号、实际序号和冻结出处及段表。同号同参续办或复领，异参返回 409。

闭场检查指定范围的全部正式单。原单齐备且首执与设备事实逐笔一致时，按实振序号签存。已签闭场号同范围复领固定快照，改范围返回 409。待办闭场号可在原单办妥后续办。后来办理的单可用新闭场号核对。

## 触觉端接口

| 方法和路径 | 输入 | 结果 |
| --- | --- | --- |
| POST `/reserve` | `order_id` 与值班接口的 `source` 各字段 | `reserved` 与 `grant`，或当前轮到的槽仍待执行时返回 `busy` |
| POST `/deliver` | 登记请求字段与 `slot`, `frame` | `executed`, `replayed`, `paused` 或 `invalid`，含可用的 `effect` |
| GET `/slot` | `slot` | 当前占用 `empty`, `pending` 或 `executed`，以及当前结局 |
| GET `/result` | `order_id` | 该正式单的实际证据，尚无证据时 `effect` 为 `null` |
| GET `/effects` | 无 | 按实振序号列出设备事实 |
| GET `/limited_slots` | 无 | 始终两项的留证格状态：`slot`、`status`、`order_id`、`effect` |
| POST `/controls` | `order_id`, `pause`, `drop_reply` | 设置本次进程的手动演练控制 |

`pause=true` 允许先登记短号再停在实振提交前。`drop_reply=true` 只丢弃下一次首次实振提交后的回包，可通过公开查询核实设备结局。控制随进程重开清除。设备短号按固定规格循环，当前占用执行完毕后可交给下一单。帧在换用后失去执行资格，历史实振仍可按原号查询。

## 双格留证发令

`/limited_issue` 与 `/limited_lookup` 走独立的留证通道，与普通发令、普通闭场互不影响。触觉端只持久保留两个固定格（格号 1、2）和固定数量的控制状态（下一实振序号、每格一代号）。两格各自推进：占格待振为 `pending`，实振后在该格内可读到含原单号、序号、冻结出处和实际段表的完整原证（`executed`）。

值班台先为每单持久保存不透明 `frame`，经内部取格取得格号和代号后登记。满格或结局尚未核实时返回 `pending` 且 `receipt` 为 `null`。只有值班台把完整原证持久核收为 `confirmed` 后，才会释放对应格；释放回包丢失时同号同参续办即可补放，已确认原证在触觉端停开期间仍可按原号读回。`/limited_lookup` 可核收原证并交回格位，但本身绝不触发实振。同号同参重投复领同一笔实振，异参返回 409，未知单返回 404。

实振序号在留证通道内从 1 起逐次递增，与普通 `/effects` 各自独立。已移交的原证随释放从格行删除，触觉端不保留逐单退役记录；重送旧登记会因代号失效得到 `busy`，旧执行、取证和释放因帧已退役得到中性的 `invalid`、空 `effect` 或 `unknown`，均不占格、不实振、不改变现有占用。

## 固定班次

1. 调用 `/initialize`，读取 `show` 的修订。样例在 `samples/shift.json`。
2. 用 100 毫秒拍长分别校样 `R1/A`、`R1/重拍`、`R2/B`，给三个不同校样号。A 与 B 均得到 `[[0,200,2]]`。
3. 用当前修订号和这三张校样冻结 `show`。
4. 用 `Z01` 办 `R1/A`，再用 `A01` 办 `R2/B`。从新库开始，短号均为 1，首执序号依次为 1、2。
5. 用 `C1` 对 `R1`、`R2` 申请闭场。按 `Z01`、`A01` 复读，行序由实振事实决定。同库重开后复读可得到原明细。
